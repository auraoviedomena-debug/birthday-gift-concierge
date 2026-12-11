"""Calendar tools for pulling upcoming friend birthdays (>=30d lead window) and scheduling reminders."""

from __future__ import annotations

from datetime import date, timedelta
import json
from typing import Any

from pydantic import ValidationError

from ..config import get_settings
from ..memory.store import get_default_memory_store
from ..observability.tracing import trace_span
from ..schemas import (
    FetchUpcomingBirthdaysInput,
    FetchUpcomingBirthdaysOutput,
    GuidedToolError,
    ScheduleBirthdayReminderInput,
    UpcomingBirthdayRecord,
)


def _next_birthday_occurrence(birthday_iso: str, ref_date: date) -> date:
    """Resolve the next calendar occurrence of a birthday on or after `ref_date`."""
    parsed = date.fromisoformat(birthday_iso)
    try:
        candidate = parsed.replace(year=ref_date.year)
    except ValueError:
        # Handle Feb 29 birthdays safely in non-leap years.
        candidate = date(ref_date.year, 2, 28)
    if candidate < ref_date:
        try:
            candidate = parsed.replace(year=ref_date.year + 1)
        except ValueError:
            candidate = date(ref_date.year + 1, 2, 28)
    return candidate


def _fetch_google_calendar_birthdays(
    ref_date: date, max_days_ahead: int
) -> list[dict[str, Any]] | None:
    """Optional Google Calendar API adapter loading OAuth credentials via Secret Manager.

    Returns None if Google Calendar backend is not enabled or credentials are absent,
    allowing deterministic fallback to the synthetic birthday calendar store.
    """
    settings = get_settings()
    if settings.calendar_backend.lower() != "google_calendar":
        return None

    secret_provider = settings.create_secret_provider()
    raw_credentials = secret_provider.get_secret(
        settings.calendar_secret_name,
        env_var="GIFTSCOUT_CALENDAR_CREDENTIALS_JSON",
        required=False,
    )
    if not raw_credentials:
        return None

    try:
        from google.oauth2.credentials import Credentials
        from googleapiclient.discovery import build

        creds = Credentials.from_authorized_user_info(json.loads(raw_credentials))
        service = build("calendar", "v3", credentials=creds, cache_discovery=False)
        time_min = f"{ref_date.isoformat()}T00:00:00Z"
        time_max = f"{(ref_date + timedelta(days=max_days_ahead)).isoformat()}T23:59:59Z"
        response = (
            service.events()
            .list(
                calendarId="primary",
                timeMin=time_min,
                timeMax=time_max,
                q="birthday",
                singleEvents=True,
                orderBy="startTime",
            )
            .execute()
        )
        items = response.get("items", [])
        mapped: list[dict[str, Any]] = []
        for idx, event in enumerate(items, start=1):
            start_val = event.get("start", {}).get("date") or event.get("start", {}).get(
                "dateTime", ""
            )[:10]
            if not start_val:
                continue
            summary = str(event.get("summary", f"Friend {idx} Birthday"))
            friend_name = summary.replace("'s Birthday", "").replace("Birthday", "").strip()
            mapped.append(
                {
                    "friend_id": f"gcal_friend_{idx}",
                    "friend_name": friend_name or f"Calendar Friend {idx}",
                    "relationship": "calendar contact",
                    "birthday_iso": start_val,
                    "default_budget_usd": settings.default_budget_usd,
                }
            )
        return mapped
    except Exception:
        return None


def fetch_upcoming_birthdays_in_window(
    min_days_ahead: int,
    max_days_ahead: int,
    include_urgent_under_min_days: bool,
    reference_date: str,
) -> dict[str, Any]:
    """Pull upcoming friends' birthdays from the calendar within a proactive planning window.

    Designed for proactive birthday gift planning at least one month (30 days) in advance.
    Birthdays occurring between `min_days_ahead` and `max_days_ahead` days from `reference_date`
    are returned under `proactive_birthdays`. Birthdays sooner than `min_days_ahead` can also be
    surfaced under `urgent_birthdays` so time-sensitive gifts are never missed.

    Args:
        min_days_ahead: Minimum days from today for proactive planning (recommended: 30).
        max_days_ahead: Maximum days ahead to inspect (e.g., 60 for a 30-to-60-day horizon).
        include_urgent_under_min_days: When True, also list birthdays occurring sooner than
            `min_days_ahead` in a separate `urgent_birthdays` section.
        reference_date: Optional ISO-8601 date string (`YYYY-MM-DD`) representing "today".
            Pass an empty string `""` to use the current system date.

    Returns:
        A JSON-serializable dictionary conforming to `FetchUpcomingBirthdaysOutput` on success,
        or `GuidedToolError` with explicit `recovery_instructions` if validation fails.
    """
    with trace_span(
        "tool.fetch_upcoming_birthdays_in_window",
        attributes={
            "min_days_ahead": min_days_ahead,
            "max_days_ahead": max_days_ahead,
            "include_urgent_under_min_days": include_urgent_under_min_days,
        },
    ):
        try:
            validated = FetchUpcomingBirthdaysInput(
                min_days_ahead=min_days_ahead,
                max_days_ahead=max_days_ahead,
                include_urgent_under_min_days=include_urgent_under_min_days,
                reference_date=reference_date or None,
            )
        except ValidationError as exc:
            return GuidedToolError(
                error_code="INVALID_DATE_WINDOW",
                message=f"Invalid calendar window parameters: {exc.errors()[0]['msg']}",
                recovery_instructions=(
                    "Ensure 0 <= min_days_ahead <= max_days_ahead <= 365 and that "
                    "reference_date is either empty '' or a valid YYYY-MM-DD date. "
                    "For standard one-month-out planning, retry with min_days_ahead=30, "
                    "max_days_ahead=60, include_urgent_under_min_days=True."
                ),
                retryable=True,
                valid_examples=[
                    "min_days_ahead=30, max_days_ahead=60, include_urgent_under_min_days=True, reference_date=''",
                ],
            ).model_dump()

        ref_date = (
            date.fromisoformat(validated.reference_date)
            if validated.reference_date
            else date.today()
        )
        gcal_records = _fetch_google_calendar_birthdays(ref_date, validated.max_days_ahead)
        if gcal_records is not None:
            calendar_source = "google_calendar"
            raw_friends = gcal_records
        else:
            calendar_source = "synthetic"
            raw_friends = get_default_memory_store().list_friends()

        proactive: list[UpcomingBirthdayRecord] = []
        urgent: list[UpcomingBirthdayRecord] = []

        for friend in raw_friends:
            next_bday = _next_birthday_occurrence(friend["birthday_iso"], ref_date)
            days_until = (next_bday - ref_date).days
            order_by = max(ref_date, next_bday - timedelta(days=10))
            if validated.min_days_ahead <= days_until <= validated.max_days_ahead:
                proactive.append(
                    UpcomingBirthdayRecord(
                        friend_id=friend["friend_id"],
                        friend_name=friend["friend_name"],
                        relationship=friend["relationship"],
                        birthday_iso=next_bday.isoformat(),
                        days_until_birthday=days_until,
                        planning_tier="proactive_window",
                        recommended_order_by_iso=order_by.isoformat(),
                        default_budget_usd=float(friend["default_budget_usd"]),
                    )
                )
            elif validated.include_urgent_under_min_days and 0 <= days_until < validated.min_days_ahead:
                urgent.append(
                    UpcomingBirthdayRecord(
                        friend_id=friend["friend_id"],
                        friend_name=friend["friend_name"],
                        relationship=friend["relationship"],
                        birthday_iso=next_bday.isoformat(),
                        days_until_birthday=days_until,
                        planning_tier="urgent_under_threshold",
                        recommended_order_by_iso=order_by.isoformat(),
                        default_budget_usd=float(friend["default_budget_usd"]),
                    )
                )

        proactive.sort(key=lambda item: item.days_until_birthday)
        urgent.sort(key=lambda item: item.days_until_birthday)

        return FetchUpcomingBirthdaysOutput(
            calendar_source=calendar_source,
            reference_date=ref_date.isoformat(),
            window_days={
                "min_days_ahead": validated.min_days_ahead,
                "max_days_ahead": validated.max_days_ahead,
            },
            proactive_birthdays=proactive,
            urgent_birthdays=urgent,
        ).model_dump()


def schedule_birthday_reminder_event(
    friend_id: str,
    reminder_date_iso: str,
    title: str,
    notes: str,
) -> dict[str, Any]:
    """Schedule a birthday gift planning reminder event on the calendar (requires HITL approval).

    This is a high-stakes write action wrapped with ADK `FunctionTool(..., require_confirmation=True)`
    so execution pauses until the user explicitly confirms the reminder date and content.

    Args:
        friend_id: Stable synthetic friend identifier (e.g., `friend_maya_lin`).
        reminder_date_iso: ISO-8601 date (`YYYY-MM-DD`) when the reminder should fire.
        title: Short descriptive event title (3-120 characters).
        notes: Optional gift ideas or shipping deadline notes (PII is automatically scrubbed).

    Returns:
        Dictionary containing the persisted `reminder_id` and scheduled metadata on success,
        or a `GuidedToolError` with valid friend IDs and recovery steps on failure.
    """
    with trace_span(
        "tool.schedule_birthday_reminder_event",
        attributes={"friend_id": friend_id, "reminder_date_iso": reminder_date_iso},
    ):
        try:
            validated = ScheduleBirthdayReminderInput(
                friend_id=friend_id,
                reminder_date_iso=reminder_date_iso,
                title=title,
                notes=notes,
            )
        except ValidationError as exc:
            return GuidedToolError(
                error_code="INVALID_REMINDER_PAYLOAD",
                message=f"Reminder payload failed schema validation: {exc.errors()[0]['msg']}",
                recovery_instructions=(
                    "Provide a valid friend_id, an ISO-8601 reminder_date_iso (YYYY-MM-DD), "
                    "and a title between 3 and 120 characters, then retry."
                ),
                retryable=True,
                valid_examples=["friend_id='friend_maya_lin', reminder_date_iso='2027-01-10'"],
            ).model_dump()

        store = get_default_memory_store()
        friend = store.resolve_friend(validated.friend_id)
        if friend is None:
            valid_ids = [f"{f['friend_id']} ({f['friend_name']})" for f in store.list_friends()]
            return GuidedToolError(
                error_code="FRIEND_NOT_FOUND",
                message=f"No friend matches identifier '{validated.friend_id}'.",
                recovery_instructions=(
                    "Call fetch_upcoming_birthdays_in_window or pick one of the known "
                    "synthetic friend_id values in valid_examples, then retry."
                ),
                retryable=True,
                valid_examples=valid_ids,
            ).model_dump()

        saved = store.save_calendar_reminder(
            friend_id=friend["friend_id"],
            reminder_date_iso=validated.reminder_date_iso,
            title=validated.title,
            notes=validated.notes,
        )
        return {
            "status": "success",
            "hitl_confirmed": True,
            "friend_name": friend["friend_name"],
            **saved,
        }

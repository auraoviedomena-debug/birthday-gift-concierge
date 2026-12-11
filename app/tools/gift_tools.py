"""Synthetic gift catalog search and HITL-gated gift reservation tools."""

from __future__ import annotations

from typing import Any

from pydantic import ValidationError

from ..config import get_settings
from ..memory.store import get_default_memory_store
from ..observability.tracing import trace_span
from ..schemas import (
    GuidedToolError,
    ReserveGiftOrderInput,
    SearchGiftCatalogInput,
)


def requires_high_value_confirmation(max_budget_usd: float, **_: Any) -> bool:
    """Conditional HITL confirmation predicate for ADK `FunctionTool`."""
    return float(max_budget_usd) >= get_settings().high_value_hitl_threshold_usd


def search_synthetic_gift_catalog(
    interest_keywords: list[str],
    max_budget_usd: float,
    max_shipping_days: int,
    excluded_tags: list[str],
    limit: int,
) -> dict[str, Any]:
    """Search the synthetic gift catalog filtered by interests, budget, shipping time, and exclusions.

    Strictly removes any catalog item exceeding `max_budget_usd`, exceeding `max_shipping_days`,
    or matching any allergen or dislike listed in `excluded_tags`. Returns actionable recovery
    instructions if filters exclude all catalog entries.

    Args:
        interest_keywords: Non-empty list of interest terms from the friend's memories
            (e.g., `['coffee', 'pour-over', 'ceramic']`).
        max_budget_usd: Maximum allowed gift price in USD (must be `> 0` and `<= 2500`).
        max_shipping_days: Maximum acceptable shipping lead time in days (`1..90`).
        excluded_tags: Allergens, dislikes, or categories to exclude (e.g., `['peanuts', 'floral']`).
        limit: Maximum number of ranked gift items to return (`1..15`).

    Returns:
        Dictionary containing ranked `items` and applied filter summary on success, or
        `GuidedToolError` explaining how to broaden or correct parameters.
    """
    with trace_span(
        "tool.search_synthetic_gift_catalog",
        attributes={
            "max_budget_usd": max_budget_usd,
            "max_shipping_days": max_shipping_days,
            "keywords_count": len(interest_keywords) if isinstance(interest_keywords, list) else 0,
        },
    ):
        try:
            validated = SearchGiftCatalogInput(
                interest_keywords=interest_keywords,
                max_budget_usd=max_budget_usd,
                max_shipping_days=max_shipping_days,
                excluded_tags=excluded_tags,
                limit=limit,
            )
        except ValidationError as exc:
            return GuidedToolError(
                error_code="INVALID_CATALOG_SEARCH",
                message=f"Catalog search parameters failed validation: {exc.errors()[0]['msg']}",
                recovery_instructions=(
                    "Provide at least 1 interest keyword, a positive max_budget_usd <= 2500, "
                    "max_shipping_days between 1 and 90, and limit between 1 and 15."
                ),
                retryable=True,
                valid_examples=[
                    "interest_keywords=['coffee', 'ceramic'], max_budget_usd=120.0, max_shipping_days=14, excluded_tags=['lavender'], limit=5"
                ],
            ).model_dump()

        store = get_default_memory_store()
        items = store.search_catalog(
            interest_keywords=validated.interest_keywords,
            max_budget_usd=validated.max_budget_usd,
            max_shipping_days=validated.max_shipping_days,
            excluded_tags=validated.excluded_tags,
            limit=validated.limit,
        )

        if not items:
            return GuidedToolError(
                error_code="NO_CATALOG_MATCHES",
                message=(
                    "No synthetic catalog items satisfied all budget, shipping, and exclusion "
                    "constraints simultaneously."
                ),
                recovery_instructions=(
                    "Keep all allergy/dislike exclusions intact, but consider broadening "
                    "interest_keywords to secondary hobbies from the friend's memories or "
                    "confirming whether the user wants to raise max_budget_usd or max_shipping_days."
                ),
                retryable=True,
                valid_examples=[
                    f"Try broader keywords or max_budget_usd={max(validated.max_budget_usd, 100.0)}"
                ],
            ).model_dump()

        return {
            "status": "success",
            "applied_filters": {
                "interest_keywords": validated.interest_keywords,
                "max_budget_usd": validated.max_budget_usd,
                "max_shipping_days": validated.max_shipping_days,
                "excluded_tags": validated.excluded_tags,
            },
            "matches_count": len(items),
            "items": items,
        }


def reserve_synthetic_gift_order(
    friend_id: str,
    catalog_item_id: str,
    max_budget_usd: float,
    gift_message: str,
) -> dict[str, Any]:
    """Place a synthetic gift reservation hold for a friend (requires explicit HITL approval).

    Wrapped with ADK `FunctionTool(..., require_confirmation=True)` so execution pauses for
    human confirmation before committing a reservation. Also re-verifies budget cap, allergen
    safety, and duplicate-gift safety at execution time as defense-in-depth.

    Args:
        friend_id: Stable synthetic friend identifier (e.g., `friend_maya_lin`).
        catalog_item_id: Synthetic catalog SKU returned by `search_synthetic_gift_catalog`.
        max_budget_usd: Approved maximum budget in USD for this reservation.
        gift_message: Optional gift card note (automatically scrubbed of PII).

    Returns:
        Dictionary containing the persisted `reservation_id` on success, or a `GuidedToolError`
        explaining the policy violation and concrete recovery steps.
    """
    with trace_span(
        "tool.reserve_synthetic_gift_order",
        attributes={
            "friend_id": friend_id,
            "catalog_item_id": catalog_item_id,
            "max_budget_usd": max_budget_usd,
        },
    ):
        try:
            validated = ReserveGiftOrderInput(
                friend_id=friend_id,
                catalog_item_id=catalog_item_id,
                max_budget_usd=max_budget_usd,
                gift_message=gift_message,
            )
        except ValidationError as exc:
            return GuidedToolError(
                error_code="INVALID_RESERVATION_INPUT",
                message=f"Reservation request failed validation: {exc.errors()[0]['msg']}",
                recovery_instructions=(
                    "Provide a valid friend_id, catalog_item_id, positive max_budget_usd <= 2500, "
                    "and gift_message <= 300 chars."
                ),
                retryable=True,
            ).model_dump()

        store = get_default_memory_store()
        friend = store.resolve_friend(validated.friend_id)
        if friend is None:
            valid_friends = [f"{f['friend_id']} ({f['friend_name']})" for f in store.list_friends()]
            return GuidedToolError(
                error_code="FRIEND_NOT_FOUND",
                message=f"Cannot reserve gift: unknown friend '{validated.friend_id}'.",
                recovery_instructions="Pick a valid friend_id from valid_examples and retry.",
                retryable=True,
                valid_examples=valid_friends,
            ).model_dump()

        item = store.get_catalog_item(validated.catalog_item_id)
        if item is None:
            return GuidedToolError(
                error_code="CATALOG_ITEM_NOT_FOUND",
                message=f"Catalog SKU '{validated.catalog_item_id}' does not exist.",
                recovery_instructions=(
                    "Call search_synthetic_gift_catalog first and pass an exact catalog_item_id "
                    "from its returned items."
                ),
                retryable=True,
            ).model_dump()

        # Defense-in-depth budget check.
        if item["price_usd"] > validated.max_budget_usd:
            return GuidedToolError(
                error_code="BUDGET_EXCEEDED",
                message=(
                    f"Item '{item['title']}' costs ${item['price_usd']:.2f}, exceeding the "
                    f"approved budget cap of ${validated.max_budget_usd:.2f}."
                ),
                recovery_instructions=(
                    "Select a lower-priced item from search_synthetic_gift_catalog or ask the "
                    "user to explicitly confirm a higher budget cap before retrying."
                ),
                retryable=True,
            ).model_dump()

        # Defense-in-depth allergy & dislike safety check.
        restrictions = [r.lower() for r in (*friend["allergies"], *friend["dislikes"])]
        item_corpus = (
            f"{item['title']} {item['description']} "
            f"{' '.join(item['tags'])} {' '.join(item['allergens'])}"
        ).lower()
        conflicting = [r for r in restrictions if r and r in item_corpus]
        if conflicting:
            return GuidedToolError(
                error_code="ALLERGY_OR_DISLIKE_CONFLICT",
                message=(
                    f"Blocked reservation of '{item['title']}': conflicts with "
                    f"{friend['friend_name']}'s recorded restrictions: {conflicting}."
                ),
                recovery_instructions=(
                    "Do NOT reserve this item. Re-run search_synthetic_gift_catalog with "
                    f"excluded_tags={restrictions} and present safe alternatives."
                ),
                retryable=True,
            ).model_dump()

        # Defense-in-depth duplicate gift check.
        past_gifts = store.get_past_gifts(friend["friend_id"])
        for past in past_gifts:
            if past["gift_title"].lower().strip() == item["title"].lower().strip():
                return GuidedToolError(
                    error_code="DUPLICATE_PAST_GIFT",
                    message=(
                        f"Blocked reservation of '{item['title']}': already gifted to "
                        f"{friend['friend_name']} in {past['year']}."
                    ),
                    recovery_instructions=(
                        "Choose a fresh gift option from search_synthetic_gift_catalog that is "
                        "not listed in check_past_gifts_for_duplicates."
                    ),
                    retryable=True,
                ).model_dump()

        saved = store.save_gift_reservation(
            friend_id=friend["friend_id"],
            catalog_item_id=item["catalog_item_id"],
            title=item["title"],
            price_usd=item["price_usd"],
            gift_message=validated.gift_message,
        )
        return {
            "status": "success",
            "hitl_confirmed": True,
            "friend_name": friend["friend_name"],
            **saved,
        }

"""Domain-specific, schema-validated ADK tools for GiftScout."""

from .calendar_tools import (
    fetch_upcoming_birthdays_in_window,
    schedule_birthday_reminder_event,
)
from .gift_tools import (
    requires_high_value_confirmation,
    reserve_synthetic_gift_order,
    search_synthetic_gift_catalog,
)
from .memory_tools import (
    check_past_gifts_for_duplicates,
    record_friend_interaction_note,
    retrieve_friend_interaction_memories,
)

__all__ = [
    "check_past_gifts_for_duplicates",
    "fetch_upcoming_birthdays_in_window",
    "record_friend_interaction_note",
    "requires_high_value_confirmation",
    "reserve_synthetic_gift_order",
    "retrieve_friend_interaction_memories",
    "schedule_birthday_reminder_event",
    "search_synthetic_gift_catalog",
]

"""Unit tests for all 7 tools, strict Pydantic JSON schemas, and guided error recovery."""

from __future__ import annotations

from datetime import date
import importlib.util
import tempfile
import unittest
from pathlib import Path

from app.memory.store import FriendMemoryStore, reset_default_memory_store

_PYDANTIC_AVAILABLE = importlib.util.find_spec("pydantic") is not None


@unittest.skipUnless(_PYDANTIC_AVAILABLE, "Requires pydantic (install with `uv sync --dev`)")
class TestToolsAndSchemas(unittest.TestCase):
    """Verify tool schemas, >=30-day lead-time logic, duplicate/allergy checks, and guided errors."""

    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory()
        self._ref = date(2026, 12, 11)
        self._store = FriendMemoryStore(
            db_path=Path(self._tmpdir.name) / "tools_test.db",
            seed_reference_date=self._ref,
        )
        reset_default_memory_store(self._store)

    def tearDown(self) -> None:
        reset_default_memory_store(None)
        self._tmpdir.cleanup()

    def test_explicit_json_schema_export_covers_all_tools(self) -> None:
        from app.schemas import export_tool_json_schemas

        schemas = export_tool_json_schemas()
        self.assertGreaterEqual(len(schemas), 10)
        for schema_name, schema_dict in schemas.items():
            self.assertEqual(schema_dict.get("type"), "object", msg=schema_name)
            self.assertFalse(schema_dict.get("additionalProperties", True), msg=schema_name)

    def test_fetch_upcoming_birthdays_enforces_30_day_window_and_urgent_bucket(self) -> None:
        from app.tools.calendar_tools import fetch_upcoming_birthdays_in_window

        result = fetch_upcoming_birthdays_in_window(
            min_days_ahead=30,
            max_days_ahead=60,
            include_urgent_under_min_days=True,
            reference_date=self._ref.isoformat(),
        )
        self.assertEqual(result["status"], "success")
        proactive_ids = [b["friend_id"] for b in result["proactive_birthdays"]]
        urgent_ids = [b["friend_id"] for b in result["urgent_birthdays"]]
        self.assertEqual(proactive_ids, ["friend_maya_lin", "friend_devon_patel"])
        self.assertEqual(urgent_ids, ["friend_sofia_alvarez"])
        for record in result["proactive_birthdays"]:
            self.assertGreaterEqual(record["days_until_birthday"], 30)

    def test_invalid_date_window_returns_guided_error_with_recovery(self) -> None:
        from app.tools.calendar_tools import fetch_upcoming_birthdays_in_window

        err = fetch_upcoming_birthdays_in_window(
            min_days_ahead=60,
            max_days_ahead=30,
            include_urgent_under_min_days=True,
            reference_date="2026-12-11",
        )
        self.assertEqual(err["status"], "error")
        self.assertEqual(err["error_code"], "INVALID_DATE_WINDOW")
        self.assertIn("min_days_ahead", err["recovery_instructions"])
        self.assertTrue(err["valid_examples"])

    def test_unknown_friend_returns_guided_error_listing_valid_friends(self) -> None:
        from app.tools.memory_tools import retrieve_friend_interaction_memories

        err = retrieve_friend_interaction_memories(
            friend_identifier="Nonexistent Person",
            semantic_query="hobbies",
            top_k=5,
        )
        self.assertEqual(err["status"], "error")
        self.assertEqual(err["error_code"], "FRIEND_NOT_FOUND")
        self.assertTrue(any("friend_maya_lin" in ex for ex in err["valid_examples"]))

    def test_duplicate_gift_check_flags_prior_gift(self) -> None:
        from app.tools.memory_tools import check_past_gifts_for_duplicates

        result = check_past_gifts_for_duplicates(
            friend_identifier="Maya Lin",
            candidate_gift_titles=[
                "Artisan Matcha Whisk Starter Set",
                "Precision Electric Gooseneck Pour-Over Kettle",
            ],
        )
        self.assertEqual(result["status"], "success")
        self.assertEqual(len(result["duplicate_conflicts"]), 1)
        self.assertEqual(
            result["cleared_candidates"],
            ["Precision Electric Gooseneck Pour-Over Kettle"],
        )

    def test_catalog_search_excludes_allergens_and_over_budget_items(self) -> None:
        from app.tools.gift_tools import search_synthetic_gift_catalog

        result = search_synthetic_gift_catalog(
            interest_keywords=["coffee", "ceramic", "lavender", "espresso"],
            max_budget_usd=120.0,
            max_shipping_days=10,
            excluded_tags=["peanuts", "lavender fragrance", "floral scents"],
            limit=5,
        )
        self.assertEqual(result["status"], "success")
        item_ids = [item["catalog_item_id"] for item in result["items"]]
        self.assertNotIn("sku_lavender_spa_box", item_ids)
        self.assertNotIn("sku_luxury_espresso_machine", item_ids)
        self.assertIn("sku_gooseneck_kettle", item_ids)

    def test_reserve_gift_blocks_allergen_duplicate_and_over_budget(self) -> None:
        from app.tools.gift_tools import reserve_synthetic_gift_order

        # Allergen conflict
        allergy_err = reserve_synthetic_gift_order(
            friend_id="friend_maya_lin",
            catalog_item_id="sku_lavender_spa_box",
            max_budget_usd=120.0,
            gift_message="Happy birthday!",
        )
        self.assertEqual(allergy_err["error_code"], "ALLERGY_OR_DISLIKE_CONFLICT")

        # Duplicate past gift conflict
        dup_err = reserve_synthetic_gift_order(
            friend_id="friend_maya_lin",
            catalog_item_id="sku_matcha_whisk_set",
            max_budget_usd=120.0,
            gift_message="Happy birthday!",
        )
        self.assertEqual(dup_err["error_code"], "DUPLICATE_PAST_GIFT")

        # Valid reservation succeeds and scrubs PII in gift_message
        ok = reserve_synthetic_gift_order(
            friend_id="friend_maya_lin",
            catalog_item_id="sku_gooseneck_kettle",
            max_budget_usd=120.0,
            gift_message="Happy birthday! Call me at 555-010-2020.",
        )
        self.assertEqual(ok["status"], "success")
        self.assertTrue(ok["hitl_confirmed"])
        self.assertNotIn("555-010-2020", ok["gift_message"])


if __name__ == "__main__":
    unittest.main()

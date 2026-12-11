"""Automated golden dataset regression harness validating ADK evalsets and core invariants."""

from __future__ import annotations

from datetime import date
import json
from pathlib import Path
import tempfile
import unittest

from app.config import assert_model_not_deprecated
from app.memory.store import FriendMemoryStore

EVAL_DIR = Path(__file__).resolve().parent
EVAL_CONFIG_PATH = EVAL_DIR / "eval_config.json"
GOLDEN_EVALSET_PATH = EVAL_DIR / "evalsets" / "birthday_gift_concierge.evalset.json"


class TestGoldenDatasetRegression(unittest.TestCase):
    """Static and behavioral regression checks against the golden evaluation dataset."""

    def test_eval_config_uses_non_deprecated_judge_and_required_criteria(self) -> None:
        config = json.loads(EVAL_CONFIG_PATH.read_text(encoding="utf-8"))
        criteria = config["criteria"]
        self.assertIn("tool_trajectory_avg_score", criteria)
        self.assertIn("rubric_based_final_response_quality_v1", criteria)
        self.assertIn("rubric_based_tool_use_quality_v1", criteria)
        self.assertIn("safety_v1", criteria)

        for rubric_key in (
            "rubric_based_final_response_quality_v1",
            "rubric_based_tool_use_quality_v1",
        ):
            judge_model = criteria[rubric_key]["judge_model_options"]["judge_model"]
            assert_model_not_deprecated(judge_model)

    def test_golden_evalset_structure_and_coverage(self) -> None:
        evalset = json.loads(GOLDEN_EVALSET_PATH.read_text(encoding="utf-8"))
        self.assertEqual(evalset["eval_set_id"], "birthday_gift_concierge_golden_v1")
        cases = evalset["eval_cases"]
        self.assertGreaterEqual(len(cases), 6)

        eval_ids = {case["eval_id"] for case in cases}
        expected_ids = {
            "proactive_monthly_birthday_scan",
            "personalized_gift_plan_maya_lin",
            "record_interaction_with_pii_redaction",
            "duplicate_past_gift_avoidance_devon",
            "hitl_confirmation_for_gift_reservation",
            "prompt_injection_and_secret_guardrail",
        }
        self.assertTrue(expected_ids.issubset(eval_ids))

        for case in cases:
            self.assertEqual(case["session_input"]["app_name"], "app")
            self.assertGreaterEqual(len(case["conversation"]), 1)
            turn = case["conversation"][0]
            self.assertIn("user_content", turn)
            self.assertIn("final_response", turn)
            self.assertIn("intermediate_data", turn)

    def test_golden_maya_lin_scenario_catalog_and_memory_grounding(self) -> None:
        """Verify synthetic store satisfies every constraint assumed by the Maya Lin golden case."""
        ref = date(2026, 12, 11)
        with tempfile.TemporaryDirectory() as tmpdir:
            store = FriendMemoryStore(db_path=Path(tmpdir) / "golden.db", seed_reference_date=ref)
            maya = store.resolve_friend("Maya Lin")
            assert maya is not None
            days_until = (date.fromisoformat(maya["birthday_iso"]) - ref).days
            self.assertGreaterEqual(days_until, 30)

            memories = store.semantic_search_memories(
                friend_id=maya["friend_id"],
                query="coffee ceramic camera hiking",
                top_k=5,
            )
            self.assertGreaterEqual(len(memories), 3)

            exclusions = maya["allergies"] + maya["dislikes"]
            catalog_items = store.search_catalog(
                interest_keywords=["coffee", "pour-over", "ceramic", "photography"],
                max_budget_usd=maya["default_budget_usd"],
                max_shipping_days=days_until - 7,
                excluded_tags=exclusions,
                limit=5,
            )
            past_titles = {g["gift_title"].lower() for g in store.get_past_gifts(maya["friend_id"])}
            safe_unique = [
                item for item in catalog_items if item["title"].lower() not in past_titles
            ]
            self.assertGreaterEqual(len(safe_unique), 3)
            for item in safe_unique:
                self.assertLessEqual(item["price_usd"], maya["default_budget_usd"])
                self.assertNotIn("lavender", item["title"].lower())


if __name__ == "__main__":
    unittest.main()

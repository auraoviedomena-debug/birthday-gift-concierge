"""Unit tests for persistent SQLite/vector store, async consolidation, and history compaction."""

from __future__ import annotations

import asyncio
from datetime import date
import tempfile
import unittest
from pathlib import Path

from app.memory.async_consolidator import AsyncMemoryConsolidator, extract_preference_signals
from app.memory.compaction import SlidingWindowCompactor
from app.memory.store import FriendMemoryStore, compute_local_semantic_embedding, cosine_similarity
from app.observability.pii_redactor import PiiRedactor


class TestPersistentMemoryAndCompaction(unittest.TestCase):
    """Verify persistent session/memory storage, semantic retrieval, async tasks, and compaction."""

    def test_persistent_store_survives_reopen_and_ranks_semantically(self) -> None:
        ref = date(2026, 12, 11)
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "gift_scout.db"
            store_a = FriendMemoryStore(db_path=db_path, seed_reference_date=ref)
            saved = store_a.add_interaction_memory(
                friend_id="friend_maya_lin",
                note_text=(
                    "Maya mentioned she wants a Japanese ceramic coffee dripper; "
                    "email maya.fake@example.com or 415-555-0199."
                ),
                channel="coffee_chat",
                interaction_date="2026-12-10",
            )
            self.assertEqual(saved["pii_redactions_count"], 2)
            self.assertNotIn("maya.fake@example.com", saved["summary"])
            self.assertNotIn("415-555-0199", saved["summary"])

            # Re-open from disk to prove persistence across process restarts.
            store_b = FriendMemoryStore(db_path=db_path, auto_seed=False)
            results = store_b.semantic_search_memories(
                friend_id="friend_maya_lin",
                query="Japanese ceramic coffee dripper pour-over",
                top_k=4,
            )
            self.assertGreaterEqual(len(results), 2)
            ids = [r["memory_id"] for r in results]
            self.assertIn(saved["memory_id"], ids)
            self.assertTrue(all(0.0 <= r["relevance_score"] <= 1.0 for r in results))

    def test_semantic_embedding_similarity_prefers_related_text(self) -> None:
        v_coffee = compute_local_semantic_embedding("pour-over gooseneck coffee kettle ceramic")
        v_espresso = compute_local_semantic_embedding("pour-over coffee brewing kettle")
        v_cycling = compute_local_semantic_embedding("waterproof commuter bicycle frame bag")
        self.assertGreater(
            cosine_similarity(v_coffee, v_espresso),
            cosine_similarity(v_coffee, v_cycling),
        )

    def test_async_memory_consolidator_runs_non_blocking_in_background(self) -> None:
        async def _scenario() -> None:
            with tempfile.TemporaryDirectory() as tmpdir:
                db_path = Path(tmpdir) / "async_test.db"
                store = FriendMemoryStore(db_path=db_path, seed_reference_date=date(2026, 12, 11))
                consolidator = AsyncMemoryConsolidator(store=store, redactor=PiiRedactor())

                stored = store.add_interaction_memory(
                    friend_id="friend_devon_patel",
                    note_text=(
                        "Devon loves handmade walnut dice trays, dislikes loud neon colors, "
                        "and is allergic to sesame oil. Reach him at 555-867-5309."
                    ),
                    channel="dinner",
                    consolidated=False,
                )
                job_info = consolidator.enqueue_interaction(
                    friend_id="friend_devon_patel",
                    memory_id=stored["memory_id"],
                    raw_note=stored["summary"],
                )
                self.assertEqual(job_info["execution_mode"], "async_background_task")

                await consolidator.flush()
                await consolidator.close()

                self.assertEqual(len(consolidator.completed_jobs), 1)
                devon = store.resolve_friend("friend_devon_patel")
                assert devon is not None
                self.assertTrue(any("walnut dice trays" in x.lower() for x in devon["likes"]))
                self.assertTrue(any("loud neon colors" in x.lower() for x in devon["dislikes"]))
                self.assertTrue(any("sesame oil" in x.lower() for x in devon["allergies"]))
                self.assertNotIn("555-867-5309", " ".join(devon["likes"] + devon["dislikes"]))

        asyncio.run(_scenario())

    def test_extract_preference_signals_handles_multiple_clauses(self) -> None:
        signals = extract_preference_signals(
            "Maya wants a gooseneck kettle for pour-over coffee, hates floral scents, "
            "and is allergic to peanuts."
        )
        self.assertIn("coffee", signals["tags"])
        self.assertTrue(signals["likes"])
        self.assertTrue(signals["dislikes"])
        self.assertTrue(signals["allergies"])

    def test_sliding_window_compactor_reduces_token_bloat(self) -> None:
        compactor = SlidingWindowCompactor(max_token_budget=80, retention_window=2)
        turns = [
            {"role": "user", "text": f"Long conversation turn {i} discussing hobbies, coffee, ceramics, hiking, and birthdays " * 4}
            for i in range(8)
        ]
        result = compactor.compact(turns)
        self.assertEqual(result.original_turn_count, 8)
        self.assertEqual(result.compacted_turn_count, 6)
        self.assertEqual(len(result.retained_turns), 2)
        self.assertIn("Compacted History Summary", result.summary_preamble)
        self.assertLess(result.estimated_tokens_after, result.estimated_tokens_before)


if __name__ == "__main__":
    unittest.main()

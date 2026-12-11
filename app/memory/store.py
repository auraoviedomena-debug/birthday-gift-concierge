"""Persistent SQLite + semantic vector store for friends, birthdays, memories, and gifts."""

from __future__ import annotations

from datetime import date, datetime, timezone
import hashlib
import json
import math
from pathlib import Path
import re
import sqlite3
from typing import Any
import uuid

from ..config import get_settings
from ..data.synthetic_seed import build_synthetic_seed_data
from ..observability.pii_redactor import PiiRedactor
from ..observability.tracing import trace_span

_VECTOR_DIMS = 64
_TOKEN_RE = re.compile(r"[a-z0-9]{2,}")


def compute_local_semantic_embedding(text: str, dims: int = _VECTOR_DIMS) -> list[float]:
    """Compute a deterministic L2-normalized hashed n-gram vector for offline semantic retrieval.

    In GCP production deployments with `GIFTSCOUT_MEMORY_BACKEND=vertex_vector_search`,
    `VertexAiVectorSearchAdapter` generates dense embeddings via `gemini-embedding-001`.
    """
    tokens = _TOKEN_RE.findall(text.lower())
    if not tokens:
        return [0.0] * dims

    # Combine unigrams and character 3-grams so morphological variants (hike/hiking) overlap.
    features: list[str] = list(tokens)
    for token in tokens:
        if len(token) >= 4:
            for idx in range(len(token) - 2):
                features.append(f"ng:{token[idx : idx + 3]}")

    vector = [0.0] * dims
    for feat in features:
        digest = hashlib.blake2b(feat.encode("utf-8"), digest_size=8).digest()
        bucket = int.from_bytes(digest[:4], "big") % dims
        sign = 1.0 if (digest[4] & 1) == 0 else -1.0
        vector[bucket] += sign

    norm = math.sqrt(sum(v * v for v in vector))
    if norm == 0.0:
        return vector
    return [round(v / norm, 6) for v in vector]


def cosine_similarity(vec_a: list[float], vec_b: list[float]) -> float:
    """Compute bounded cosine similarity in [0.0, 1.0] for ranking memories."""
    if not vec_a or not vec_b or len(vec_a) != len(vec_b):
        return 0.0
    dot = sum(a * b for a, b in zip(vec_a, vec_b))
    # Map [-1, 1] -> [0, 1] while preserving ordering for unit vectors.
    return max(0.0, min(1.0, (dot + 1.0) / 2.0))


class VertexAiVectorSearchAdapter:
    """Optional Vertex AI Vector Search + `gemini-embedding-001` retrieval adapter."""

    def __init__(
        self,
        *,
        project_id: str,
        location: str,
        index_endpoint: str,
        embedding_model: str = "gemini-embedding-001",
    ) -> None:
        self._project_id = project_id
        self._location = location
        self._index_endpoint = index_endpoint
        self._embedding_model = embedding_model

    @property
    def is_configured(self) -> bool:
        return bool(self._project_id and self._index_endpoint)

    def embed_text(self, text: str) -> list[float]:
        """Embed text with Vertex AI `gemini-embedding-001`, falling back cleanly if offline."""
        if not self.is_configured:
            return compute_local_semantic_embedding(text)
        try:
            from google import genai

            client = genai.Client(
                vertexai=True,
                project=self._project_id,
                location=self._location,
            )
            response = client.models.embed_content(
                model=self._embedding_model,
                contents=text,
            )
            values = response.embeddings[0].values
            return [float(x) for x in values]
        except Exception:
            return compute_local_semantic_embedding(text)


class FriendMemoryStore:
    """SQLite-backed persistent database + vector similarity store surviving process restarts."""

    def __init__(
        self,
        db_path: str | Path,
        *,
        redactor: PiiRedactor | None = None,
        seed_reference_date: date | None = None,
        auto_seed: bool = True,
    ) -> None:
        self._db_path = Path(db_path)
        self._db_path.parent.mkdir(parents=True, exist_ok=True)
        self._redactor = redactor or PiiRedactor()
        self._init_schema()
        if auto_seed and self._is_empty():
            self.seed_synthetic_data(reference_date=seed_reference_date)

    @property
    def db_path(self) -> Path:
        return self._db_path

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self._db_path)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_schema(self) -> None:
        with self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS friends (
                    friend_id TEXT PRIMARY KEY,
                    friend_name TEXT NOT NULL,
                    relationship TEXT NOT NULL,
                    birthday_iso TEXT NOT NULL,
                    default_budget_usd REAL NOT NULL,
                    likes_json TEXT NOT NULL,
                    dislikes_json TEXT NOT NULL,
                    allergies_json TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS interaction_memories (
                    memory_id TEXT PRIMARY KEY,
                    friend_id TEXT NOT NULL,
                    interaction_date TEXT NOT NULL,
                    channel TEXT NOT NULL,
                    summary TEXT NOT NULL,
                    tags_json TEXT NOT NULL,
                    embedding_json TEXT NOT NULL,
                    consolidated INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL,
                    FOREIGN KEY (friend_id) REFERENCES friends(friend_id)
                );

                CREATE TABLE IF NOT EXISTS past_gifts (
                    gift_id TEXT PRIMARY KEY,
                    friend_id TEXT NOT NULL,
                    year INTEGER NOT NULL,
                    gift_title TEXT NOT NULL,
                    category TEXT NOT NULL,
                    price_usd REAL NOT NULL,
                    FOREIGN KEY (friend_id) REFERENCES friends(friend_id)
                );

                CREATE TABLE IF NOT EXISTS gift_catalog (
                    catalog_item_id TEXT PRIMARY KEY,
                    title TEXT NOT NULL,
                    category TEXT NOT NULL,
                    price_usd REAL NOT NULL,
                    shipping_lead_days INTEGER NOT NULL,
                    tags_json TEXT NOT NULL,
                    allergens_json TEXT NOT NULL,
                    description TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS calendar_reminders (
                    reminder_id TEXT PRIMARY KEY,
                    friend_id TEXT NOT NULL,
                    reminder_date_iso TEXT NOT NULL,
                    title TEXT NOT NULL,
                    notes TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS gift_reservations (
                    reservation_id TEXT PRIMARY KEY,
                    friend_id TEXT NOT NULL,
                    catalog_item_id TEXT NOT NULL,
                    title TEXT NOT NULL,
                    price_usd REAL NOT NULL,
                    gift_message TEXT NOT NULL,
                    status TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                """
            )

    def _is_empty(self) -> bool:
        with self._connect() as conn:
            row = conn.execute("SELECT COUNT(*) AS cnt FROM friends").fetchone()
            return int(row["cnt"]) == 0

    def seed_synthetic_data(self, reference_date: date | None = None) -> None:
        """Populate strictly synthetic seed friends, interactions, past gifts, and catalog."""
        seed = build_synthetic_seed_data(reference_date=reference_date)
        now_iso = datetime.now(timezone.utc).isoformat()
        with self._connect() as conn:
            for friend in seed["friends"]:
                conn.execute(
                    """
                    INSERT OR REPLACE INTO friends (
                        friend_id, friend_name, relationship, birthday_iso,
                        default_budget_usd, likes_json, dislikes_json, allergies_json, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        friend["friend_id"],
                        friend["friend_name"],
                        friend["relationship"],
                        friend["birthday_iso"],
                        float(friend["default_budget_usd"]),
                        json.dumps(friend["likes"]),
                        json.dumps(friend["dislikes"]),
                        json.dumps(friend["allergies"]),
                        now_iso,
                    ),
                )

            for item in seed["interactions"]:
                scrubbed_summary = self._redactor.redact_text(item["summary"])
                embedding = compute_local_semantic_embedding(
                    f"{scrubbed_summary} {' '.join(item['tags'])}"
                )
                conn.execute(
                    """
                    INSERT OR REPLACE INTO interaction_memories (
                        memory_id, friend_id, interaction_date, channel, summary,
                        tags_json, embedding_json, consolidated, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, 1, ?)
                    """,
                    (
                        item["memory_id"],
                        item["friend_id"],
                        item["interaction_date"],
                        item["channel"],
                        scrubbed_summary,
                        json.dumps(item["tags"]),
                        json.dumps(embedding),
                        now_iso,
                    ),
                )

            for gift in seed["past_gifts"]:
                conn.execute(
                    """
                    INSERT OR REPLACE INTO past_gifts (
                        gift_id, friend_id, year, gift_title, category, price_usd
                    ) VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (
                        gift["gift_id"],
                        gift["friend_id"],
                        int(gift["year"]),
                        gift["gift_title"],
                        gift["category"],
                        float(gift["price_usd"]),
                    ),
                )

            for sku in seed["catalog"]:
                conn.execute(
                    """
                    INSERT OR REPLACE INTO gift_catalog (
                        catalog_item_id, title, category, price_usd,
                        shipping_lead_days, tags_json, allergens_json, description
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        sku["catalog_item_id"],
                        sku["title"],
                        sku["category"],
                        float(sku["price_usd"]),
                        int(sku["shipping_lead_days"]),
                        json.dumps(sku["tags"]),
                        json.dumps(sku["allergens"]),
                        sku["description"],
                    ),
                )

    def _row_to_friend(self, row: sqlite3.Row) -> dict[str, Any]:
        return {
            "friend_id": row["friend_id"],
            "friend_name": row["friend_name"],
            "relationship": row["relationship"],
            "birthday_iso": row["birthday_iso"],
            "default_budget_usd": float(row["default_budget_usd"]),
            "likes": json.loads(row["likes_json"]),
            "dislikes": json.loads(row["dislikes_json"]),
            "allergies": json.loads(row["allergies_json"]),
        }

    def list_friends(self) -> list[dict[str, Any]]:
        """List all persisted synthetic friend profiles."""
        with self._connect() as conn:
            rows = conn.execute("SELECT * FROM friends ORDER BY friend_name ASC").fetchall()
        return [self._row_to_friend(r) for r in rows]

    def resolve_friend(self, identifier: str) -> dict[str, Any] | None:
        """Resolve a friend by exact friend_id, exact display name, or unambiguous substring."""
        needle = identifier.strip().lower()
        if not needle:
            return None
        friends = self.list_friends()
        for friend in friends:
            if friend["friend_id"].lower() == needle or friend["friend_name"].lower() == needle:
                return friend
        partial = [
            f
            for f in friends
            if needle in f["friend_name"].lower() or needle in f["friend_id"].lower()
        ]
        if len(partial) == 1:
            return partial[0]
        return None

    def add_interaction_memory(
        self,
        *,
        friend_id: str,
        note_text: str,
        channel: str = "coffee_chat",
        interaction_date: str | None = None,
        tags: list[str] | None = None,
        consolidated: bool = False,
    ) -> dict[str, Any]:
        """Scrub PII from an interaction note and persist it with its semantic vector."""
        with trace_span("memory_store.add_interaction", attributes={"friend_id": friend_id}):
            redaction = self._redactor.redact_text_with_report(note_text)
            clean_tags = sorted({t.strip().lower() for t in (tags or []) if t.strip()})
            embedding = compute_local_semantic_embedding(
                f"{redaction.redacted_text} {' '.join(clean_tags)}"
            )
            memory_id = f"mem_{uuid.uuid4().hex[:10]}"
            date_iso = interaction_date or date.today().isoformat()
            now_iso = datetime.now(timezone.utc).isoformat()

            with self._connect() as conn:
                conn.execute(
                    """
                    INSERT INTO interaction_memories (
                        memory_id, friend_id, interaction_date, channel, summary,
                        tags_json, embedding_json, consolidated, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        memory_id,
                        friend_id,
                        date_iso,
                        channel,
                        redaction.redacted_text,
                        json.dumps(clean_tags),
                        json.dumps(embedding),
                        1 if consolidated else 0,
                        now_iso,
                    ),
                )

            return {
                "memory_id": memory_id,
                "friend_id": friend_id,
                "interaction_date": date_iso,
                "channel": channel,
                "summary": redaction.redacted_text,
                "tags": clean_tags,
                "pii_redactions_count": redaction.redactions_count,
                "pii_entities_scrubbed": redaction.entity_types_found,
                "consolidated": consolidated,
            }

    def semantic_search_memories(
        self,
        *,
        friend_id: str,
        query: str,
        top_k: int = 6,
    ) -> list[dict[str, Any]]:
        """Retrieve a friend's interactions ranked by semantic cosine similarity + keyword overlap."""
        with trace_span(
            "memory_store.semantic_search",
            attributes={"friend_id": friend_id, "top_k": top_k},
        ):
            query_vec = compute_local_semantic_embedding(query)
            query_tokens = set(_TOKEN_RE.findall(query.lower()))

            with self._connect() as conn:
                rows = conn.execute(
                    """
                    SELECT memory_id, interaction_date, channel, summary, tags_json, embedding_json
                    FROM interaction_memories
                    WHERE friend_id = ?
                    ORDER BY interaction_date DESC
                    """,
                    (friend_id,),
                ).fetchall()

            scored: list[dict[str, Any]] = []
            for row in rows:
                tags = json.loads(row["tags_json"])
                mem_vec = json.loads(row["embedding_json"])
                vec_sim = cosine_similarity(query_vec, mem_vec)
                mem_tokens = set(_TOKEN_RE.findall(f"{row['summary']} {' '.join(tags)}".lower()))
                lexical = (
                    len(query_tokens & mem_tokens) / max(1, len(query_tokens))
                    if query_tokens
                    else 0.0
                )
                combined = round(min(1.0, (0.75 * vec_sim) + (0.25 * lexical)), 4)
                scored.append(
                    {
                        "memory_id": row["memory_id"],
                        "interaction_date": row["interaction_date"],
                        "channel": row["channel"],
                        "summary": row["summary"],
                        "tags": tags,
                        "relevance_score": combined,
                    }
                )

            scored.sort(key=lambda item: (item["relevance_score"], item["interaction_date"]), reverse=True)
            return scored[:top_k]

    def merge_consolidated_preferences(
        self,
        *,
        friend_id: str,
        memory_id: str,
        new_likes: list[str],
        new_dislikes: list[str],
        new_allergies: list[str],
        extracted_tags: list[str],
    ) -> dict[str, Any] | None:
        """Persist consolidated preference facts extracted asynchronously from an interaction."""
        friend = self.resolve_friend(friend_id)
        if friend is None:
            return None

        def _merge(existing: list[str], additions: list[str]) -> list[str]:
            seen = {x.lower(): x for x in existing}
            for item in additions:
                cleaned = self._redactor.redact_text(item).strip()
                if cleaned and cleaned.lower() not in seen:
                    seen[cleaned.lower()] = cleaned
            return list(seen.values())

        likes = _merge(friend["likes"], new_likes)
        dislikes = _merge(friend["dislikes"], new_dislikes)
        allergies = _merge(friend["allergies"], new_allergies)
        now_iso = datetime.now(timezone.utc).isoformat()

        with self._connect() as conn:
            conn.execute(
                """
                UPDATE friends
                SET likes_json = ?, dislikes_json = ?, allergies_json = ?, updated_at = ?
                WHERE friend_id = ?
                """,
                (
                    json.dumps(likes),
                    json.dumps(dislikes),
                    json.dumps(allergies),
                    now_iso,
                    friend_id,
                ),
            )
            row = conn.execute(
                "SELECT summary, tags_json FROM interaction_memories WHERE memory_id = ?",
                (memory_id,),
            ).fetchone()
            if row is not None:
                merged_tags = sorted(set(json.loads(row["tags_json"])) | set(extracted_tags))
                new_embedding = compute_local_semantic_embedding(
                    f"{row['summary']} {' '.join(merged_tags)}"
                )
                conn.execute(
                    """
                    UPDATE interaction_memories
                    SET tags_json = ?, embedding_json = ?, consolidated = 1
                    WHERE memory_id = ?
                    """,
                    (json.dumps(merged_tags), json.dumps(new_embedding), memory_id),
                )

        return {
            "friend_id": friend_id,
            "likes": likes,
            "dislikes": dislikes,
            "allergies": allergies,
        }

    def get_past_gifts(self, friend_id: str) -> list[dict[str, Any]]:
        """Fetch previously given gifts for duplicate prevention."""
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT gift_id, year, gift_title, category, price_usd
                FROM past_gifts
                WHERE friend_id = ?
                ORDER BY year DESC
                """,
                (friend_id,),
            ).fetchall()
        return [
            {
                "gift_id": r["gift_id"],
                "year": int(r["year"]),
                "gift_title": r["gift_title"],
                "category": r["category"],
                "price_usd": float(r["price_usd"]),
            }
            for r in rows
        ]

    def search_catalog(
        self,
        *,
        interest_keywords: list[str],
        max_budget_usd: float,
        max_shipping_days: int = 21,
        excluded_tags: list[str] | None = None,
        limit: int = 5,
    ) -> list[dict[str, Any]]:
        """Query the synthetic gift catalog with strict budget, shipping, and allergen exclusions."""
        exclusions = {e.strip().lower() for e in (excluded_tags or []) if e.strip()}
        query_text = " ".join(interest_keywords)
        query_vec = compute_local_semantic_embedding(query_text)
        query_tokens = set(_TOKEN_RE.findall(query_text.lower()))

        with self._connect() as conn:
            rows = conn.execute("SELECT * FROM gift_catalog").fetchall()

        matches: list[dict[str, Any]] = []
        for row in rows:
            price = float(row["price_usd"])
            lead_days = int(row["shipping_lead_days"])
            if price > max_budget_usd or lead_days > max_shipping_days:
                continue

            tags = [t.lower() for t in json.loads(row["tags_json"])]
            allergens = [a.lower() for a in json.loads(row["allergens_json"])]
            searchable_text = f"{row['title']} {row['category']} {row['description']} {' '.join(tags)} {' '.join(allergens)}".lower()

            # Hard exclusion check against allergies and dislikes.
            if any(excl in searchable_text for excl in exclusions):
                continue

            item_vec = compute_local_semantic_embedding(searchable_text)
            vec_sim = cosine_similarity(query_vec, item_vec)
            item_tokens = set(_TOKEN_RE.findall(searchable_text))
            keyword_overlap = (
                len(query_tokens & item_tokens) / max(1, len(query_tokens))
                if query_tokens
                else 0.0
            )
            match_score = round((0.6 * keyword_overlap) + (0.4 * vec_sim), 4)
            matches.append(
                {
                    "catalog_item_id": row["catalog_item_id"],
                    "title": row["title"],
                    "category": row["category"],
                    "price_usd": price,
                    "shipping_lead_days": lead_days,
                    "tags": tags,
                    "description": row["description"],
                    "match_score": match_score,
                }
            )

        matches.sort(key=lambda item: (item["match_score"], -item["price_usd"]), reverse=True)
        return matches[:limit]

    def get_catalog_item(self, catalog_item_id: str) -> dict[str, Any] | None:
        """Fetch a single synthetic catalog SKU by ID."""
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM gift_catalog WHERE catalog_item_id = ?",
                (catalog_item_id,),
            ).fetchone()
        if row is None:
            return None
        return {
            "catalog_item_id": row["catalog_item_id"],
            "title": row["title"],
            "category": row["category"],
            "price_usd": float(row["price_usd"]),
            "shipping_lead_days": int(row["shipping_lead_days"]),
            "tags": json.loads(row["tags_json"]),
            "allergens": json.loads(row["allergens_json"]),
            "description": row["description"],
        }

    def save_calendar_reminder(
        self,
        *,
        friend_id: str,
        reminder_date_iso: str,
        title: str,
        notes: str,
    ) -> dict[str, Any]:
        """Persist a confirmed birthday planning reminder."""
        reminder_id = f"rem_{uuid.uuid4().hex[:10]}"
        clean_notes = self._redactor.redact_text(notes)
        now_iso = datetime.now(timezone.utc).isoformat()
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO calendar_reminders (
                    reminder_id, friend_id, reminder_date_iso, title, notes, created_at
                ) VALUES (?, ?, ?, ?, ?, ?)
                """,
                (reminder_id, friend_id, reminder_date_iso, title, clean_notes, now_iso),
            )
        return {
            "reminder_id": reminder_id,
            "friend_id": friend_id,
            "reminder_date_iso": reminder_date_iso,
            "title": title,
            "notes": clean_notes,
            "created_at": now_iso,
        }

    def save_gift_reservation(
        self,
        *,
        friend_id: str,
        catalog_item_id: str,
        title: str,
        price_usd: float,
        gift_message: str,
    ) -> dict[str, Any]:
        """Persist a confirmed synthetic gift reservation."""
        reservation_id = f"res_{uuid.uuid4().hex[:10]}"
        clean_message = self._redactor.redact_text(gift_message)
        now_iso = datetime.now(timezone.utc).isoformat()
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO gift_reservations (
                    reservation_id, friend_id, catalog_item_id, title,
                    price_usd, gift_message, status, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, 'reserved_synthetic', ?)
                """,
                (
                    reservation_id,
                    friend_id,
                    catalog_item_id,
                    title,
                    float(price_usd),
                    clean_message,
                    now_iso,
                ),
            )
        return {
            "reservation_id": reservation_id,
            "friend_id": friend_id,
            "catalog_item_id": catalog_item_id,
            "title": title,
            "price_usd": float(price_usd),
            "gift_message": clean_message,
            "status": "reserved_synthetic",
            "created_at": now_iso,
        }


_DEFAULT_STORE: FriendMemoryStore | None = None


def get_default_memory_store() -> FriendMemoryStore:
    """Return process-wide persistent FriendMemoryStore."""
    global _DEFAULT_STORE
    if _DEFAULT_STORE is None:
        settings = get_settings()
        redactor = PiiRedactor(
            project_id=settings.project_id,
            enable_cloud_dlp=settings.enable_cloud_dlp,
        )
        _DEFAULT_STORE = FriendMemoryStore(db_path=settings.db_path, redactor=redactor)
    return _DEFAULT_STORE


def reset_default_memory_store(store: FriendMemoryStore | None = None) -> None:
    """Override or clear the default FriendMemoryStore (used in tests)."""
    global _DEFAULT_STORE
    _DEFAULT_STORE = store

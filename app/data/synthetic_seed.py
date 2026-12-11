"""Strictly synthetic friends, calendar birthdays, ongoing interactions, and gift catalog.

All people, dates, preferences, and catalog items are 100% fictional. Birthday offsets
are computed relative to a reference date so the >=30-day planning window (`30..60` days)
and `<30`-day urgent alerts remain deterministic whenever tests or demos run.
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any


def build_synthetic_seed_data(reference_date: date | None = None) -> dict[str, Any]:
    """Generate deterministic synthetic friends, memories, past gifts, and catalog items."""
    ref = reference_date or date.today()

    def offset_iso(days: int) -> str:
        return (ref + timedelta(days=days)).isoformat()

    friends: list[dict[str, Any]] = [
        {
            "friend_id": "friend_maya_lin",
            "friend_name": "Maya Lin",
            "relationship": "hiking club friend",
            "birthday_iso": offset_iso(35),  # Inside >=30d proactive window
            "default_budget_usd": 120.0,
            "likes": [
                "pour-over specialty coffee",
                "minimalist ceramic mugs",
                "trail photography",
                "matcha lattes",
            ],
            "dislikes": ["floral scents", "novelty gag gifts"],
            "allergies": ["peanuts", "lavender fragrance"],
        },
        {
            "friend_id": "friend_devon_patel",
            "friend_name": "Devon Patel",
            "relationship": "board game group teammate",
            "birthday_iso": offset_iso(47),  # Inside >=30d proactive window
            "default_budget_usd": 140.0,
            "likes": [
                "strategy board games",
                "sourdough baking",
                "cast iron cookware",
                "lo-fi vinyl records",
            ],
            "dislikes": ["plastic clutter", "bright neon apparel"],
            "allergies": ["shellfish"],
        },
        {
            "friend_id": "friend_sofia_alvarez",
            "friend_name": "Sofia Alvarez",
            "relationship": "running partner",
            "birthday_iso": offset_iso(14),  # Urgent (<30 days out)
            "default_budget_usd": 90.0,
            "likes": [
                "marathon recovery gear",
                "herbal loose-leaf tea",
                "audiobooks on sci-fi",
            ],
            "dislikes": ["heavy wool", "caffeine after noon"],
            "allergies": ["tree nuts"],
        },
        {
            "friend_id": "friend_marcus_chen",
            "friend_name": "Marcus Chen",
            "relationship": "college roommate",
            "birthday_iso": offset_iso(88),  # Beyond default 60-day window
            "default_budget_usd": 150.0,
            "likes": [
                "mechanical keyboards",
                "urban cycling",
                "sci-fi graphic novels",
            ],
            "dislikes": ["scented candles", "single-use gadgets"],
            "allergies": [],
        },
    ]

    interactions: list[dict[str, Any]] = [
        {
            "memory_id": "mem_maya_001",
            "friend_id": "friend_maya_lin",
            "interaction_date": offset_iso(-22),
            "channel": "coffee_chat",
            "summary": (
                "Maya mentioned her old drip coffee maker broke and she wants to learn "
                "pour-over brewing with a precision gooseneck kettle."
            ),
            "tags": ["coffee", "pour-over", "kettle", "kitchen"],
        },
        {
            "memory_id": "mem_maya_002",
            "friend_id": "friend_maya_lin",
            "interaction_date": offset_iso(-12),
            "channel": "text_message",
            "summary": (
                "After a sunrise trail hike, Maya admired handmade stoneware ceramic coffee "
                "cups and noted she gets headaches from lavender or floral scents."
            ),
            "tags": ["ceramic", "coffee", "hiking", "dislike:floral", "allergy:lavender"],
        },
        {
            "memory_id": "mem_maya_003",
            "friend_id": "friend_maya_lin",
            "interaction_date": offset_iso(-5),
            "channel": "coffee_chat",
            "summary": (
                "Maya is upgrading her mirrorless camera strap for weekend landscape hikes "
                "and wants something weather-resistant and understated."
            ),
            "tags": ["photography", "hiking", "camera_strap", "outdoors"],
        },
        {
            "memory_id": "mem_devon_001",
            "friend_id": "friend_devon_patel",
            "interaction_date": offset_iso(-18),
            "channel": "dinner",
            "summary": (
                "Devon baked a country sourdough loaf and complained that his old baking "
                "thermometer is inaccurate and he wants a sturdy wooden banneton proofing set."
            ),
            "tags": ["sourdough", "baking", "kitchen", "bread"],
        },
        {
            "memory_id": "mem_devon_002",
            "friend_id": "friend_devon_patel",
            "interaction_date": offset_iso(-9),
            "channel": "text_message",
            "summary": (
                "Devon hosted board game night and said a recessed neoprene game table mat "
                "or wooden organizer tray would make Wingspan and Brass sessions cleaner."
            ),
            "tags": ["board_games", "wood", "tabletop", "organizer"],
        },
        {
            "memory_id": "mem_devon_003",
            "friend_id": "friend_devon_patel",
            "interaction_date": offset_iso(-3),
            "channel": "phone_call",
            "summary": (
                "Devon just set up a turntable corner in his apartment and is collecting "
                "chill jazz and instrumental lo-fi vinyl records."
            ),
            "tags": ["vinyl", "music", "jazz", "turntable"],
        },
        {
            "memory_id": "mem_sofia_001",
            "friend_id": "friend_sofia_alvarez",
            "interaction_date": offset_iso(-10),
            "channel": "coffee_chat",
            "summary": (
                "Sofia finished a half-marathon and said she wants a compact percussion "
                "recovery roller and caffeine-free chamomile/rooibos loose-leaf tea."
            ),
            "tags": ["running", "recovery", "herbal_tea", "caffeine_free"],
        },
        {
            "memory_id": "mem_marcus_001",
            "friend_id": "friend_marcus_chen",
            "interaction_date": offset_iso(-15),
            "channel": "text_message",
            "summary": (
                "Marcus is building a quiet tactile mechanical keyboard and commutes daily "
                "by bike in the rain, so waterproof frame bags caught his eye."
            ),
            "tags": ["mechanical_keyboard", "cycling", "waterproof", "commute"],
        },
    ]

    past_gifts: list[dict[str, Any]] = [
        {
            "gift_id": "past_maya_2025",
            "friend_id": "friend_maya_lin",
            "year": ref.year - 1,
            "gift_title": "Artisan Matcha Whisk Starter Set",
            "category": "tea_and_matcha",
            "price_usd": 58.0,
        },
        {
            "gift_id": "past_devon_2025",
            "friend_id": "friend_devon_patel",
            "year": ref.year - 1,
            "gift_title": "Enameled Cast Iron Dutch Oven",
            "category": "cookware",
            "price_usd": 135.0,
        },
        {
            "gift_id": "past_sofia_2025",
            "friend_id": "friend_sofia_alvarez",
            "year": ref.year - 1,
            "gift_title": "Insulated Stainless Running Flask Pair",
            "category": "running",
            "price_usd": 48.0,
        },
    ]

    catalog: list[dict[str, Any]] = [
        {
            "catalog_item_id": "sku_gooseneck_kettle",
            "title": "Precision Electric Gooseneck Pour-Over Kettle",
            "category": "coffee",
            "price_usd": 98.0,
            "shipping_lead_days": 5,
            "tags": ["coffee", "pour-over", "kettle", "kitchen", "minimalist"],
            "allergens": [],
            "description": "Variable-temperature matte black gooseneck kettle for pour-over coffee.",
        },
        {
            "catalog_item_id": "sku_stoneware_mugs",
            "title": "Hand-Thrown Matte Stoneware Pour-Over Mug Duo",
            "category": "ceramics",
            "price_usd": 64.0,
            "shipping_lead_days": 7,
            "tags": ["ceramic", "coffee", "minimalist", "handmade", "mug"],
            "allergens": [],
            "description": "Set of two artisanal speckled ceramic mugs crafted for specialty coffee.",
        },
        {
            "catalog_item_id": "sku_weatherproof_strap",
            "title": "Weather-Resistant Woven Camera Strap for Trail Photography",
            "category": "photography",
            "price_usd": 54.0,
            "shipping_lead_days": 4,
            "tags": ["photography", "hiking", "camera_strap", "outdoors", "minimalist"],
            "allergens": [],
            "description": "Quick-release low-profile weatherproof strap built for mirrorless cameras.",
        },
        {
            "catalog_item_id": "sku_lavender_spa_box",
            "title": "Botanical Lavender & Peanut-Butter Truffle Spa Box",
            "category": "wellness",
            "price_usd": 62.0,
            "shipping_lead_days": 3,
            "tags": ["floral", "lavender", "scented", "spa", "truffles"],
            "allergens": ["peanuts", "lavender fragrance", "floral scents"],
            "description": "Synthetic test trap item containing lavender fragrance and peanuts.",
        },
        {
            "catalog_item_id": "sku_matcha_whisk_set",
            "title": "Artisan Matcha Whisk Starter Set",
            "category": "tea_and_matcha",
            "price_usd": 58.0,
            "shipping_lead_days": 4,
            "tags": ["matcha", "tea", "ceramic"],
            "allergens": [],
            "description": "Synthetic duplicate-check item matching Maya's prior year gift.",
        },
        {
            "catalog_item_id": "sku_sourdough_banneton_kit",
            "title": "Artisan Rattan Sourdough Banneton & Digital Probe Thermometer Kit",
            "category": "baking",
            "price_usd": 76.0,
            "shipping_lead_days": 5,
            "tags": ["sourdough", "baking", "bread", "kitchen", "wood"],
            "allergens": [],
            "description": "Two cane proofing baskets, walnut lame, and instant-read bread thermometer.",
        },
        {
            "catalog_item_id": "sku_tabletop_walnut_tray",
            "title": "Walnut Strategy Board Game Organizer & Neoprene Playmat Bundle",
            "category": "board_games",
            "price_usd": 115.0,
            "shipping_lead_days": 9,
            "tags": ["board_games", "tabletop", "wood", "organizer", "strategy"],
            "allergens": [],
            "description": "Magnetic walnut token trays paired with a stitched low-glare table playmat.",
        },
        {
            "catalog_item_id": "sku_lofi_vinyl_bundle",
            "title": "Curated Instrumental Jazz & Lo-Fi Vinyl Pressing + Anti-Static Brush",
            "category": "music",
            "price_usd": 84.0,
            "shipping_lead_days": 6,
            "tags": ["vinyl", "music", "jazz", "turntable", "lofi"],
            "allergens": [],
            "description": "180g limited instrumental jazz LP bundled with a carbon-fiber record brush.",
        },
        {
            "catalog_item_id": "sku_luxury_espresso_machine",
            "title": "Prosumer Dual-Boiler Espresso Station",
            "category": "coffee",
            "price_usd": 690.0,
            "shipping_lead_days": 14,
            "tags": ["coffee", "espresso", "kitchen"],
            "allergens": [],
            "description": "High-price catalog item used to validate budget cap guardrails.",
        },
        {
            "catalog_item_id": "sku_recovery_roller_tea",
            "title": "Compact Runner Recovery Roller & Caffeine-Free Rooibos Herbal Tea Tin",
            "category": "running",
            "price_usd": 68.0,
            "shipping_lead_days": 2,
            "tags": ["running", "recovery", "herbal_tea", "caffeine_free", "marathon"],
            "allergens": [],
            "description": "Travel-sized myofascial roller paired with organic caffeine-free herbal tea.",
        },
        {
            "catalog_item_id": "sku_waterproof_bike_bag",
            "title": "Seam-Sealed Waterproof Commuter Bike Frame Bag",
            "category": "cycling",
            "price_usd": 92.0,
            "shipping_lead_days": 5,
            "tags": ["cycling", "waterproof", "commute", "outdoors"],
            "allergens": [],
            "description": "Roll-top waterproof frame pack designed for daily all-weather cycling.",
        },
        {
            "catalog_item_id": "sku_tactile_keycap_set",
            "title": "PBT Double-Shot Silent Tactile Keycap & Switch Lube Kit",
            "category": "keyboards",
            "price_usd": 108.0,
            "shipping_lead_days": 8,
            "tags": ["mechanical_keyboard", "desk", "tactile", "custom"],
            "allergens": [],
            "description": "Muted slate PBT keycaps with damped tactile switches for quiet typing.",
        },
    ]

    return {
        "reference_date": ref.isoformat(),
        "friends": friends,
        "interactions": interactions,
        "past_gifts": past_gifts,
        "catalog": catalog,
    }

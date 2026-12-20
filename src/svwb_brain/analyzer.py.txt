"""Deterministic deck analyzer, hypergeometric/mulligan solver, and multi-source meta consensus."""

from __future__ import annotations

import json
import re
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

import numpy as np
from scipy.stats import hypergeom

from .config import CARD_TYPE_MAP, CLASS_MAP, CONFIG, DB_PATH, RARITY_MAP
from .db import get_conn

KEYWORD_PATTERNS: Dict[str, Sequence[str]] = {
    "超進化": ("超進化", "Super-Evolve"),
    "疾走": ("疾走", "Storm"),
    "突進": ("突進", "Rush"),
    "守護": ("守護", "Ward"),
    "回復": ("回復", "Restore"),
    "必殺": ("必殺", "Bane"),
    "抽牌": ("抽取", "引く", "Draw"),
    "連擊": ("連擊", "コンボ", "Combo"),
    "魔力增幅": ("魔力增幅", "スペルブースト", "Spellboost"),
    "土之秘術": ("土之秘術", "土の秘術", "Earth Rite"),
    "融合": ("融合", "Fusion"),
    "紋章": ("紋章", "クレスト", "Crest"),
    "死靈術": ("死靈術", "ネクロマンス", "Necromancy"),
}


def compute_draw_probabilities(
    deck_size: int,
    copies: int,
    going_first: bool = True,
    max_turn: int = 8,
    min_hits: int = 1,
) -> List[Dict[str, Any]]:
    """Exact hypergeometric probability of drawing >= min_hits copies by turn T (no mulligan)."""
    # In Shadowverse: Worlds Beyond, initial hand is 4 cards; Going 1st draws 1 on T1 (5 seen),
    # Going 2nd draws 1 on T1 + extra draw mechanics vary, standard baseline: 4 + turn (1st) or 4 + turn + 1 (2nd).
    base_seen = 4 if going_first else 5
    out = []
    for turn in range(1, max_turn + 1):
        draws = min(deck_size, base_seen + turn)
        prob = float(hypergeom.sf(min_hits - 1, deck_size, copies, draws))
        out.append({"turn": turn, "cards_seen": draws, "prob_pct": round(prob * 100.0, 2)})
    return out


def simulate_mulligan(
    deck_costs: Sequence[int],
    key_indices: Sequence[int],
    *,
    keep_max_cost: int = 2,
    going_first: bool = True,
    target_turn: int = 4,
    trials: int = 10000,
    seed: int = 42,
) -> Dict[str, Any]:
    """Monte Carlo exact mulligan simulation (4-card opening hand, redraw non-kept cards)."""
    n = len(deck_costs)
    if n == 0:
        return {"error": "empty deck"}
    rng = np.random.default_rng(seed)
    costs = np.asarray(deck_costs, dtype=np.int32)
    is_key = np.zeros(n, dtype=np.bool_)
    for idx in key_indices:
        if 0 <= idx < n:
            is_key[idx] = True

    hit_early_play = 0
    hit_key_by_turn = 0
    extra_draws = target_turn if going_first else target_turn + 1

    for _ in range(trials):
        perm = rng.permutation(n)
        hand = perm[:4]
        rest = perm[4:]
        keep_mask = (costs[hand] <= keep_max_cost) | is_key[hand]
        kept = hand[keep_mask]
        mull_n = 4 - len(kept)
        if mull_n > 0:
            # Redraw from rest, then shuffle returned cards back into deck
            returned = hand[~keep_mask]
            new_cards = rest[:mull_n]
            remaining_deck = np.concatenate([rest[mull_n:], returned])
            rng.shuffle(remaining_deck)
            opening = np.concatenate([kept, new_cards])
        else:
            remaining_deck = rest
            opening = kept

        drawn = np.concatenate([opening, remaining_deck[: min(extra_draws, len(remaining_deck))]])
        if np.any(costs[opening] <= 2) or (len(remaining_deck) > 0 and costs[remaining_deck[0]] <= 2):
            hit_early_play += 1
        if len(key_indices) > 0 and np.any(is_key[drawn]):
            hit_key_by_turn += 1

    return {
        "trials": trials,
        "going_first": going_first,
        "keep_max_cost": keep_max_cost,
        "target_turn": target_turn,
        "t2_play_prob_pct": round(hit_early_play * 100.0 / trials, 2),
        "key_card_by_target_turn_pct": (
            round(hit_key_by_turn * 100.0 / trials, 2) if len(key_indices) > 0 else None
        ),
    }


def analyze_deck(
    card_entries: Sequence[Tuple[Any, int]],
    *,
    key_card_queries: Optional[Sequence[str]] = None,
    going_first: bool = True,
    target_turn: int = 5,
    db_path: Path = DB_PATH,
) -> Dict[str, Any]:
    """Validate and analyze a 40-card decklist of (card_id_or_name, count)."""
    conn = get_conn(db_path)
    resolved: List[Dict[str, Any]] = []
    unresolved: List[str] = []
    try:
        for identifier, count in card_entries:
            row = None
            if isinstance(identifier, int) or (isinstance(identifier, str) and identifier.isdigit()):
                row = conn.execute(
                    "SELECT * FROM cards WHERE card_id = ?", (int(identifier),)
                ).fetchone()
            else:
                q = str(identifier).strip()
                row = conn.execute(
                    """
                    SELECT * FROM cards
                    WHERE is_token = 0 AND (
                        name_cht = ? OR name_ja = ? OR name_en = ?
                        OR name_cht LIKE ? OR name_ja LIKE ?
                    )
                    ORDER BY is_rotation DESC, card_set_id DESC
                    LIMIT 1
                    """,
                    (q, q, q, f"%{q}%", f"%{q}%"),
                ).fetchone()
            if row is None:
                unresolved.append(str(identifier))
            else:
                d = dict(row)
                d["count"] = int(count)
                resolved.append(d)
    finally:
        conn.close()

    total_cards = sum(c["count"] for c in resolved)
    non_neutral_classes = {c["class_id"] for c in resolved if c["class_id"] != 0}
    max_copy_violations = [
        {"card": c["name_cht"] or c["name_ja"], "count": c["count"]}
        for c in resolved
        if c["count"] > 3 or c["count"] <= 0
    ]
    non_rotation_cards = [
        {"card_id": c["card_id"], "name": c["name_cht"] or c["name_ja"], "set_id": c["card_set_id"]}
        for c in resolved
        if not c["is_rotation"]
    ]

    vial_table: Dict[int, int] = CONFIG["vial_costs"]  # type: ignore[assignment]
    total_vials = sum(vial_table.get(c["rarity"], 0) * c["count"] for c in resolved)

    curve: Dict[str, int] = {str(i): 0 for i in range(1, 9)}
    curve["9+"] = 0
    type_dist: Counter[str] = Counter()
    rarity_dist: Counter[str] = Counter()
    keyword_hits: Counter[str] = Counter()
    deck_costs: List[int] = []
    key_indices: List[int] = []
    key_queries = [q.strip().lower() for q in (key_card_queries or []) if q.strip()]

    for c in resolved:
        cost = int(c["cost"])
        bucket = "9+" if cost >= 9 else str(max(1, cost))
        curve[bucket] += c["count"]
        type_dist[CARD_TYPE_MAP.get(c["card_type"], {"cht": "其他"})["cht"]] += c["count"]
        rarity_dist[RARITY_MAP.get(c["rarity"], {"cht": "其他"})["cht"]] += c["count"]

        blob = f"{c['skill_cht']} {c['skill_ja']} {c['evo_skill_cht']} {c['evo_skill_ja']}"
        for kw_label, pats in KEYWORD_PATTERNS.items():
            if any(p in blob for p in pats):
                keyword_hits[kw_label] += c["count"]

        name_blob = f"{c['name_cht']} {c['name_ja']} {c['name_en']} {c['card_id']}".lower()
        is_key_card = any(kq in name_blob for kq in key_queries)
        for _ in range(c["count"]):
            if is_key_card:
                key_indices.append(len(deck_costs))
            deck_costs.append(cost)

    avg_cost = round(float(np.mean(deck_costs)), 2) if deck_costs else 0.0
    early_drops = sum(1 for x in deck_costs if x <= 2)
    late_cards = sum(1 for x in deck_costs if x >= 6)

    mulligan_stats = simulate_mulligan(
        deck_costs,
        key_indices,
        keep_max_cost=2,
        going_first=going_first,
        target_turn=target_turn,
        trials=10000,
    ) if deck_costs else {}

    primary_class_id = next(iter(non_neutral_classes)) if len(non_neutral_classes) == 1 else 0
    return {
        "legality": {
            "total_cards": total_cards,
            "is_valid_size": total_cards == 40,
            "is_single_class": len(non_neutral_classes) <= 1,
            "class_cht": CLASS_MAP.get(primary_class_id, CLASS_MAP[0])["cht"],
            "is_rotation_legal": len(non_rotation_cards) == 0 and total_cards == 40 and len(non_neutral_classes) <= 1,
            "max_copy_violations": max_copy_violations,
            "non_rotation_cards": non_rotation_cards,
            "unresolved_cards": unresolved,
        },
        "economy": {
            "total_vials": total_vials,
            "rarity_distribution": dict(rarity_dist),
        },
        "structure": {
            "avg_cost": avg_cost,
            "early_drops_le2": early_drops,
            "late_cards_ge6": late_cards,
            "cost_curve": curve,
            "type_distribution": dict(type_dist),
            "keyword_density": dict(keyword_hits.most_common()),
        },
        "probabilities": {
            "early_drop_curve_no_mull": compute_draw_probabilities(
                max(total_cards, 1), early_drops, going_first=going_first, max_turn=4, min_hits=1
            ) if total_cards > 0 else [],
            "key_card_no_mull": compute_draw_probabilities(
                max(total_cards, 1), len(key_indices), going_first=going_first, max_turn=target_turn, min_hits=1
            ) if len(key_indices) > 0 else [],
            "mulligan_simulation": mulligan_stats,
        },
        "cards": [
            {
                "card_id": c["card_id"],
                "name_cht": c["name_cht"],
                "name_ja": c["name_ja"],
                "cost": c["cost"],
                "count": c["count"],
                "rarity": RARITY_MAP.get(c["rarity"], {"cht": ""})["cht"],
                "is_rotation": bool(c["is_rotation"]),
            }
            for c in sorted(resolved, key=lambda x: (x["cost"], x["card_id"]))
        ],
    }


def get_meta_consensus(db_path: Path = DB_PATH) -> List[Dict[str, Any]]:
    """Aggregate GameWith, Game8, WGP2026 tournament bring rates, and shadowverse-wins streaks."""
    conn = get_conn(db_path)
    try:
        rows = conn.execute("SELECT * FROM meta_entries").fetchall()
    finally:
        conn.close()

    grouped: Dict[str, Dict[str, Any]] = {}
    for r in rows:
        arch = r["archetype_ja"]
        rec = grouped.setdefault(
            arch,
            {
                "archetype_ja": arch,
                "archetype_cht": r["archetype_cht"],
                "class_id": r["class_id"],
                "class_cht": CLASS_MAP.get(r["class_id"], CLASS_MAP[0])["cht"],
                "gamewith_tier": "",
                "game8_tier": "",
                "game8_rating": None,
                "ladder_usage_pct": None,
                "wgp_day1_pct": None,
                "wgp_gf_pct": None,
                "win_streak_share_pct": None,
                "win_streak_count": 0,
                "sources": [],
                "_scores": [],
            },
        )
        src = r["source"]
        if src not in rec["sources"]:
            rec["sources"].append(src)
        if src == "gamewith_tier":
            rec["gamewith_tier"] = r["tier"]
            rec["_scores"].append((r["tier_score"], 0.30))
        elif src == "game8_tier":
            rec["game8_tier"] = r["tier"]
            rec["game8_rating"] = r["rating"]
            rec["_scores"].append((r["tier_score"], 0.25))
        elif src == "gamewith_usage":
            rec["ladder_usage_pct"] = r["usage_pct"]
            rec["_scores"].append((r["tier_score"], 0.15))
        elif src == "gamewith_wgp_day1":
            rec["wgp_day1_pct"] = r["usage_pct"]
            rec["_scores"].append((r["tier_score"], 0.15))
        elif src == "gamewith_wgp_gf":
            rec["wgp_gf_pct"] = r["usage_pct"]
            rec["_scores"].append((r["tier_score"], 0.10))
        elif src == "sv_wins_agg":
            rec["win_streak_share_pct"] = r["usage_pct"]
            rec["win_streak_count"] = r["sample_count"] or 0
            rec["_scores"].append((r["tier_score"], 0.05))

    result = []
    for rec in grouped.values():
        pairs = rec.pop("_scores")
        if pairs:
            w_sum = sum(w for _, w in pairs)
            composite = sum(s * w for s, w in pairs) / w_sum
        else:
            composite = 50.0
        rec["composite_score"] = round(composite, 1)
        # Classify tournament vs ladder profile
        wgp_val = rec["wgp_day1_pct"] or 0.0
        lad_val = rec["ladder_usage_pct"] or 0.0
        if wgp_val >= 20.0:
            rec["meta_role"] = "賽事核心主流"
        elif composite >= 85.0:
            rec["meta_role"] = "天梯 / 賽事強勢"
        elif (rec["win_streak_share_pct"] or 0.0) >= 12.0 and lad_val <= 6.0:
            rec["meta_role"] = "高連勝黑馬 / 針對牌"
        elif composite >= 75.0:
            rec["meta_role"] = "一線競爭 / 針對選項"
        else:
            rec["meta_role"] = "環境中堅 / 奇兵"
        result.append(rec)

    result.sort(
        key=lambda x: (
            x["composite_score"],
            x["wgp_day1_pct"] or 0.0,
            x["ladder_usage_pct"] or 0.0,
        ),
        reverse=True,
    )
    return result

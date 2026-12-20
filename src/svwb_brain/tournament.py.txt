"""Tournament lineup & game-theory optimizer for Shadowverse: Worlds Beyond.

Supports:
- 2-Deck BO1 (2副BO1)
- 2-Deck BO3 Conquest (2副BO3，先贏兩副者勝)
- 3-Deck BO3 Conquest with 1 Ban (3副Ban 1 BO3)
- Field-targeted Expected Value (EV) optimization
- Anti-meta / Target-deck counter optimization
- Zero-sum Nash Equilibrium solver via scipy.optimize.linprog
"""

from __future__ import annotations

import itertools
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

import numpy as np
from scipy.optimize import linprog

from .analyzer import get_meta_consensus
from .config import CLASS_MAP, DB_PATH, normalize_archetype
from .db import get_conn, init_db, now_iso

# Baseline Set-10 (ニーゲルヘリア神殺事件) matchup priors for seeding editable matrix.
# Users/teams can overwrite any entry via CLI (`svwb tournament set-matchup`) or REST API.
DEFAULT_MATCHUP_PRIORS: List[Tuple[str, str, float, int]] = [
    ("コンボエルフ", "セフィーウィッチ", 0.56, 40),
    ("コンボエルフ", "兎ビショップ", 0.54, 40),
    ("コンボエルフ", "ランプドラゴン", 0.58, 40),
    ("コンボエルフ", "秘術ウィッチ", 0.52, 40),
    ("コンボエルフ", "融合ネメシス", 0.55, 40),
    ("コンボエルフ", "ミッドレンジナイトメア", 0.51, 40),
    ("コンボエルフ", "テンポエルフ", 0.48, 35),
    ("コンボエルフ", "海賊ロイヤル", 0.53, 30),
    ("コンボエルフ", "アミュレットビショップ", 0.46, 30),
    ("テンポエルフ", "セフィーウィッチ", 0.57, 35),
    ("テンポエルフ", "ランプドラゴン", 0.59, 35),
    ("テンポエルフ", "兎ビショップ", 0.47, 35),
    ("テンポエルフ", "秘術ウィッチ", 0.46, 35),
    ("テンポエルフ", "融合ネメシス", 0.52, 35),
    ("テンポエルフ", "ミッドレンジナイトメア", 0.49, 35),
    ("テンポエルフ", "アミュレットビショップ", 0.44, 30),
    ("秘術ウィッチ", "セフィーウィッチ", 0.54, 40),
    ("秘術ウィッチ", "兎ビショップ", 0.55, 40),
    ("秘術ウィッチ", "ランプドラゴン", 0.48, 35),
    ("秘術ウィッチ", "融合ネメシス", 0.53, 35),
    ("秘術ウィッチ", "ミッドレンジナイトメア", 0.52, 35),
    ("秘術ウィッチ", "海賊ロイヤル", 0.56, 30),
    ("秘術ウィッチ", "アミュレットビショップ", 0.51, 30),
    ("セフィーウィッチ", "兎ビショップ", 0.52, 40),
    ("セフィーウィッチ", "ランプドラゴン", 0.54, 40),
    ("セフィーウィッチ", "融合ネメシス", 0.47, 35),
    ("セフィーウィッチ", "ミッドレンジナイトメア", 0.53, 35),
    ("セフィーウィッチ", "海賊ロイヤル", 0.55, 30),
    ("セフィーウィッチ", "アミュレットビショップ", 0.48, 30),
    ("兎ビショップ", "ランプドラゴン", 0.56, 40),
    ("兎ビショップ", "融合ネメシス", 0.45, 35),
    ("兎ビショップ", "ミッドレンジナイトメア", 0.52, 35),
    ("兎ビショップ", "海賊ロイヤル", 0.57, 30),
    ("兎ビショップ", "アミュレットビショップ", 0.49, 30),
    ("融合ネメシス", "ランプドラゴン", 0.47, 35),
    ("融合ネメシス", "ミッドレンジナイトメア", 0.56, 35),
    ("融合ネメシス", "海賊ロイヤル", 0.58, 30),
    ("融合ネメシス", "アミュレットビショップ", 0.54, 30),
    ("ランプドラゴン", "ミッドレンジナイトメア", 0.53, 35),
    ("ランプドラゴン", "海賊ロイヤル", 0.52, 30),
    ("ランプドラゴン", "アミュレットビショップ", 0.57, 30),
    ("ミッドレンジナイトメア", "海賊ロイヤル", 0.54, 30),
    ("ミッドレンジナイトメア", "アミュレットビショップ", 0.48, 30),
    ("海賊ロイヤル", "アミュレットビショップ", 0.52, 30),
]


def seed_default_matchups(db_path: Path = DB_PATH, force: bool = False) -> int:
    """Seed editable matchup matrix if empty (or force reset)."""
    init_db(db_path)
    conn = get_conn(db_path)
    ts = now_iso()
    try:
        existing = conn.execute("SELECT COUNT(*) FROM matchup_matrix").fetchone()[0]
        if existing > 0 and not force:
            return existing
        if force:
            conn.execute("DELETE FROM matchup_matrix")
        rows = []
        for a, b, wr, n in DEFAULT_MATCHUP_PRIORS:
            rows.append((a, b, wr, n, "set10_prior", ts))
            rows.append((b, a, round(1.0 - wr, 4), n, "set10_prior", ts))
        conn.executemany(
            """
            INSERT INTO matchup_matrix (archetype_a, archetype_b, win_rate, sample_size, source, updated_at)
            VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(archetype_a, archetype_b) DO UPDATE SET
                win_rate=excluded.win_rate,
                sample_size=excluded.sample_size,
                source=excluded.source,
                updated_at=excluded.updated_at
            """,
            rows,
        )
        conn.commit()
        return len(rows)
    finally:
        conn.close()


def set_matchup(
    archetype_a: str,
    archetype_b: str,
    win_rate: float,
    sample_size: int = 50,
    source: str = "user_scrim",
    db_path: Path = DB_PATH,
) -> Dict[str, Any]:
    """Update matchup win rate A vs B (and symmetric B vs A)."""
    init_db(db_path)
    a_ja, a_cht, _ = normalize_archetype(archetype_a)
    b_ja, b_cht, _ = normalize_archetype(archetype_b)
    wr = max(0.01, min(0.99, float(win_rate)))
    ts = now_iso()
    conn = get_conn(db_path)
    try:
        conn.execute(
            """
            INSERT INTO matchup_matrix (archetype_a, archetype_b, win_rate, sample_size, source, updated_at)
            VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(archetype_a, archetype_b) DO UPDATE SET
                win_rate=excluded.win_rate,
                sample_size=excluded.sample_size,
                source=excluded.source,
                updated_at=excluded.updated_at
            """,
            (a_ja, b_ja, wr, sample_size, source, ts),
        )
        conn.execute(
            """
            INSERT INTO matchup_matrix (archetype_a, archetype_b, win_rate, sample_size, source, updated_at)
            VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(archetype_a, archetype_b) DO UPDATE SET
                win_rate=excluded.win_rate,
                sample_size=excluded.sample_size,
                source=excluded.source,
                updated_at=excluded.updated_at
            """,
            (b_ja, a_ja, round(1.0 - wr, 4), sample_size, source, ts),
        )
        conn.commit()
    finally:
        conn.close()
    return {
        "archetype_a": a_ja,
        "archetype_a_cht": a_cht,
        "archetype_b": b_ja,
        "archetype_b_cht": b_cht,
        "win_rate": wr,
        "sample_size": sample_size,
        "source": source,
    }


def _load_matchup_lookup(db_path: Path = DB_PATH, prior_strength: float = 10.0) -> Dict[Tuple[str, str], float]:
    """Load matchup matrix with Bayesian smoothing toward 0.50 for small sample sizes."""
    seed_default_matchups(db_path)
    conn = get_conn(db_path)
    try:
        rows = conn.execute("SELECT archetype_a, archetype_b, win_rate, sample_size FROM matchup_matrix").fetchall()
    finally:
        conn.close()
    lookup: Dict[Tuple[str, str], float] = {}
    for r in rows:
        n = max(1, int(r["sample_size"]))
        raw_wr = float(r["win_rate"])
        smoothed = (raw_wr * n + 0.5 * prior_strength) / (n + prior_strength)
        lookup[(r["archetype_a"], r["archetype_b"])] = smoothed
    return lookup


def _wr(lookup: Dict[Tuple[str, str], float], a: str, b: str) -> float:
    if a == b:
        return 0.5
    return lookup.get((a, b), 0.5)


def _conquest_2v2_win_prob(
    my_decks: Tuple[str, str],
    opp_decks: Tuple[str, str],
    lookup: Dict[Tuple[str, str], float],
) -> float:
    """Exact 2-Deck Conquest BO3 win probability under blind random pairing (symmetric baseline)."""
    a1, a2 = my_decks
    b1, b2 = opp_decks
    # Exact DP over remaining decks (my_rem, opp_rem) assuming uniform pairing of available decks
    memo: Dict[Tuple[Tuple[str, ...], Tuple[str, ...]], float] = {}

    def dp(my_rem: Tuple[str, ...], opp_rem: Tuple[str, ...]) -> float:
        if not my_rem:
            return 1.0
        if not opp_rem:
            return 0.0
        key = (my_rem, opp_rem)
        if key in memo:
            return memo[key]
        total = 0.0
        pairs = len(my_rem) * len(opp_rem)
        for i, md in enumerate(my_rem):
            for j, od in enumerate(opp_rem):
                p = _wr(lookup, md, od)
                next_my = my_rem[:i] + my_rem[i + 1 :]
                next_opp = opp_rem[:j] + opp_rem[j + 1 :]
                total += p * dp(next_my, opp_rem) + (1.0 - p) * dp(my_rem, next_opp)
        ans = total / pairs
        memo[key] = ans
        return ans

    return dp((a1, a2), (b1, b2))


def _lineup_match_ev(
    my_lineup: Tuple[str, ...],
    opp_lineup: Tuple[str, ...],
    fmt: str,
    lookup: Dict[Tuple[str, str], float],
) -> Tuple[float, Optional[str]]:
    """Compute expected match win rate between two lineups for the chosen format."""
    if fmt == "2deck_bo1":
        # Average pairwise matchup (each player selects 1 of 2 decks)
        probs = [_wr(lookup, m, o) for m in my_lineup for o in opp_lineup]
        return float(np.mean(probs)), None

    if fmt == "2deck_bo3":
        return _conquest_2v2_win_prob((my_lineup[0], my_lineup[1]), (opp_lineup[0], opp_lineup[1]), lookup), None

    if fmt == "3deck_ban1":
        # Minimax simultaneous ban: we pick which opp deck to ban to maximize worst-case over opp's ban of our deck
        best_val = -1.0
        best_ban: Optional[str] = None
        for opp_ban_idx in range(3):
            opp_active = tuple(opp_lineup[k] for k in range(3) if k != opp_ban_idx)
            worst_for_us = 2.0
            for my_ban_idx in range(3):
                my_active = tuple(my_lineup[k] for k in range(3) if k != my_ban_idx)
                val = _conquest_2v2_win_prob(
                    (my_active[0], my_active[1]), (opp_active[0], opp_active[1]), lookup
                )
                if val < worst_for_us:
                    worst_for_us = val
            if worst_for_us > best_val:
                best_val = worst_for_us
                best_ban = opp_lineup[opp_ban_idx]
        return best_val, best_ban

    raise ValueError(f"Unsupported tournament format: {fmt}")


def build_default_field_weights(db_path: Path = DB_PATH, top_n: int = 8) -> Dict[str, float]:
    """Derive expected tournament field share from live synced WGP2026 + GameWith usage data."""
    consensus = get_meta_consensus(db_path)
    raw_weights: Dict[str, float] = {}
    for item in consensus[:top_n]:
        w = (item["wgp_day1_pct"] or 0.0) * 0.65 + (item["ladder_usage_pct"] or 0.0) * 0.35
        if w <= 0:
            w = max(2.0, (item["composite_score"] - 50.0) * 0.2)
        raw_weights[item["archetype_ja"]] = w
    if not raw_weights:
        raw_weights = {
            "コンボエルフ": 25.0,
            "セフィーウィッチ": 18.0,
            "兎ビショップ": 14.0,
            "秘術ウィッチ": 12.0,
            "ランプドラゴン": 11.0,
            "融合ネメシス": 10.0,
            "ミッドレンジナイトメア": 10.0,
        }
    total = sum(raw_weights.values())
    return {k: round(v / total, 4) for k, v in raw_weights.items()}


def optimize_lineup(
    *,
    fmt: str = "2deck_bo3",
    field_weights: Optional[Dict[str, float]] = None,
    target_deck: Optional[str] = None,
    top_k: int = 5,
    db_path: Path = DB_PATH,
) -> Dict[str, Any]:
    """Recommend optimal distinct-class tournament lineups for the specified format."""
    lookup = _load_matchup_lookup(db_path)
    weights = field_weights or build_default_field_weights(db_path, top_n=8)
    deck_pool = list(weights.keys())

    # Map archetype -> (cht, class_id)
    meta_info: Dict[str, Tuple[str, int]] = {}
    for arch in deck_pool:
        _, cht, cls_id = normalize_archetype(arch)
        meta_info[arch] = (cht, cls_id)

    deck_count = 3 if fmt == "3deck_ban1" else 2
    valid_lineups: List[Tuple[str, ...]] = []
    for combo in itertools.combinations(deck_pool, deck_count):
        classes = [meta_info[d][1] for d in combo]
        if len(set(classes)) == deck_count and 0 not in classes:
            valid_lineups.append(combo)

    # Build opponent lineup distribution proportional to product of field deck weights
    opp_lineups: List[Tuple[Tuple[str, ...], float]] = []
    for combo in valid_lineups:
        w = 1.0
        for d in combo:
            w *= weights[d]
        opp_lineups.append((combo, w))
    total_opp_w = sum(w for _, w in opp_lineups) or 1.0
    opp_lineups = [(c, w / total_opp_w) for c, w in opp_lineups]

    target_ja: Optional[str] = None
    if target_deck:
        target_ja, _, _ = normalize_archetype(target_deck)

    scored: List[Dict[str, Any]] = []
    for my_lu in valid_lineups:
        ev = 0.0
        worst_ev = 1.0
        worst_opp: Tuple[str, ...] = ()
        ban_votes: Dict[str, float] = {}
        target_ev_num = 0.0
        target_ev_den = 0.0

        for opp_lu, opp_w in opp_lineups:
            p, ban_pick = _lineup_match_ev(my_lu, opp_lu, fmt, lookup)
            ev += p * opp_w
            if p < worst_ev:
                worst_ev = p
                worst_opp = opp_lu
            if ban_pick:
                ban_votes[ban_pick] = ban_votes.get(ban_pick, 0.0) + opp_w
            if target_ja and target_ja in opp_lu:
                target_ev_num += p * opp_w
                target_ev_den += opp_w

        # Class ambiguity bonus: classes with >=2 strong archetypes in field
        cls_counts = {}
        for d in deck_pool:
            c = meta_info[d][1]
            cls_counts[c] = cls_counts.get(c, 0) + 1
        ambiguous_classes = [
            CLASS_MAP[meta_info[d][1]]["cht"]
            for d in my_lu
            if cls_counts.get(meta_info[d][1], 0) >= 2
        ]

        entry = {
            "lineup_ja": list(my_lu),
            "lineup_cht": [meta_info[d][0] for d in my_lu],
            "classes_cht": [CLASS_MAP[meta_info[d][1]]["cht"] for d in my_lu],
            "expected_win_rate_pct": round(ev * 100.0, 2),
            "worst_matchup_pct": round(worst_ev * 100.0, 2),
            "worst_opponent_cht": [meta_info[d][0] for d in worst_opp],
            "ambiguity_classes": ambiguous_classes,
        }
        if target_ja and target_ev_den > 0:
            entry["vs_target_win_rate_pct"] = round((target_ev_num / target_ev_den) * 100.0, 2)
        if ban_votes:
            top_ban = max(ban_votes.items(), key=lambda x: x[1])[0]
            entry["priority_ban_ja"] = top_ban
            entry["priority_ban_cht"] = meta_info.get(top_ban, (top_ban, 0))[0]
        scored.append(entry)

    if target_ja:
        scored.sort(
            key=lambda x: (x.get("vs_target_win_rate_pct", 0.0), x["expected_win_rate_pct"]),
            reverse=True,
        )
    else:
        scored.sort(key=lambda x: (x["expected_win_rate_pct"], x["worst_matchup_pct"]), reverse=True)

    return {
        "format": fmt,
        "target_deck": target_ja,
        "field_distribution_pct": {
            meta_info[k][0]: round(v * 100.0, 1) for k, v in weights.items()
        },
        "total_valid_lineups_evaluated": len(valid_lineups),
        "recommendations": scored[:top_k],
    }


def solve_nash_equilibrium(db_path: Path = DB_PATH, top_n: int = 8) -> Dict[str, Any]:
    """Solve single-deck zero-sum Nash Equilibrium over the top meta archetypes via linear programming."""
    lookup = _load_matchup_lookup(db_path)
    weights = build_default_field_weights(db_path, top_n=top_n)
    decks = list(weights.keys())
    n = len(decks)
    if n == 0:
        return {"error": "no decks in pool"}

    # Payoff matrix M[i, j] = P(deck i beats deck j) in (0, 1)
    M = np.zeros((n, n), dtype=np.float64)
    for i in range(n):
        for j in range(n):
            M[i, j] = _wr(lookup, decks[i], decks[j])

    # Maximize v s.t. M^T p >= v, sum(p) = 1, p >= 0
    # LP variables x = [p_0, ..., p_{n-1}, v]; minimize -v
    c = np.zeros(n + 1)
    c[-1] = -1.0
    A_ub = np.hstack([-M.T, np.ones((n, 1))])
    b_ub = np.zeros(n)
    A_eq = np.ones((1, n + 1))
    A_eq[0, -1] = 0.0
    b_eq = np.array([1.0])
    bounds = [(0.0, 1.0)] * n + [(0.0, 1.0)]

    res = linprog(c, A_ub=A_ub, b_ub=b_ub, A_eq=A_eq, b_eq=b_eq, bounds=bounds, method="highs")
    if not res.success:
        return {"error": f"LP solver failed: {res.message}"}

    probs = res.x[:n]
    mix = []
    for idx, p in enumerate(probs):
        if p >= 0.005:
            _, cht, cls_id = normalize_archetype(decks[idx])
            mix.append(
                {
                    "archetype_ja": decks[idx],
                    "archetype_cht": cht,
                    "class_cht": CLASS_MAP.get(cls_id, CLASS_MAP[0])["cht"],
                    "nash_share_pct": round(float(p) * 100.0, 2),
                }
            )
    mix.sort(key=lambda x: x["nash_share_pct"], reverse=True)
    return {
        "game_value_pct": round(float(res.x[-1]) * 100.0, 2),
        "nash_equilibrium_mix": mix,
    }

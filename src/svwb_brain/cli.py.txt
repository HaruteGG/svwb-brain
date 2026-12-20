"""Command-line interface (`svwb`) for svwb-brain."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, List, Tuple

from .analyzer import analyze_deck, get_meta_consensus
from .config import CONFIG, DB_PATH
from .connectors import (
    sync_all,
    sync_game8,
    sync_gamewith,
    sync_note,
    sync_official_cards,
    sync_shadowverse_wins,
    sync_svlabo,
)
from .db import get_conn, get_db_stats, init_db, search_cards
from .tournament import optimize_lineup, seed_default_matchups, set_matchup, solve_nash_equilibrium


def _emit(data: Any) -> None:
    print(json.dumps(data, ensure_ascii=False, indent=2))


def _parse_deck_file(path_str: str) -> List[Tuple[Any, int]]:
    p = Path(path_str)
    text = p.read_text(encoding="utf-8").strip()
    if text.startswith("[") or text.startswith("{"):
        obj = json.loads(text)
        if isinstance(obj, dict):
            return [(k, int(v)) for k, v in obj.items()]
        return [(item["card"], int(item["count"])) for item in obj]
    entries: List[Tuple[Any, int]] = []
    for line in text.splitlines():
        ln = line.strip()
        if not ln or ln.startswith("#"):
            continue
        if "x" in ln[:4].lower() and ln[0].isdigit():
            cnt_s, name = ln.split("x", 1) if "x" in ln else ln.split("X", 1)
            entries.append((name.strip(), int(cnt_s.strip())))
        elif "," in ln:
            a, b = ln.rsplit(",", 1)
            entries.append((a.strip(), int(b.strip())))
        else:
            parts = ln.rsplit(None, 1)
            if len(parts) == 2 and parts[1].isdigit():
                entries.append((parts[0].strip(), int(parts[1])))
            else:
                entries.append((ln, 3))
    return entries


def build_parser() -> argparse.ArgumentParser:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--json", action="store_true", help="Output structured JSON")
    common.add_argument("--db", default=str(DB_PATH), help="Path to SQLite database")

    parser = argparse.ArgumentParser(
        prog="svwb",
        parents=[common],
        description="svwb-brain: Agent-native Shadowverse: Worlds Beyond intelligence engine",
    )

    sub = parser.add_subparsers(dest="cmd", required=True)

    # status
    sub.add_parser("status", parents=[common], help="Show local SQLite database stats and recent sync logs")

    # sync
    p_sync = sub.add_parser("sync", parents=[common], help="Sync public data sources into local SQLite")
    p_sync.add_argument(
        "target",
        choices=["all", "cards", "meta", "gamewith", "game8", "wins", "svlabo", "note"],
        default="all",
        nargs="?",
    )

    # card
    p_card = sub.add_parser("card", parents=[common], help="Search cards or inspect expansion/balance diffs")
    card_sub = p_card.add_subparsers(dest="card_cmd", required=True)
    p_cs = card_sub.add_parser("search", parents=[common], help="Search cards across CHT/JA/EN")
    p_cs.add_argument("query", nargs="?", default="")
    p_cs.add_argument("--class-id", type=int, default=None)
    p_cs.add_argument("--cost", type=int, default=None)
    p_cs.add_argument("--set-id", type=int, default=None)
    p_cs.add_argument("--rotation", action="store_true")
    p_cs.add_argument("--limit", type=int, default=20)
    card_sub.add_parser("sets", parents=[common], help="List all official card sets and Rotation status")
    p_cd = card_sub.add_parser("diff", parents=[common], help="Show newly added or modified cards from syncs")
    p_cd.add_argument("--limit", type=int, default=30)

    # meta
    p_meta = sub.add_parser("meta", parents=[common], help="Query aggregated meta consensus, win streaks, and articles")
    meta_sub = p_meta.add_subparsers(dest="meta_cmd", required=True)
    meta_sub.add_parser("consensus", parents=[common], help="Multi-source Tier + WGP + Ladder + Win-Streak consensus")
    p_ws = meta_sub.add_parser("streaks", parents=[common], help="Recent win-streak reports from shadowverse-wins.com")
    p_ws.add_argument("--limit", type=int, default=20)
    p_art = meta_sub.add_parser("articles", parents=[common], help="Recent strategy articles from svlabo / note")
    p_art.add_argument("--limit", type=int, default=20)

    # deck
    p_deck = sub.add_parser("deck", parents=[common], help="Deterministic deck analysis and mulligan probability")
    deck_sub = p_deck.add_subparsers(dest="deck_cmd", required=True)
    p_da = deck_sub.add_parser("analyze", parents=[common], help="Analyze a decklist file (txt/csv/json)")
    p_da.add_argument("file", help="Path to decklist file")
    p_da.add_argument("--key", action="append", default=[], help="Key card name/ID to track draw odds")
    p_da.add_argument("--second", action="store_true", help="Simulate going second")
    p_da.add_argument("--turn", type=int, default=5, help="Target turn for key card draw odds")

    # tournament
    p_tourn = sub.add_parser("tournament", parents=[common], help="Tournament lineup optimizer & Nash equilibrium solver")
    t_sub = p_tourn.add_subparsers(dest="tourn_cmd", required=True)
    p_to = t_sub.add_parser("optimize", parents=[common], help="Recommend best tournament lineups")
    p_to.add_argument("--format", choices=["2deck_bo1", "2deck_bo3", "3deck_ban1"], default="2deck_bo3")
    p_to.add_argument("--target", default=None, help="Specific meta deck to counter/target")
    p_to.add_argument("--top", type=int, default=5)
    t_sub.add_parser("nash", parents=[common], help="Solve zero-sum Nash Equilibrium mix over top meta decks")
    p_sm = t_sub.add_parser("set-matchup", parents=[common], help="Update matchup win rate A vs B")
    p_sm.add_argument("deck_a")
    p_sm.add_argument("deck_b")
    p_sm.add_argument("win_rate", type=float, help="Win rate in 0..1 (e.g. 0.58)")
    p_sm.add_argument("--samples", type=int, default=50)

    # serve
    p_srv = sub.add_parser("serve", parents=[common], help="Run local FastAPI live workbench")
    p_srv.add_argument("--host", default=str(CONFIG["web_host"]))
    p_srv.add_argument("--port", type=int, default=int(CONFIG["web_port"]))

    # mcp
    sub.add_parser("mcp", parents=[common], help="Run JSON-RPC 2.0 MCP server over stdio")

    return parser


def main(argv: List[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    db_path = Path(args.db)
    init_db(db_path)

    if args.cmd == "status":
        seed_default_matchups(db_path)
        _emit(get_db_stats(db_path))
        return 0

    if args.cmd == "sync":
        t = args.target
        if t == "all":
            res = sync_all(include_cards=True, db_path=db_path)
        elif t == "meta":
            res = sync_all(include_cards=False, db_path=db_path)
        elif t == "cards":
            res = sync_official_cards(db_path=db_path)
        elif t == "gamewith":
            res = sync_gamewith(db_path=db_path)
        elif t == "game8":
            res = sync_game8(db_path=db_path)
        elif t == "wins":
            res = sync_shadowverse_wins(db_path=db_path)
        elif t == "svlabo":
            res = sync_svlabo(db_path=db_path)
        elif t == "note":
            res = sync_note(db_path=db_path)
        else:
            res = {"error": f"unknown target {t}"}
        seed_default_matchups(db_path)
        _emit(res)
        return 0

    if args.cmd == "card":
        if args.card_cmd == "search":
            res = search_cards(
                args.query,
                class_id=args.class_id,
                cost=args.cost,
                set_id=args.set_id,
                rotation_only=args.rotation,
                limit=args.limit,
                db_path=db_path,
            )
            _emit(res)
            return 0
        if args.card_cmd == "sets":
            conn = get_conn(db_path)
            try:
                rows = [dict(r) for r in conn.execute("SELECT * FROM card_sets ORDER BY set_id DESC").fetchall()]
            finally:
                conn.close()
            _emit(rows)
            return 0
        if args.card_cmd == "diff":
            conn = get_conn(db_path)
            try:
                rows = [
                    dict(r)
                    for r in conn.execute(
                        "SELECT * FROM card_diffs ORDER BY id DESC LIMIT ?", (args.limit,)
                    ).fetchall()
                ]
            finally:
                conn.close()
            _emit(rows)
            return 0

    if args.cmd == "meta":
        if args.meta_cmd == "consensus":
            _emit(get_meta_consensus(db_path))
            return 0
        if args.meta_cmd == "streaks":
            conn = get_conn(db_path)
            try:
                rows = [
                    dict(r)
                    for r in conn.execute(
                        "SELECT * FROM win_streaks ORDER BY id ASC LIMIT ?", (args.limit,)
                    ).fetchall()
                ]
            finally:
                conn.close()
            _emit(rows)
            return 0
        if args.meta_cmd == "articles":
            conn = get_conn(db_path)
            try:
                rows = [
                    dict(r)
                    for r in conn.execute(
                        "SELECT * FROM articles ORDER BY id DESC LIMIT ?", (args.limit,)
                    ).fetchall()
                ]
            finally:
                conn.close()
            _emit(rows)
            return 0

    if args.cmd == "deck" and args.deck_cmd == "analyze":
        entries = _parse_deck_file(args.file)
        res = analyze_deck(
            entries,
            key_card_queries=args.key,
            going_first=not args.second,
            target_turn=args.turn,
            db_path=db_path,
        )
        _emit(res)
        return 0

    if args.cmd == "tournament":
        if args.tourn_cmd == "optimize":
            res = optimize_lineup(
                fmt=args.format,
                target_deck=args.target,
                top_k=args.top,
                db_path=db_path,
            )
            _emit(res)
            return 0
        if args.tourn_cmd == "nash":
            _emit(solve_nash_equilibrium(db_path=db_path))
            return 0
        if args.tourn_cmd == "set-matchup":
            res = set_matchup(
                args.deck_a,
                args.deck_b,
                args.win_rate,
                sample_size=args.samples,
                db_path=db_path,
            )
            _emit(res)
            return 0

    if args.cmd == "serve":
        import uvicorn
        from .web import create_app

        app = create_app(db_path=db_path)
        uvicorn.run(app, host=args.host, port=args.port)
        return 0

    if args.cmd == "mcp":
        from .mcp_server import run_stdio_server

        run_stdio_server(db_path=db_path)
        return 0

    return 1


if __name__ == "__main__":
    sys.exit(main())

"""Zero-dependency Model Context Protocol (MCP) JSON-RPC 2.0 server over stdio.

Compatible with Claude Code, Cursor, Antigravity, Codex, and Cherry Studio.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any, Dict, List

from . import __version__
from .analyzer import analyze_deck, get_meta_consensus
from .config import DB_PATH
from .connectors import sync_all, sync_official_cards
from .db import get_conn, get_db_stats, init_db, search_cards
from .tournament import optimize_lineup, set_matchup, solve_nash_equilibrium

TOOLS_SPEC: List[Dict[str, Any]] = [
    {
        "name": "svwb_status",
        "description": "Inspect local SQLite card/meta database counts, latest expansion set, and recent sync status.",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "svwb_search_cards",
        "description": "Search official Shadowverse: Worlds Beyond cards across Traditional Chinese, Japanese, and English.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Card name, skill keyword, tribe, or card_id"},
                "class_id": {"type": "integer", "description": "0=Neutral,1=Forest,2=Sword,3=Rune,4=Dragon,5=Abyss,6=Haven,7=Portal"},
                "cost": {"type": "integer"},
                "set_id": {"type": "integer", "description": "e.g. 10010 for Set 10"},
                "rotation_only": {"type": "boolean", "default": False},
                "limit": {"type": "integer", "default": 15},
            },
        },
    },
    {
        "name": "svwb_sync_sources",
        "description": "Sync official card database and/or public meta sources (GameWith, Game8, shadowverse-wins, svlabo, note).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "include_cards": {"type": "boolean", "default": False, "description": "Set true on new expansion or balance patch"},
            },
        },
    },
    {
        "name": "svwb_meta_consensus",
        "description": "Get multi-source Rotation & Tournament Meta Consensus (GameWith Tier/Usage + Game8 Tier + WGP2026 + Win-Streak share).",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "svwb_win_streaks",
        "description": "Get latest live win-streak deck reports from shadowverse-wins.com.",
        "inputSchema": {
            "type": "object",
            "properties": {"limit": {"type": "integer", "default": 15}},
        },
    },
    {
        "name": "svwb_analyze_deck",
        "description": "Run deterministic 40-card legality check, cost curve, vial cost, keyword density, hypergeometric draw odds, and 10,000-trial mulligan simulation.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "cards": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "card": {"type": "string", "description": "card_id or CHT/JA/EN name"},
                            "count": {"type": "integer"},
                        },
                        "required": ["card", "count"],
                    },
                },
                "key_cards": {"type": "array", "items": {"type": "string"}},
                "going_first": {"type": "boolean", "default": True},
                "target_turn": {"type": "integer", "default": 5},
            },
            "required": ["cards"],
        },
    },
    {
        "name": "svwb_optimize_lineup",
        "description": "Recommend optimal tournament lineups (2deck_bo1, 2deck_bo3, 3deck_ban1) maximizing expected win rate against expected field or targeting a specific deck.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "format": {"type": "string", "enum": ["2deck_bo1", "2deck_bo3", "3deck_ban1"], "default": "2deck_bo3"},
                "target_deck": {"type": "string", "description": "Optional archetype to target/counter"},
                "top_k": {"type": "integer", "default": 5},
            },
        },
    },
    {
        "name": "svwb_nash_equilibrium",
        "description": "Compute zero-sum Nash Equilibrium deck mix over top meta archetypes via linear programming.",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "svwb_set_matchup",
        "description": "Update an archetype-vs-archetype matchup win rate in the local matchup matrix.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "deck_a": {"type": "string"},
                "deck_b": {"type": "string"},
                "win_rate": {"type": "number", "description": "Probability deck_a beats deck_b (0.01 to 0.99)"},
                "sample_size": {"type": "integer", "default": 50},
            },
            "required": ["deck_a", "deck_b", "win_rate"],
        },
    },
]


def dispatch_tool(name: str, arguments: Dict[str, Any], db_path: Path = DB_PATH) -> Any:
    if name == "svwb_status":
        return get_db_stats(db_path)
    if name == "svwb_search_cards":
        return search_cards(
            str(arguments.get("query", "")),
            class_id=arguments.get("class_id"),
            cost=arguments.get("cost"),
            set_id=arguments.get("set_id"),
            rotation_only=bool(arguments.get("rotation_only", False)),
            limit=int(arguments.get("limit", 15)),
            db_path=db_path,
        )
    if name == "svwb_sync_sources":
        return sync_all(include_cards=bool(arguments.get("include_cards", False)), db_path=db_path)
    if name == "svwb_meta_consensus":
        return get_meta_consensus(db_path)
    if name == "svwb_win_streaks":
        conn = get_conn(db_path)
        try:
            rows = conn.execute(
                "SELECT * FROM win_streaks ORDER BY id ASC LIMIT ?", (int(arguments.get("limit", 15)),)
            ).fetchall()
            return [dict(r) for r in rows]
        finally:
            conn.close()
    if name == "svwb_analyze_deck":
        entries = [(item["card"], int(item["count"])) for item in arguments.get("cards", [])]
        return analyze_deck(
            entries,
            key_card_queries=arguments.get("key_cards"),
            going_first=bool(arguments.get("going_first", True)),
            target_turn=int(arguments.get("target_turn", 5)),
            db_path=db_path,
        )
    if name == "svwb_optimize_lineup":
        return optimize_lineup(
            fmt=str(arguments.get("format", "2deck_bo3")),
            target_deck=arguments.get("target_deck"),
            top_k=int(arguments.get("top_k", 5)),
            db_path=db_path,
        )
    if name == "svwb_nash_equilibrium":
        return solve_nash_equilibrium(db_path=db_path)
    if name == "svwb_set_matchup":
        return set_matchup(
            str(arguments["deck_a"]),
            str(arguments["deck_b"]),
            float(arguments["win_rate"]),
            sample_size=int(arguments.get("sample_size", 50)),
            db_path=db_path,
        )
    raise ValueError(f"Unknown tool: {name}")


def handle_rpc_request(req: Dict[str, Any], db_path: Path = DB_PATH) -> Dict[str, Any] | None:
    method = req.get("method")
    req_id = req.get("id")
    params = req.get("params") or {}

    if method == "notifications/initialized":
        return None

    if method == "initialize":
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {
                "protocolVersion": "2024-11-05",
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "svwb-brain-mcp", "version": __version__},
            },
        }

    if method == "tools/list":
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {"tools": TOOLS_SPEC},
        }

    if method == "tools/call":
        tool_name = params.get("name", "")
        tool_args = params.get("arguments") or {}
        try:
            output = dispatch_tool(tool_name, tool_args, db_path=db_path)
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "content": [{"type": "text", "text": json.dumps(output, ensure_ascii=False, indent=2)}],
                    "isError": False,
                },
            }
        except Exception as exc:
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "content": [{"type": "text", "text": f"Error: {type(exc).__name__}: {exc}"}],
                    "isError": True,
                },
            }

    return {
        "jsonrpc": "2.0",
        "id": req_id,
        "error": {"code": -32601, "message": f"Method not found: {method}"},
    }


def run_stdio_server(db_path: Path = DB_PATH) -> None:
    init_db(db_path)
    for raw_line in sys.stdin:
        line = raw_line.strip()
        if not line:
            continue
        try:
            req = json.loads(line)
        except json.JSONDecodeError:
            continue
        resp = handle_rpc_request(req, db_path=db_path)
        if resp is not None:
            sys.stdout.write(json.dumps(resp, ensure_ascii=False) + "\n")
            sys.stdout.flush()


def main() -> None:
    run_stdio_server(DB_PATH)


if __name__ == "__main__":
    main()

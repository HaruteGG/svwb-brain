"""End-to-end verification tests for svwb-brain (DB, Deck Analyzer, Tournament Optimizer, MCP, FastAPI)."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

from fastapi.testclient import TestClient

from svwb_brain.analyzer import analyze_deck, compute_draw_probabilities, get_meta_consensus
from svwb_brain.config import DB_PATH
from svwb_brain.db import get_db_stats, search_cards
from svwb_brain.mcp_server import handle_rpc_request
from svwb_brain.tournament import optimize_lineup, solve_nash_equilibrium
from svwb_brain.web import create_app


def run_all_tests() -> None:
    stats = get_db_stats(DB_PATH)
    assert stats["cards"] >= 900, f"Expected >= 900 official cards, got {stats['cards']}"
    assert stats["card_sets"] >= 10, f"Expected >= 10 sets, got {stats['card_sets']}"
    assert stats["meta_entries"] >= 10, f"Expected live meta entries, got {stats['meta_entries']}"
    assert stats["articles"] >= 10, f"Expected live articles (svlabo+note), got {stats['articles']}"

    # 1. Multi-language card search
    cards_cht = search_cards("超進化", rotation_only=True, limit=10, db_path=DB_PATH)
    assert len(cards_cht) >= 5, "Expected >=5 Rotation cards matching 超進化"

    # 2. Deterministic Deck Analyzer (build a legal 40-card Rotation Forestcraft deck from live DB)
    forest_cards = search_cards("", class_id=1, rotation_only=True, limit=15, db_path=DB_PATH)
    deck_entries = [(c["card_id"], 3) for c in forest_cards[:13]] + [(forest_cards[13]["card_id"], 1)]
    deck_res = analyze_deck(
        deck_entries,
        key_card_queries=[forest_cards[0]["name_cht"]],
        going_first=True,
        target_turn=5,
        db_path=DB_PATH,
    )
    assert deck_res["legality"]["total_cards"] == 40
    assert deck_res["legality"]["is_rotation_legal"] is True
    assert deck_res["probabilities"]["mulligan_simulation"]["t2_play_prob_pct"] >= 0.0

    # 3. Hypergeometric math sanity check (3 copies in 40-card deck, T1 going 1st = 5 seen -> ~33.75%)
    probs = compute_draw_probabilities(40, 3, going_first=True, max_turn=4)
    assert 33.0 <= probs[0]["prob_pct"] <= 34.5, f"Unexpected T1 draw prob: {probs[0]}"

    # 4. Meta consensus & Tournament Optimizer (all 3 formats + Nash Equilibrium)
    meta = get_meta_consensus(DB_PATH)
    assert len(meta) >= 5
    for fmt in ("2deck_bo1", "2deck_bo3", "3deck_ban1"):
        opt = optimize_lineup(fmt=fmt, top_k=3, db_path=DB_PATH)
        assert len(opt["recommendations"]) == 3, f"Expected 3 recommendations for {fmt}"
    nash = solve_nash_equilibrium(DB_PATH)
    assert "nash_equilibrium_mix" in nash and len(nash["nash_equilibrium_mix"]) >= 1

    # 5. MCP JSON-RPC 2.0 handshake & tool call
    init_resp = handle_rpc_request({"jsonrpc": "2.0", "id": 1, "method": "initialize"}, DB_PATH)
    assert init_resp and init_resp["result"]["serverInfo"]["name"] == "svwb-brain-mcp"
    list_resp = handle_rpc_request({"jsonrpc": "2.0", "id": 2, "method": "tools/list"}, DB_PATH)
    assert list_resp and len(list_resp["result"]["tools"]) == 9
    call_resp = handle_rpc_request(
        {
            "jsonrpc": "2.0",
            "id": 3,
            "method": "tools/call",
            "params": {"name": "svwb_optimize_lineup", "arguments": {"format": "2deck_bo3", "top_k": 2}},
        },
        DB_PATH,
    )
    assert call_resp and call_resp["result"]["isError"] is False

    # 6. FastAPI Web Workbench endpoints
    app = create_app(DB_PATH)
    client = TestClient(app)
    assert client.get("/").status_code == 200
    assert client.get("/api/status").json()["cards"] == stats["cards"]
    assert client.get("/api/meta").status_code == 200
    assert client.get("/api/tournament/optimize?fmt=3deck_ban1").status_code == 200
    assert client.get("/api/tournament/nash").status_code == 200

    print("ALL TESTS PASSED:", json.dumps({
        "cards": stats["cards"],
        "rotation_cards": stats["rotation_cards"],
        "card_sets": stats["card_sets"],
        "meta_entries": stats["meta_entries"],
        "articles": stats["articles"],
        "top_2deck_bo3": optimize_lineup(fmt="2deck_bo3", top_k=3, db_path=DB_PATH)["recommendations"],
        "top_3deck_ban1": optimize_lineup(fmt="3deck_ban1", top_k=2, db_path=DB_PATH)["recommendations"],
        "nash": nash,
    }, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    run_all_tests()

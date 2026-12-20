"""FastAPI live web workbench for svwb-brain."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List, Optional

from fastapi import FastAPI, Query
from fastapi.responses import HTMLResponse
from pydantic import BaseModel

from . import __version__
from .analyzer import analyze_deck, get_meta_consensus
from .config import DB_PATH
from .connectors import sync_all
from .db import get_conn, get_db_stats, init_db, search_cards
from .tournament import optimize_lineup, seed_default_matchups, set_matchup, solve_nash_equilibrium


class DeckItem(BaseModel):
    card: str
    count: int


class DeckAnalyzeRequest(BaseModel):
    cards: List[DeckItem]
    key_cards: List[str] = []
    going_first: bool = True
    target_turn: int = 5


class MatchupUpdateRequest(BaseModel):
    deck_a: str
    deck_b: str
    win_rate: float
    sample_size: int = 50


DASHBOARD_HTML = """<!doctype html>
<html lang="zh-Hant">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width,initial-scale=1" />
  <title>svwb-brain｜闇影詩章：凌越世界 戰術情報工作台</title>
  <style>
    :root { --bg:#0f172a; --card:#1e293b; --muted:#94a3b8; --text:#f1f5f9; --accent:#38bdf8; --good:#34d399; --warn:#fbbf24; }
    * { box-sizing:border-box; }
    body { margin:0; font-family:system-ui,-apple-system,"Noto Sans TC",sans-serif; background:var(--bg); color:var(--text); }
    header { padding:20px 28px; border-bottom:1px solid #334155; display:flex; justify-content:space-between; align-items:center; flex-wrap:wrap; gap:12px; }
    h1 { margin:0; font-size:20px; }
    .badge { background:#0ea5e922; color:var(--accent); border:1px solid #0ea5e955; padding:4px 10px; border-radius:999px; font-size:12px; }
    main { max-width:1220px; margin:0 auto; padding:24px; display:grid; gap:20px; }
    .grid-2 { display:grid; grid-template-columns:repeat(auto-fit,minmax(360px,1fr)); gap:20px; }
    .card { background:var(--card); border:1px solid #334155; border-radius:12px; padding:18px; }
    .card h2 { margin:0 0 12px; font-size:16px; color:var(--accent); }
    table { width:100%; border-collapse:collapse; font-size:13px; }
    th, td { text-align:left; padding:8px 10px; border-bottom:1px solid #334155; }
    th { color:var(--muted); font-weight:600; }
    .num { text-align:right; font-variant-numeric:tabular-nums; }
    .controls { display:flex; gap:8px; flex-wrap:wrap; margin-bottom:12px; }
    input, select, button { background:#0f172a; color:var(--text); border:1px solid #475569; border-radius:8px; padding:8px 10px; font-size:13px; }
    button { background:#0284c7; border-color:#0284c7; cursor:pointer; font-weight:600; }
    button:hover { background:#0369a1; }
    .pill { display:inline-block; padding:2px 8px; border-radius:6px; font-size:11px; background:#334155; }
    .pill.t1 { background:#10b98133; color:var(--good); }
    .muted { color:var(--muted); font-size:12px; }
    pre { background:#0b1120; padding:12px; border-radius:8px; overflow:auto; font-size:12px; max-height:280px; }
  </style>
</head>
<body>
  <header>
    <div>
      <h1>svwb-brain｜闇影詩章：凌越世界 戰術情報引擎</h1>
      <div class="muted" id="statsLine">載入本地 SQLite + FTS5 資料庫中...</div>
    </div>
    <span class="badge">Agent-Native CLI + MCP + Live Workbench</span>
  </header>
  <main>
    <section class="card">
      <h2>跨來源環境共識（GameWith + Game8 + WGP2026 + 連勝網）</h2>
      <div style="overflow:auto;">
        <table id="metaTable">
          <thead>
            <tr>
              <th>牌型（繁中 / 日文）</th>
              <th>職業</th>
              <th>GameWith</th>
              <th>Game8</th>
              <th class="num">WGP Day1</th>
              <th class="num">連勝占比</th>
              <th class="num">綜合評分</th>
              <th>環境定位</th>
            </tr>
          </thead>
          <tbody></tbody>
        </table>
      </div>
    </section>

    <div class="grid-2">
      <section class="card">
        <h2>賽事帶牌最佳化器（BO1 / BO3 / 3副Ban1）</h2>
        <div class="controls">
          <select id="tournFmt">
            <option value="2deck_bo3">2副 BO3 (Conquest)</option>
            <option value="2deck_bo1">2副 BO1</option>
            <option value="3deck_ban1">3副 BO3 (Ban 1)</option>
          </select>
          <input id="targetDeck" placeholder="選填：指定抓牌對象（如 連擊精靈）" />
          <button onclick="runOptimize()">計算最優帶牌</button>
        </div>
        <div id="tournResult" class="muted">點擊按鈕計算當前環境期望勝率最高陣容。</div>
      </section>

      <section class="card">
        <h2>官方多語系卡表檢索（繁中 / 日文 / 英文）</h2>
        <div class="controls">
          <input id="cardQuery" placeholder="輸入卡名、關鍵字（如 超進化、土之秘術）" style="flex:1;" />
          <button onclick="searchCards()">搜尋卡片</button>
        </div>
        <div id="cardResults" class="muted">輸入關鍵字即時查詢本地 SQLite 卡庫。</div>
      </section>
    </div>
  </main>

  <script>
    async function loadInit() {
      const st = await (await fetch('/api/status')).json();
      document.getElementById('statsLine').textContent =
        `卡庫：${st.cards} 張（指定 ${st.rotation_cards} 張）｜卡包：${st.card_sets} 彈（最新：${st.latest_set.name_cht || st.latest_set.name_ja || '-'}）｜連勝紀錄：${st.win_streaks} 筆｜對局矩陣：${st.matchup_matrix} 條`;
      const meta = await (await fetch('/api/meta')).json();
      const tbody = document.querySelector('#metaTable tbody');
      tbody.innerHTML = meta.slice(0, 15).map(r => `
        <tr>
          <td><strong>${r.archetype_cht}</strong> <span class="muted">${r.archetype_ja}</span></td>
          <td>${r.class_cht}</td>
          <td><span class="pill ${r.gamewith_tier==='Tier1'?'t1':''}">${r.gamewith_tier||'-'}</span></td>
          <td><span class="pill ${r.game8_tier==='SS'?'t1':''}">${r.game8_tier||'-'}</span></td>
          <td class="num">${r.wgp_day1_pct!=null ? r.wgp_day1_pct+'%' : '-'}</td>
          <td class="num">${r.win_streak_share_pct!=null ? r.win_streak_share_pct+'%' : '-'}</td>
          <td class="num"><strong>${r.composite_score}</strong></td>
          <td>${r.meta_role}</td>
        </tr>
      `).join('');
      runOptimize();
    }

    async function runOptimize() {
      const fmt = document.getElementById('tournFmt').value;
      const target = document.getElementById('targetDeck').value.trim();
      const q = new URLSearchParams({fmt, top_k: 5});
      if (target) q.set('target_deck', target);
      const data = await (await fetch('/api/tournament/optimize?' + q.toString())).json();
      document.getElementById('tournResult').innerHTML = data.recommendations.map((r, i) => `
        <div style="padding:8px 0;border-bottom:1px solid #334155;">
          <div><strong>#${i+1} ${r.lineup_cht.join(' + ')}</strong></div>
          <div class="muted">預期勝率：<strong>${r.expected_win_rate_pct}%</strong>｜最差對局：${r.worst_matchup_pct}%（vs ${r.worst_opponent_cht.join(' + ')}）${r.priority_ban_cht ? '｜優先 Ban：'+r.priority_ban_cht : ''}${r.vs_target_win_rate_pct ? '｜抓牌勝率：'+r.vs_target_win_rate_pct+'%' : ''}</div>
        </div>
      `).join('');
    }

    async function searchCards() {
      const q = document.getElementById('cardQuery').value.trim();
      const cards = await (await fetch('/api/cards?q=' + encodeURIComponent(q) + '&limit=8')).json();
      document.getElementById('cardResults').innerHTML = cards.map(c => `
        <div style="padding:8px 0;border-bottom:1px solid #334155;">
          <div><strong>[${c.cost}費] ${c.name_cht}</strong> <span class="muted">${c.name_ja}｜${c.class_cht}｜${c.set_name_cht || c.card_set_id}</span></div>
          <div class="muted">${(c.skill_cht || '無效果').slice(0, 120)}</div>
        </div>
      `).join('') || '<div class="muted">查無符合卡片</div>';
    }

    loadInit();
  </script>
</body>
</html>
"""


def create_app(db_path: Path = DB_PATH) -> FastAPI:
    init_db(db_path)
    seed_default_matchups(db_path)
    app = FastAPI(title="svwb-brain Live Workbench", version=__version__)

    @app.get("/", response_class=HTMLResponse)
    def home() -> str:
        return DASHBOARD_HTML

    @app.get("/api/status")
    def api_status() -> Dict[str, Any]:
        return get_db_stats(db_path)

    @app.get("/api/cards")
    def api_cards(
        q: str = "",
        class_id: Optional[int] = None,
        cost: Optional[int] = None,
        set_id: Optional[int] = None,
        rotation_only: bool = False,
        limit: int = Query(default=20, le=100),
    ) -> List[Dict[str, Any]]:
        return search_cards(
            q,
            class_id=class_id,
            cost=cost,
            set_id=set_id,
            rotation_only=rotation_only,
            limit=limit,
            db_path=db_path,
        )

    @app.get("/api/meta")
    def api_meta() -> List[Dict[str, Any]]:
        return get_meta_consensus(db_path)

    @app.get("/api/streaks")
    def api_streaks(limit: int = 20) -> List[Dict[str, Any]]:
        conn = get_conn(db_path)
        try:
            return [
                dict(r)
                for r in conn.execute("SELECT * FROM win_streaks ORDER BY id ASC LIMIT ?", (limit,)).fetchall()
            ]
        finally:
            conn.close()

    @app.post("/api/deck/analyze")
    def api_deck_analyze(req: DeckAnalyzeRequest) -> Dict[str, Any]:
        entries = [(item.card, item.count) for item in req.cards]
        return analyze_deck(
            entries,
            key_card_queries=req.key_cards,
            going_first=req.going_first,
            target_turn=req.target_turn,
            db_path=db_path,
        )

    @app.get("/api/tournament/optimize")
    def api_tourn_optimize(
        fmt: str = "2deck_bo3",
        target_deck: Optional[str] = None,
        top_k: int = 5,
    ) -> Dict[str, Any]:
        return optimize_lineup(fmt=fmt, target_deck=target_deck, top_k=top_k, db_path=db_path)

    @app.get("/api/tournament/nash")
    def api_tourn_nash() -> Dict[str, Any]:
        return solve_nash_equilibrium(db_path=db_path)

    @app.post("/api/tournament/matchup")
    def api_set_matchup(req: MatchupUpdateRequest) -> Dict[str, Any]:
        return set_matchup(req.deck_a, req.deck_b, req.win_rate, sample_size=req.sample_size, db_path=db_path)

    @app.post("/api/sync")
    def api_sync(include_cards: bool = False) -> Dict[str, Any]:
        return sync_all(include_cards=include_cards, db_path=db_path)

    return app

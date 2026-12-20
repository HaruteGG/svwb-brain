# svwb-brain — Agent-Native Shadowverse: Worlds Beyond Intelligence Engine

參考 `poe2brain` 的架構設計，專為《闇影詩章：凌越世界》（Shadowverse: Worlds Beyond, SVWB）打造的本地資料庫、公開環境聚合、確定性牌組機率計算與賽事帶牌最佳化引擎。

## 核心模組
1. **官方多語系卡庫（SQLite + FTS5）**：串接 Cygames 官方 `shadowverse-wb.com/web/CardList/cardList`，支援繁中（`cht`）、日文（`ja`）、英文（`en`）全卡表增量抓取、自動判斷指定（Rotation）卡包與新卡／平衡改動 Diff 紀錄。
2. **多來源環境共識引擎**：串接 **GameWith**（Tier 表、使用率、WGP 2026 賽事攜帶率）、**Game8**（Tier 表與星等）、**連勝網 (`shadowverse-wins.com`)**（高連勝構築與占比）、**シャドラボ (`svlabo.jp`)** 與 **note (`note.com`)** RSS。
3. **確定性牌組分析器**：40 張合法性檢查、指定/無限制檢核、乙太造價、費用曲線、關鍵字密度、`scipy.stats.hypergeom` 精確抽牌機率與 10,000 次蒙地卡羅留牌模擬。
4. **賽事帶牌與賽局最佳化器**：支援 `2deck_bo1`、`2deck_bo3`（Conquest）、`3deck_ban1`（3 副 Ban 1），提供預期環境最佳陣容、指定抓牌陣容、最優 Ban 選與 `scipy.optimize.linprog` Nash 均衡求解。
5. **Agent-Native 介面**：同時提供 `svwb` CLI（`--json`）、標準 JSON-RPC 2.0 `svwb-brain-mcp`（免額外 SDK 依賴）與 FastAPI 本地 Web 工作台。

## 快速上手

```bash
pip install -e .

# 1. 檢視本地資料庫狀態（已預先同步最新卡庫與公開 Meta）
svwb status --json

# 2. 新卡包或平衡調整後一鍵增量同步（含卡片 Diff 偵測）
svwb sync all --json

# 3. 搜尋卡片（繁中 / 日文 / 英文皆可）
svwb card search "超進化" --rotation --limit 10 --json

# 4. 查看跨來源環境共識
svwb meta consensus --json

# 5. 賽事帶牌最佳化（支援 2deck_bo1 / 2deck_bo3 / 3deck_ban1）
svwb tournament optimize --format 2deck_bo3 --top 5 --json
svwb tournament optimize --format 3deck_ban1 --target "連擊精靈" --json
svwb tournament nash --json

# 6. 啟動本地 Web 工作台
svwb serve --host 127.0.0.1 --port 8787
```

## MCP 接入設定（Claude Code / Cursor / Antigravity）

```json
{
  "mcpServers": {
    "svwb-brain": {
      "command": "svwb-brain-mcp"
    }
  }
}
```

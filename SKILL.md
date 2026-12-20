---
name: svwb-brain
description: Query official Shadowverse: Worlds Beyond cards, multi-source Rotation/Tournament meta consensus, deterministic deck probabilities, and optimal tournament lineups via svwb CLI or svwb-brain-mcp.
---

# svwb-brain Agent Workflow

1. **Zero Hallucination on Cards**: Never guess SVWB card text, cost, or Rotation legality from Classic Shadowverse memory. Always call `svwb_search_cards` (or `svwb card search <query> --json`).
2. **New Expansion / Balance Patch**: Run `svwb_sync_sources(include_cards=true)` (or `svwb sync cards --json`), then inspect `svwb card diff --json` to ground reviews in exact official stats/text changes.
3. **Meta & Tournament Lineups**: Call `svwb_meta_consensus` and `svwb_optimize_lineup(format="2deck_bo3"|"3deck_ban1"|"2deck_bo1")` rather than guessing matchups. Update scrim win rates via `svwb_set_matchup` before re-optimizing.
4. **Deck Evaluation**: Call `svwb_analyze_deck` to verify 40-card legality, vial cost, curve, and 10,000-trial mulligan probabilities before suggesting tech swaps.

"""Centralized configuration for svwb-brain."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Dict, List

PACKAGE_ROOT = Path(__file__).resolve().parents[2]
DATA_DIR = Path(os.environ.get("SVWB_DATA_DIR", str(PACKAGE_ROOT / "data")))
DB_PATH = Path(os.environ.get("SVWB_DB_PATH", str(DATA_DIR / "svwb.sqlite")))

CONFIG: Dict[str, object] = {
    "user_agent": (
        "Mozilla/5.0 (compatible; Google-Agent; "
        "+https://developers.google.com/crawling/docs/crawlers-fetchers/google-agent)"
    ),
    "http_timeout_sec": 20.0,
    "http_retries": 3,
    "request_delay_sec": 0.25,
    "rotation_set_count": 6,  # Basic (10000) + latest 6 expansions
    "default_langs": ["cht", "ja", "en"],
    "web_host": os.environ.get("SVWB_WEB_HOST", "127.0.0.1"),
    "web_port": int(os.environ.get("SVWB_WEB_PORT", "8787")),
    "sources": {
        "official_card_api": "https://shadowverse-wb.com/web/CardList/cardList",
        "gamewith_tier_url": "https://gamewith.jp/shadowverse-wb/497197",
        "gamewith_wgp_url": "https://gamewith.jp/shadowverse-wb/595072",
        "game8_tier_url": "https://game8.jp/shadowverse-beyond/694512",
        "shadowverse_wins_url": "https://shadowverse-wins.com/",
        "svlabo_rss_url": "https://svlabo.jp/?xml",
        "svlabo_wb_url": os.environ.get("SVWB_SVLABO_WB_URL", ""),
        "note_hashtag_rss": "https://note.com/hashtag/%E3%82%B7%E3%83%A3%E3%83%89%E3%83%90WB/rss",
    },
    "vial_costs": {
        1: 50,    # Bronze
        2: 200,   # Silver
        3: 800,   # Gold
        4: 3500,  # Legend
    },
}

CLASS_MAP: Dict[int, Dict[str, str]] = {
    0: {"ja": "ニュートラル", "cht": "中立", "en": "Neutral"},
    1: {"ja": "エルフ", "cht": "精靈", "en": "Forestcraft"},
    2: {"ja": "ロイヤル", "cht": "皇家護衛", "en": "Swordcraft"},
    3: {"ja": "ウィッチ", "cht": "巫師", "en": "Runecraft"},
    4: {"ja": "ドラゴン", "cht": "龍族", "en": "Dragoncraft"},
    5: {"ja": "ナイトメア", "cht": "夜魔", "en": "Abysscraft"},
    6: {"ja": "ビショップ", "cht": "主教", "en": "Havencraft"},
    7: {"ja": "ネメシス", "cht": "復仇者", "en": "Portalcraft"},
}

CARD_TYPE_MAP: Dict[int, Dict[str, str]] = {
    1: {"ja": "フォロワー", "cht": "從者", "en": "Follower"},
    2: {"ja": "アミュレット", "cht": "護符", "en": "Amulet"},
    3: {"ja": "アミュレット", "cht": "護符", "en": "Amulet"},
    4: {"ja": "スペル", "cht": "法術", "en": "Spell"},
}

RARITY_MAP: Dict[int, Dict[str, str]] = {
    1: {"ja": "ブロンズ", "cht": "青銅", "en": "Bronze"},
    2: {"ja": "シルバー", "cht": "白銀", "en": "Silver"},
    3: {"ja": "ゴールド", "cht": "黃金", "en": "Gold"},
    4: {"ja": "レジェンド", "cht": "傳說", "en": "Legendary"},
}

# Canonical Japanese archetype name -> (Traditional Chinese name, class_id, aliases)
ARCHETYPE_REGISTRY: Dict[str, Dict[str, object]] = {
    "コンボエルフ": {
        "cht": "連擊精靈",
        "class_id": 1,
        "aliases": ["コンボエルフ", "リノエルフ", "バフエルフ", "連擊精靈", "Combo Forest"],
    },
    "テンポエルフ": {
        "cht": "節奏精靈",
        "class_id": 1,
        "aliases": ["テンポエルフ", "進化テンポエルフ", "進化エルフ", "節奏精靈", "Tempo Forest"],
    },
    "海賊ロイヤル": {
        "cht": "海賊皇家",
        "class_id": 2,
        "aliases": ["海賊ロイヤル", "財寶皇", "海賊皇", "Barbaros Sword"],
    },
    "証拠ロイヤル": {
        "cht": "證據皇家",
        "class_id": 2,
        "aliases": ["証拠ロイヤル", "証拠連携", "連携ロイヤル", "證據皇", "Rally Sword"],
    },
    "秘術ウィッチ": {
        "cht": "秘術巫師",
        "class_id": 3,
        "aliases": ["秘術ウィッチ", "土ウィッチ", "スペル秘術ウィッチ", "土片巫", "秘術巫", "Earth Rite Rune"],
    },
    "セフィーウィッチ": {
        "cht": "實驗體巫師 (賽菲)",
        "class_id": 3,
        "aliases": ["セフィーウィッチ", "実験体ウィッチ", "賽菲巫", "實驗體巫", "Sephie Rune"],
    },
    "スペルウィッチ": {
        "cht": "增幅巫師",
        "class_id": 3,
        "aliases": ["スペルウィッチ", "スペルキマイラウィッチ", "リンクルウィッチ", "魔手ウィッチ", "增幅巫", "Spellboost Rune"],
    },
    "ランプドラゴン": {
        "cht": "跳費龍",
        "class_id": 4,
        "aliases": ["ランプドラゴン", "跳費龍", "Ramp Dragon"],
    },
    "フェイスドラゴン": {
        "cht": "快攻龍",
        "class_id": 4,
        "aliases": ["フェイスドラゴン", "アグロドラゴン", "快攻龍", "Face Dragon"],
    },
    "ミッドレンジナイトメア": {
        "cht": "中速夜魔",
        "class_id": 5,
        "aliases": ["ミッドレンジナイトメア", "中速夜魔", "Midrange Abyss"],
    },
    "アグロナイトメア": {
        "cht": "快攻夜魔",
        "class_id": 5,
        "aliases": ["アグロナイトメア", "ミルティオナイトメア", "シャクドウナイトメア", "快攻夜魔", "Aggro Abyss"],
    },
    "兎ビショップ": {
        "cht": "地害兔主教",
        "class_id": 6,
        "aliases": ["兎ビショップ", "ウサギビショップ", "兔教", "兔子主教", "Rabbit Haven"],
    },
    "アミュレットビショップ": {
        "cht": "護符主教",
        "class_id": 6,
        "aliases": ["アミュレットビショップ", "クキシロビショップ", "監獄ビショップ", "進化ビショップ", "護符教", "Amulet Haven"],
    },
    "融合ネメシス": {
        "cht": "融合復仇者",
        "class_id": 7,
        "aliases": ["融合ネメシス", "融合仇", "Fusion Portal"],
    },
    "AFネメシス": {
        "cht": "創造物復仇者 (AF)",
        "class_id": 7,
        "aliases": ["AFネメシス", "アーティファクトネメシス", "ハイランダーネメシス", "AF仇", "Artifact Portal"],
    },
}


def normalize_archetype(raw_name: str) -> tuple[str, str, int]:
    """Normalize raw Japanese/Chinese/English deck archetype name."""
    cleaned = raw_name.strip()
    for canonical, info in ARCHETYPE_REGISTRY.items():
        aliases: List[str] = info["aliases"]  # type: ignore[assignment]
        for alias in aliases:
            if alias in cleaned or cleaned in alias:
                return canonical, str(info["cht"]), int(info["class_id"])
    # Fallback class heuristic
    if "エルフ" in cleaned or "精靈" in cleaned:
        return cleaned, cleaned, 1
    if "ロイヤル" in cleaned or "皇家" in cleaned:
        return cleaned, cleaned, 2
    if "ウィッチ" in cleaned or "巫" in cleaned:
        return cleaned, cleaned, 3
    if "ドラゴン" in cleaned or "龍" in cleaned:
        return cleaned, cleaned, 4
    if "ナイトメア" in cleaned or "夜魔" in cleaned:
        return cleaned, cleaned, 5
    if "ビショップ" in cleaned or "主教" in cleaned:
        return cleaned, cleaned, 6
    if "ネメシス" in cleaned or "復仇" in cleaned or "仇" in cleaned:
        return cleaned, cleaned, 7
    return cleaned, cleaned, 0

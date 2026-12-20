"""Live public data connectors for Shadowverse: Worlds Beyond.

Supported sources:
1. Official Cygames CardList API (shadowverse-wb.com/web/CardList/cardList) [cht/ja/en]
2. GameWith (Tier list, usage %, WGP2026 tournament bring rates)
3. Game8 (Tier list + community star ratings)
4. shadowverse-wins.com (連勝網 live win-streak posts & archetype aggregation)
5. svlabo.jp (シャドラボ RSS/article feed; configurable svlabo_wb_url)
6. note.com (Hashtag RSS feed for SVWB deck guides & tournament reports)
"""

from __future__ import annotations

import hashlib
import json
import re
import time
import xml.etree.ElementTree as ET
from collections import Counter
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

import httpx
from bs4 import BeautifulSoup

from .config import CLASS_MAP, CONFIG, DB_PATH, normalize_archetype
from .db import get_conn, init_db, log_sync, now_iso, rebuild_cards_fts

TAG_RE = re.compile(r"<[^>]+>")
CLASS_KEYWORDS = ("エルフ", "ロイヤル", "ウィッチ", "ドラゴン", "ナイトメア", "ビショップ", "ネメシス")


def clean_skill_text(text: Optional[str]) -> str:
    if not text:
        return ""
    cleaned = TAG_RE.sub("", text)
    return cleaned.replace("\\n", "\n").strip()


def _http_get(
    client: httpx.Client,
    url: str,
    headers: Optional[Dict[str, str]] = None,
) -> httpx.Response:
    retries = int(CONFIG["http_retries"])
    req_headers = {"User-Agent": str(CONFIG["user_agent"])}
    if headers:
        req_headers.update(headers)
    last_err: Optional[Exception] = None
    for attempt in range(retries):
        try:
            resp = client.get(url, headers=req_headers, follow_redirects=True)
            resp.raise_for_status()
            return resp
        except Exception as exc:
            last_err = exc
            time.sleep(0.5 * (attempt + 1))
    assert last_err is not None
    raise last_err


def sync_official_cards(
    langs: Sequence[str] = ("cht", "ja", "en"),
    classes: Sequence[int] = (0, 1, 2, 3, 4, 5, 6, 7),
    db_path: Path = DB_PATH,
) -> Dict[str, Any]:
    """Fetch all official cards from shadowverse-wb.com across languages and detect diffs."""
    init_db(db_path)
    api_url = str(CONFIG["sources"]["official_card_api"])  # type: ignore[index]
    timeout = float(CONFIG["http_timeout_sec"])
    delay = float(CONFIG["request_delay_sec"])

    merged_cards: Dict[int, Dict[str, Any]] = {}
    set_names: Dict[str, Dict[int, str]] = {lang: {} for lang in langs}
    tribe_names_by_lang: Dict[str, Dict[str, str]] = {}

    with httpx.Client(timeout=timeout) as client:
        for lang in langs:
            for cls_id in classes:
                offset = 0
                total_count: Optional[int] = None
                while True:
                    url = f"{api_url}?offset={offset}&class={cls_id}"
                    resp = _http_get(client, url, headers={"lang": lang})
                    payload = resp.json()
                    data = payload.get("data", {})
                    if total_count is None:
                        total_count = int(data.get("count", 0))

                    for sid_str, sname in (data.get("card_set_names") or {}).items():
                        try:
                            set_names[lang][int(sid_str)] = str(sname)
                        except ValueError:
                            pass
                    if lang not in tribe_names_by_lang and data.get("tribe_names"):
                        tribe_names_by_lang[lang] = {
                            str(k): str(v) for k, v in data["tribe_names"].items()
                        }

                    main_ids = {int(k) for k in (data.get("cards") or {}).keys()}
                    details = data.get("card_details") or {}
                    if not details:
                        break

                    for cid_str, cobj in details.items():
                        cid = int(cid_str)
                        common = cobj.get("common") or {}
                        evo = cobj.get("evo") or {}
                        rec = merged_cards.setdefault(
                            cid,
                            {
                                "card_id": cid,
                                "base_card_id": int(common.get("base_card_id") or cid),
                                "card_set_id": int(common.get("card_set_id") or 0),
                                "class_id": int(common.get("class") if common.get("class") is not None else cls_id),
                                "card_type": int(common.get("type") or 1),
                                "rarity": int(common.get("rarity") or 1),
                                "cost": int(common.get("cost") or 0),
                                "atk": int(common.get("atk") or 0),
                                "life": int(common.get("life") or 0),
                                "tribes_raw": common.get("tribes") or [],
                                "is_token": 0 if cid in main_ids else 1,
                                "names": {},
                                "skills": {},
                                "evo_skills": {},
                            },
                        )
                        if cid in main_ids:
                            rec["is_token"] = 0
                        rec["names"][lang] = str(common.get("name") or "")
                        rec["skills"][lang] = clean_skill_text(common.get("skill_text"))
                        rec["evo_skills"][lang] = clean_skill_text(evo.get("skill_text"))

                    offset += 30
                    if offset >= total_count:
                        break
                    time.sleep(delay)

    all_set_ids = sorted(
        {sid for lang_map in set_names.values() for sid in lang_map.keys()}
    )
    non_basic_sets = [sid for sid in all_set_ids if sid != 10000 and sid >= 10001]
    rot_n = int(CONFIG["rotation_set_count"])
    rotation_set_ids = {10000} | set(non_basic_sets[-rot_n:])

    ts = now_iso()
    conn = get_conn(db_path)
    new_count = 0
    mod_count = 0
    try:
        for sid in all_set_ids:
            conn.execute(
                """
                INSERT INTO card_sets (set_id, name_ja, name_cht, name_en, is_rotation, updated_at)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(set_id) DO UPDATE SET
                    name_ja=excluded.name_ja,
                    name_cht=excluded.name_cht,
                    name_en=excluded.name_en,
                    is_rotation=excluded.is_rotation,
                    updated_at=excluded.updated_at
                """,
                (
                    sid,
                    set_names.get("ja", {}).get(sid, ""),
                    set_names.get("cht", {}).get(sid, ""),
                    set_names.get("en", {}).get(sid, ""),
                    1 if sid in rotation_set_ids else 0,
                    ts,
                ),
            )

        existing_rows = {
            r["card_id"]: dict(r)
            for r in conn.execute(
                "SELECT card_id, cost, atk, life, skill_ja, skill_cht, content_hash, first_seen_at FROM cards"
            ).fetchall()
        }

        tribe_lookup = tribe_names_by_lang.get("cht") or tribe_names_by_lang.get("ja") or {}
        for cid, rec in merged_cards.items():
            cls_info = CLASS_MAP.get(rec["class_id"], CLASS_MAP[0])
            tribes_list = [
                tribe_lookup.get(str(t), str(t))
                for t in rec["tribes_raw"]
                if str(t) != "0"
            ]
            name_ja = rec["names"].get("ja", "")
            name_cht = rec["names"].get("cht", "") or name_ja
            name_en = rec["names"].get("en", "")
            skill_ja = rec["skills"].get("ja", "")
            skill_cht = rec["skills"].get("cht", "") or skill_ja
            skill_en = rec["skills"].get("en", "")
            evo_ja = rec["evo_skills"].get("ja", "")
            evo_cht = rec["evo_skills"].get("cht", "") or evo_ja
            evo_en = rec["evo_skills"].get("en", "")
            is_rot = 1 if rec["card_set_id"] in rotation_set_ids else 0

            hash_payload = json.dumps(
                {
                    "cost": rec["cost"],
                    "atk": rec["atk"],
                    "life": rec["life"],
                    "skill_ja": skill_ja,
                    "evo_ja": evo_ja,
                },
                sort_keys=True,
                ensure_ascii=False,
            )
            chash = hashlib.sha256(hash_payload.encode("utf-8")).hexdigest()[:16]

            old = existing_rows.get(cid)
            first_seen = old["first_seen_at"] if old else ts
            if old is None:
                new_count += 1
                if existing_rows:
                    conn.execute(
                        """
                        INSERT INTO card_diffs (card_id, card_set_id, change_type, name_cht, name_ja, diff_json, detected_at)
                        VALUES (?, ?, 'NEW', ?, ?, ?, ?)
                        """,
                        (cid, rec["card_set_id"], name_cht, name_ja, hash_payload, ts),
                    )
            elif old["content_hash"] != chash:
                mod_count += 1
                diff_obj = {
                    "before": {
                        "cost": old["cost"],
                        "atk": old["atk"],
                        "life": old["life"],
                        "skill_ja": old["skill_ja"],
                    },
                    "after": {
                        "cost": rec["cost"],
                        "atk": rec["atk"],
                        "life": rec["life"],
                        "skill_ja": skill_ja,
                    },
                }
                conn.execute(
                    """
                    INSERT INTO card_diffs (card_id, card_set_id, change_type, name_cht, name_ja, diff_json, detected_at)
                    VALUES (?, ?, 'MODIFIED', ?, ?, ?, ?)
                    """,
                    (
                        cid,
                        rec["card_set_id"],
                        name_cht,
                        name_ja,
                        json.dumps(diff_obj, ensure_ascii=False),
                        ts,
                    ),
                )

            conn.execute(
                """
                INSERT INTO cards (
                    card_id, base_card_id, card_set_id, class_id,
                    class_ja, class_cht, class_en,
                    card_type, rarity, cost, atk, life, tribes_json,
                    name_ja, name_cht, name_en,
                    skill_ja, skill_cht, skill_en,
                    evo_skill_ja, evo_skill_cht, evo_skill_en,
                    is_token, is_rotation, content_hash, first_seen_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(card_id) DO UPDATE SET
                    base_card_id=excluded.base_card_id,
                    card_set_id=excluded.card_set_id,
                    class_id=excluded.class_id,
                    class_ja=excluded.class_ja,
                    class_cht=excluded.class_cht,
                    class_en=excluded.class_en,
                    card_type=excluded.card_type,
                    rarity=excluded.rarity,
                    cost=excluded.cost,
                    atk=excluded.atk,
                    life=excluded.life,
                    tribes_json=excluded.tribes_json,
                    name_ja=excluded.name_ja,
                    name_cht=excluded.name_cht,
                    name_en=excluded.name_en,
                    skill_ja=excluded.skill_ja,
                    skill_cht=excluded.skill_cht,
                    skill_en=excluded.skill_en,
                    evo_skill_ja=excluded.evo_skill_ja,
                    evo_skill_cht=excluded.evo_skill_cht,
                    evo_skill_en=excluded.evo_skill_en,
                    is_token=excluded.is_token,
                    is_rotation=excluded.is_rotation,
                    content_hash=excluded.content_hash,
                    updated_at=excluded.updated_at
                """,
                (
                    cid,
                    rec["base_card_id"],
                    rec["card_set_id"],
                    rec["class_id"],
                    cls_info["ja"],
                    cls_info["cht"],
                    cls_info["en"],
                    rec["card_type"],
                    rec["rarity"],
                    rec["cost"],
                    rec["atk"],
                    rec["life"],
                    json.dumps(tribes_list, ensure_ascii=False),
                    name_ja,
                    name_cht,
                    name_en,
                    skill_ja,
                    skill_cht,
                    skill_en,
                    evo_ja,
                    evo_cht,
                    evo_en,
                    rec["is_token"],
                    is_rot,
                    chash,
                    first_seen,
                    ts,
                ),
            )

        fts_count = rebuild_cards_fts(conn)
        log_sync(
            conn,
            "official_cards",
            "ok",
            len(merged_cards),
            f"sets={len(all_set_ids)}, new={new_count}, modified={mod_count}, fts={fts_count}",
        )
        conn.commit()
    finally:
        conn.close()

    return {
        "source": "official_cards",
        "status": "ok",
        "cards_synced": len(merged_cards),
        "sets_synced": len(all_set_ids),
        "rotation_sets": sorted(rotation_set_ids),
        "new_cards": new_count,
        "modified_cards": mod_count,
    }


def _tier_to_score(tier: str) -> float:
    t = tier.upper().strip()
    mapping = {
        "SS": 96.0,
        "TIER1": 92.0,
        "S": 90.0,
        "TIER2": 80.0,
        "A": 78.0,
        "TIER3": 66.0,
        "B": 65.0,
        "TIER4": 52.0,
        "C": 52.0,
    }
    return mapping.get(t, 60.0)


def sync_gamewith(db_path: Path = DB_PATH) -> Dict[str, Any]:
    """Fetch Rotation Tier List, Usage %, and WGP2026 tournament bring rates from GameWith."""
    init_db(db_path)
    tier_url = str(CONFIG["sources"]["gamewith_tier_url"])  # type: ignore[index]
    wgp_url = str(CONFIG["sources"]["gamewith_wgp_url"])  # type: ignore[index]
    timeout = float(CONFIG["http_timeout_sec"])
    ts = now_iso()

    entries: List[Tuple[Any, ...]] = []
    with httpx.Client(timeout=timeout) as client:
        resp = _http_get(client, tier_url)
        soup = BeautifulSoup(resp.text, "html.parser")
        lines = [ln.strip() for ln in soup.get_text("\n", strip=True).splitlines() if ln.strip()]

        # Parse both Tier1..Tier4 table AND Sランク（Tier1）/ Aランク（Tier2）/ Bランク（Tier3） headings
        tier_heading_map = {
            "Sランク（Tier1）": "Tier1",
            "Sランク(Tier1)": "Tier1",
            "Aランク（Tier2）": "Tier2",
            "Aランク(Tier2)": "Tier2",
            "Bランク（Tier3）": "Tier3",
            "Bランク(Tier3)": "Tier3",
            "Cランク（Tier4）": "Tier4",
            "Cランク(Tier4)": "Tier4",
            "Tier1": "Tier1",
            "Tier2": "Tier2",
            "Tier3": "Tier3",
            "Tier4": "Tier4",
        }
        current_tier: Optional[str] = None
        seen_tier_arch = set()
        for ln in lines:
            if ln in tier_heading_map:
                current_tier = tier_heading_map[ln]
                continue
            if "最強デッキの評価基準" in ln:
                current_tier = None
                continue
            if (
                current_tier
                and 3 <= len(ln) <= 22
                and any(c in ln for c in CLASS_KEYWORDS)
                and "デッキ" not in ln
                and "作成コスト" not in ln
                and "・" not in ln
            ):
                arch_ja, arch_cht, cls_id = normalize_archetype(ln)
                if arch_ja not in seen_tier_arch:
                    seen_tier_arch.add(arch_ja)
                    entries.append(
                        (
                            "gamewith_tier",
                            "rotation",
                            arch_ja,
                            arch_cht,
                            cls_id,
                            current_tier,
                            _tier_to_score(current_tier),
                            None,
                            None,
                            None,
                            f"GameWith {current_tier} ({ln})",
                            tier_url,
                            ts,
                        )
                    )

        usage_re = re.compile(r"^(\d+(?:\.\d+)?)%$")
        seen_usage = set()
        for idx, ln in enumerate(lines[:-1]):
            m = usage_re.match(lines[idx + 1])
            if m and any(c in ln for c in CLASS_KEYWORDS) and len(ln) <= 24:
                arch_ja, arch_cht, cls_id = normalize_archetype(ln)
                if arch_ja not in seen_usage:
                    seen_usage.add(arch_ja)
                    pct = float(m.group(1))
                    entries.append(
                        (
                            "gamewith_usage",
                            "rotation",
                            arch_ja,
                            arch_cht,
                            cls_id,
                            "",
                            min(100.0, 50.0 + pct * 2.2),
                            pct,
                            None,
                            None,
                            f"GameWith 排行使用率 {pct:.1f}%",
                            tier_url,
                            ts,
                        )
                    )

        try:
            wgp_resp = _http_get(client, wgp_url)
            wsoup = BeautifulSoup(wgp_resp.text, "html.parser")
            for tbl in wsoup.find_all("table"):
                tbl_text = tbl.get_text(" ", strip=True)
                if "使用者数" not in tbl_text or "使用率" not in tbl_text:
                    continue
                rows = tbl.find_all("tr")
                parsed_rows = []
                for tr in rows[1:]:
                    cols = [td.get_text(" ", strip=True) for td in tr.find_all(["td", "th"])]
                    if len(cols) >= 3:
                        raw_arch = cols[0]
                        cnt_m = re.search(r"(\d+)", cols[1])
                        pct_m = re.search(r"(\d+(?:\.\d+)?)", cols[2])
                        if cnt_m and pct_m:
                            parsed_rows.append((raw_arch, int(cnt_m.group(1)), float(pct_m.group(1))))
                if not parsed_rows:
                    continue
                max_cnt = max(r[1] for r in parsed_rows)
                src_name = "gamewith_wgp_day1" if max_cnt >= 10 else "gamewith_wgp_gf"
                for raw_arch, cnt, pct in parsed_rows:
                    arch_ja, arch_cht, cls_id = normalize_archetype(raw_arch)
                    entries.append(
                        (
                            src_name,
                            "tournament",
                            arch_ja,
                            arch_cht,
                            cls_id,
                            "WGP",
                            min(100.0, 55.0 + pct * 0.65),
                            pct,
                            None,
                            cnt,
                            f"WGP2026 ({'Day1' if src_name.endswith('day1') else 'Grand Finals'}) 攜帶 {cnt} 人 ({pct:.1f}%)",
                            wgp_url,
                            ts,
                        )
                    )
        except Exception:
            pass

    conn = get_conn(db_path)
    try:
        conn.execute(
            "DELETE FROM meta_entries WHERE source IN ('gamewith_tier', 'gamewith_usage', 'gamewith_wgp_day1', 'gamewith_wgp_gf')"
        )
        conn.executemany(
            """
            INSERT INTO meta_entries (
                source, format, archetype_ja, archetype_cht, class_id,
                tier, tier_score, usage_pct, rating, sample_count,
                summary, source_url, fetched_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            entries,
        )
        log_sync(conn, "gamewith", "ok", len(entries), "Tier + usage + WGP2026 bring rates")
        conn.commit()
    finally:
        conn.close()

    return {"source": "gamewith", "status": "ok", "entries": len(entries)}


def sync_game8(db_path: Path = DB_PATH) -> Dict[str, Any]:
    """Fetch Rotation Tier List & evaluation tiers from Game8 (static HTML headings & tables)."""
    init_db(db_path)
    url = str(CONFIG["sources"]["game8_tier_url"])  # type: ignore[index]
    timeout = float(CONFIG["http_timeout_sec"])
    ts = now_iso()

    entries: List[Tuple[Any, ...]] = []
    seen = set()
    rating_re = re.compile(r"★\s*(\d+(?:\.\d+)?)")
    count_re = re.compile(r"(\d+)\s*件")

    with httpx.Client(timeout=timeout) as client:
        resp = _http_get(client, url)
        soup = BeautifulSoup(resp.text, "html.parser")

        # Strategy 1: parse static Tier1 / Tier2 / Tier3 evaluation sections (h3 + table)
        section_tier_map = {
            "Tier1：": "SS",
            "Tier1:": "SS",
            "Tier2：": "S",
            "Tier2:": "S",
            "Tier3：": "A",
            "Tier3:": "A",
            "Tier4：": "B",
            "Tier4:": "B",
        }
        current_tier: Optional[str] = None
        for tag in soup.find_all(["h2", "h3", "h4", "tr"]):
            txt = tag.get_text(" ", strip=True)
            if tag.name in ("h2", "h3", "h4"):
                matched_t = None
                for prefix, tval in section_tier_map.items():
                    if prefix in txt:
                        matched_t = tval
                        break
                if matched_t:
                    current_tier = matched_t
                elif "評価基準" in txt or "関連記事" in txt:
                    current_tier = None
                continue
            if tag.name == "tr" and current_tier:
                cells = tag.find_all(["th", "td"])
                if not cells:
                    continue
                first_txt = cells[0].get_text(" ", strip=True).split("★")[0].strip()
                if (
                    3 <= len(first_txt) <= 24
                    and any(c in first_txt for c in CLASS_KEYWORDS)
                    and "デッキ" not in first_txt
                ):
                    arch_ja, arch_cht, cls_id = normalize_archetype(first_txt)
                    if arch_ja not in seen:
                        seen.add(arch_ja)
                        rm = rating_re.search(txt)
                        cm = count_re.search(txt)
                        entries.append(
                            (
                                "game8_tier",
                                "rotation",
                                arch_ja,
                                arch_cht,
                                cls_id,
                                current_tier,
                                _tier_to_score(current_tier),
                                None,
                                float(rm.group(1)) if rm else None,
                                int(cm.group(1)) if cm else None,
                                f"Game8 {current_tier} ({first_txt})",
                                url,
                                ts,
                            )
                        )

    conn = get_conn(db_path)
    try:
        conn.execute("DELETE FROM meta_entries WHERE source = 'game8_tier'")
        conn.executemany(
            """
            INSERT INTO meta_entries (
                source, format, archetype_ja, archetype_cht, class_id,
                tier, tier_score, usage_pct, rating, sample_count,
                summary, source_url, fetched_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            entries,
        )
        log_sync(conn, "game8", "ok", len(entries), "Rotation Tier SS/S/A/B")
        conn.commit()
    finally:
        conn.close()

    return {"source": "game8", "status": "ok", "entries": len(entries)}


def sync_shadowverse_wins(db_path: Path = DB_PATH) -> Dict[str, Any]:
    """Fetch recent win-streak reports from shadowverse-wins.com (連勝網)."""
    init_db(db_path)
    url = str(CONFIG["sources"]["shadowverse_wins_url"])  # type: ignore[index]
    timeout = float(CONFIG["http_timeout_sec"])
    ts = now_iso()

    streaks: List[Tuple[Any, ...]] = []
    arch_counter: Counter[str] = Counter()

    with httpx.Client(timeout=timeout) as client:
        resp = _http_get(client, url)
        soup = BeautifulSoup(resp.text, "html.parser")
        lines = [ln.strip() for ln in soup.get_text("\n", strip=True).splitlines() if ln.strip()]

        streak_re = re.compile(r"^(\d+)連勝$")
        date_re = re.compile(r"^20\d{2}/\d{2}/\d{2}")

        i = 0
        while i < len(lines):
            m = streak_re.match(lines[i])
            if m:
                streak_n = int(m.group(1))
                player = lines[i + 1] if i + 1 < len(lines) else ""
                posted_at = ""
                comment_parts: List[str] = []
                j = i + 2
                while j < min(len(lines), i + 10):
                    if lines[j] == "個別ページ" or streak_re.match(lines[j]):
                        break
                    if date_re.match(lines[j]):
                        posted_at = lines[j]
                    elif not lines[j].startswith("@") and lines[j] != player:
                        comment_parts.append(lines[j])
                    j += 1
                comment = " ".join(comment_parts)[:300]
                arch_ja, arch_cht, cls_id = normalize_archetype(comment)
                if cls_id > 0:
                    arch_counter[arch_ja] += 1
                streaks.append(
                    (
                        "shadowverse_wins",
                        streak_n,
                        player,
                        arch_ja if cls_id > 0 else "未分類",
                        arch_cht if cls_id > 0 else "未分類",
                        cls_id,
                        "",
                        posted_at,
                        comment,
                        url,
                        ts,
                    )
                )
                i = j
            else:
                i += 1

    total_classified = sum(arch_counter.values())
    agg_entries: List[Tuple[Any, ...]] = []
    if total_classified > 0:
        for arch_ja, cnt in arch_counter.most_common():
            _, arch_cht, cls_id = normalize_archetype(arch_ja)
            pct = round(cnt * 100.0 / total_classified, 1)
            agg_entries.append(
                (
                    "sv_wins_agg",
                    "rotation",
                    arch_ja,
                    arch_cht,
                    cls_id,
                    "STREAK",
                    min(95.0, 55.0 + pct * 1.5),
                    pct,
                    None,
                    cnt,
                    f"連勝網近期 {cnt}/{total_classified} 筆 ({pct:.1f}%)",
                    url,
                    ts,
                )
            )

    conn = get_conn(db_path)
    try:
        conn.execute("DELETE FROM win_streaks WHERE source = 'shadowverse_wins'")
        conn.executemany(
            """
            INSERT INTO win_streaks (
                source, streak_count, player_name, archetype_ja, archetype_cht,
                class_id, rank_info, posted_at, comment, source_url, fetched_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            streaks,
        )
        conn.execute("DELETE FROM meta_entries WHERE source = 'sv_wins_agg'")
        conn.executemany(
            """
            INSERT INTO meta_entries (
                source, format, archetype_ja, archetype_cht, class_id,
                tier, tier_score, usage_pct, rating, sample_count,
                summary, source_url, fetched_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            agg_entries,
        )
        log_sync(
            conn,
            "shadowverse_wins",
            "ok" if streaks else "js_rendered_empty",
            len(streaks),
            f"classified={total_classified}",
        )
        conn.commit()
    finally:
        conn.close()

    return {
        "source": "shadowverse_wins",
        "status": "ok" if streaks else "js_rendered_empty",
        "streaks": len(streaks),
        "classified": total_classified,
    }


def _sync_rss_articles(source_name: str, rss_url: str, db_path: Path = DB_PATH) -> Dict[str, Any]:
    init_db(db_path)
    timeout = float(CONFIG["http_timeout_sec"])
    ts = now_iso()
    articles: List[Tuple[str, str, str, str, str, str]] = []
    status = "ok"
    msg = ""

    try:
        with httpx.Client(timeout=timeout) as client:
            resp = _http_get(client, rss_url)
            root = ET.fromstring(resp.text)
            items = root.findall(".//item")
            if not items:
                items = [el for el in root.iter() if el.tag.endswith("}item") or el.tag == "item"]
            for it in items[:30]:
                def _child_text(names: Sequence[str]) -> str:
                    for ch in it:
                        tag = ch.tag.split("}")[-1]
                        if tag in names and ch.text:
                            return ch.text.strip()
                    return ""

                title = _child_text(["title"])
                link = _child_text(["link"])
                pub = _child_text(["pubDate", "date", "published"])
                desc = clean_skill_text(_child_text(["description", "summary"]))[:240]
                if title and link:
                    articles.append((source_name, title, link, pub, desc, ts))
    except Exception as exc:
        status = "degraded"
        msg = f"{type(exc).__name__}: {exc}"

    conn = get_conn(db_path)
    try:
        for row in articles:
            conn.execute(
                """
                INSERT INTO articles (source, title, url, published_at, summary, fetched_at)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(url) DO UPDATE SET
                    title=excluded.title,
                    published_at=excluded.published_at,
                    summary=excluded.summary,
                    fetched_at=excluded.fetched_at
                """,
                row,
            )
        log_sync(conn, source_name, status, len(articles), msg)
        conn.commit()
    finally:
        conn.close()

    return {"source": source_name, "status": status, "articles": len(articles), "message": msg}


def sync_svlabo(db_path: Path = DB_PATH) -> Dict[str, Any]:
    """Fetch tournament/ladder analysis articles from svlabo.jp (and optional svlabo_wb_url)."""
    rss_url = str(CONFIG["sources"]["svlabo_rss_url"])  # type: ignore[index]
    res = _sync_rss_articles("svlabo", rss_url, db_path=db_path)
    wb_url = str(CONFIG["sources"].get("svlabo_wb_url") or "")  # type: ignore[union-attr]
    if wb_url:
        wb_res = _sync_rss_articles("svlabo_wb", wb_url, db_path=db_path)
        res["svlabo_wb"] = wb_res
    return res


def sync_note(db_path: Path = DB_PATH) -> Dict[str, Any]:
    """Fetch SVWB deck guides & tournament reports from note.com hashtag RSS."""
    rss_url = str(CONFIG["sources"]["note_hashtag_rss"])  # type: ignore[index]
    return _sync_rss_articles("note", rss_url, db_path=db_path)


def sync_all(
    include_cards: bool = True,
    db_path: Path = DB_PATH,
) -> Dict[str, Any]:
    """Run all configured public data connectors cleanly without failing the whole pipeline."""
    results: Dict[str, Any] = {}
    steps: List[Tuple[str, Any]] = []
    if include_cards:
        steps.append(("official_cards", lambda: sync_official_cards(db_path=db_path)))
    steps.extend(
        [
            ("gamewith", lambda: sync_gamewith(db_path=db_path)),
            ("game8", lambda: sync_game8(db_path=db_path)),
            ("shadowverse_wins", lambda: sync_shadowverse_wins(db_path=db_path)),
            ("svlabo", lambda: sync_svlabo(db_path=db_path)),
            ("note", lambda: sync_note(db_path=db_path)),
        ]
    )
    for name, fn in steps:
        try:
            results[name] = fn()
        except Exception as exc:
            results[name] = {"source": name, "status": "error", "message": f"{type(exc).__name__}: {exc}"}
    return results

import csv
import glob
import os
import re
import yaml

# --- CONFIGURATION ---
RATHENA_ROOT = r"C:\Users\nabil\3D Objects\Rathena\Server"
DB_RE_PATH = os.path.join(RATHENA_ROOT, "db", "re")
NPC_PRERE_MOBS = os.path.join(RATHENA_ROOT, "npc", "pre-re", "mobs")
NPC_RE_MOBS = os.path.join(RATHENA_ROOT, "npc", "re", "mobs")
INPUT_CSV = os.path.join(RATHENA_ROOT, "pyscripts", "webscrap", "input", "ocp_equip_deduped.csv")
BATCH_OUT_DIR = os.path.join(RATHENA_ROOT, "pyscripts", "webscrap", "gemini_batches")
REF_CSV = os.path.join(BATCH_OUT_DIR, "dungeon_mvp_db_reference.csv")
BATCH_SIZE = 70

# Bio3 MVP IDs to strictly exclude
EXCLUDED_MVP_IDS = {1640, 1641, 1642, 1643, 1644, 1645, 1646, 1647, 1648, 1649, 1650, 1651}

# Only map Dungeon Name -> (Entrance Map, All Floor Maps) — MVPs & drops are auto-discovered from DB!
DUNGEONS = [
    ("Prontera Culvert",      "prt_sewb1",  ["prt_sewb1", "prt_sewb2", "prt_sewb3", "prt_sewb4"]),
    ("Payon Cave",            "pay_dun00",  ["pay_dun00", "pay_dun01", "pay_dun02", "pay_dun03", "pay_dun04"]),
    ("Ant Hell",              "anthell01",  ["anthell01", "anthell02"]),
    ("Orc Dungeon",           "orcsdun01",  ["orcsdun01", "orcsdun02"]),
    ("Byalan Island",         "iz_dun00",   ["iz_dun00", "iz_dun01", "iz_dun02", "iz_dun03", "iz_dun04", "iz_dun05"]),
    ("Sunken Ship",           "treasure01", ["treasure01", "treasure02"]),
    ("Pyramid",               "moc_pryd01", ["moc_pryd01", "moc_pryd02", "moc_pryd03", "moc_pryd04", "moc_pryd05", "moc_pryd06"]),
    ("Sphinx",                "in_sphinx1", ["in_sphinx1", "in_sphinx2", "in_sphinx3", "in_sphinx4", "in_sphinx5"]),
    ("Toy Factory",           "xmas_dun01", ["xmas_dun01", "xmas_dun02"]),
    ("Mjolnir Dead Pit",      "mjo_dun01",  ["mjo_dun01", "mjo_dun02", "mjo_dun03"]),
    ("Einbroch Mine Dungeon", "ein_dun01",  ["ein_dun01", "ein_dun02"]),
    ("Clock Tower",           "c_tower1",   ["c_tower1", "c_tower2", "c_tower3", "c_tower4", "alde_dun01", "alde_dun02", "alde_dun03", "alde_dun04"]),
    ("Geffen Dungeon",        "gef_dun00",  ["gef_dun00", "gef_dun01", "gef_dun02", "gef_dun03", "gefenia01", "gefenia02", "gefenia03", "gefenia04"]),
    ("Glast Heim",            "gl_chyard",  ["gl_chyard", "gl_cas01", "gl_cas02", "gl_knt01", "gl_knt02", "gl_prison", "gl_prison1", "gl_sew01", "gl_sew02", "gl_sew03", "gl_sew04"]),
    ("Magma Dungeon",         "mag_dun01",  ["mag_dun01", "mag_dun02"]),
    ("Juperos Ruins",         "juperos_01", ["juperos_01", "juperos_02", "jupe_core"]),
    ("Kiel Robot Factory",    "kh_dun01",   ["kh_dun01", "kh_dun02"]),
    ("Rachel Sanctuary",      "ra_san01",   ["ra_san01", "ra_san02", "ra_san03", "ra_san04", "ra_san05"]),
    ("Odin Temple",           "odin_tem01", ["odin_tem01", "odin_tem02", "odin_tem03"]),
    ("Abyss Lake Dungeon",    "abyss_01",   ["abyss_01", "abyss_02", "abyss_03"]),
    ("Thanatos Tower",        "tha_t01",    ["tha_t01", "tha_t02", "tha_t03", "tha_t04", "tha_t05", "tha_t06", "tha_t07", "tha_t08", "tha_t09", "tha_t10", "tha_t11", "tha_t12"]),
    ("Nidhoggur's Dungeon",   "nyd_dun01",  ["nyd_dun01", "nyd_dun02"]),
    ("Scaraba Hall",          "dic_dun01",  ["dic_dun01", "dic_dun02"]),
    ("Nameless Island Abbey", "abbey01",    ["abbey01", "abbey02", "abbey03"]),
    ("Thor Volcano",          "thor_v01",   ["thor_v01", "thor_v02", "thor_v03"]),
    ("Bio Laboratory",        "lhz_dun01",  ["lhz_dun01", "lhz_dun02", "lhz_dun03"]),
]


def load_item_db(db_re_path):
    """Loads AegisName -> {id, aegis, name, type} from item_db YAML files."""
    items = {}
    for fname in ["item_db_etc.yml", "item_db_usable.yml", "item_db_equip.yml"]:
        fpath = os.path.join(db_re_path, fname)
        if not os.path.exists(fpath):
            continue
        with open(fpath, "r", encoding="utf-8") as f:
            data = yaml.safe_load(f) or {}
            for entry in data.get("Body", []):
                aegis = entry.get("AegisName")
                if aegis:
                    items[aegis] = {
                        "id": int(entry.get("Id", 0)),
                        "aegis": aegis,
                        "name": entry.get("Name", aegis),
                        "type": entry.get("Type", ""),
                    }
    return items


def load_mob_db(db_re_path):
    """Loads MobID -> full mob dict (with Id, AegisName, Name, Level, Modes, Drops, MvpDrops)."""
    mobs = {}
    for path in [
        os.path.join(db_re_path, "mob_db.yml"),
        # os.path.join(os.path.dirname(db_re_path), "import", "mob_db.yml"),
    ]:
        if not os.path.exists(path):
            continue
        with open(path, "r", encoding="utf-8") as f:
            data = yaml.safe_load(f) or {}
            for mob in data.get("Body", []):
                mid = mob.get("Id")
                if mid:
                    mobs[int(mid)] = mob
    return mobs


def scan_spawn_directory(folder_path):
    """Parses all spawn scripts -> (map_to_mobs, mob_to_maps)."""
    map_to_mobs = {}
    mob_to_maps = {}

    spawn_re = re.compile(
        r"^([a-zA-Z0-9_@]+),\d+,\d+(?:,\d+,\d+)?\s+(?:boss_)?monster\s+[^\t]+\t(\d+),",
        re.MULTILINE,
    )

    if not os.path.exists(folder_path):
        return map_to_mobs, mob_to_maps

    for txt_file in glob.glob(os.path.join(folder_path, "**", "*.txt"), recursive=True):
        with open(txt_file, "r", encoding="utf-8", errors="ignore") as f:
            content = f.read()
        for m in spawn_re.finditer(content):
            map_name = m.group(1).lower()
            mob_id = int(m.group(2))
            map_to_mobs.setdefault(map_name, set()).add(mob_id)
            mob_to_maps.setdefault(mob_id, set()).add(map_name)

    return map_to_mobs, mob_to_maps


def format_item_ref(aegis, items_db):
    """Formats an item strictly as `Name [ID:1234 / Aegis_Name]`."""
    info = items_db.get(aegis)
    if not info:
        return aegis
    return f"{info['name']} [ID:{info['id']} / {info['aegis']}]"


def format_mob_ref(mob):
    """Formats a mob strictly as `Name [ID:1234 / AEGIS_NAME]`."""
    return f"{mob.get('Name')} [ID:{mob.get('Id')} / {mob.get('AegisName')}]"


def analyze_dungeon(d_name, floor_maps, pre_map_mobs, re_map_mobs, pre_mob_maps, re_mob_maps, mobs, items):
    """Discovers normal mobs, material drops, average dungeon level, and native/nearest MVPs."""
    mob_ids = set()
    source_used = "pre-re"

    for mp in floor_maps:
        if mp.lower() in pre_map_mobs:
            mob_ids.update(pre_map_mobs[mp.lower()])

    # Also merge Renewal spawns if pre-re had no spawns for this dungeon (e.g., Scaraba, Nidhoggur)
    if not mob_ids:
        source_used = "re-fallback"
        for mp in floor_maps:
            if mp.lower() in re_map_mobs:
                mob_ids.update(re_map_mobs[mp.lower()])

    normal_mobs = []
    native_mvps = []
    drop_scores = {}  # aegis -> (max_rate, mob_ref)
    levels = []

    for mid in sorted(mob_ids):
        if mid in EXCLUDED_MVP_IDS:
            continue
        mob = mobs.get(mid)
        if not mob:
            continue

        modes = mob.get("Modes") or {}
        is_mvp = bool(modes.get("Mvp"))
        is_boss = mob.get("Class") == "Boss"

        if is_mvp:
            native_mvps.append(mob)
            continue
        if is_boss:
            continue

        levels.append(int(mob.get("Level", 1)))
        normal_mobs.append(mob)

        for drop in mob.get("Drops") or []:
            aegis = drop.get("Item")
            rate = drop.get("Rate", 0)
            info = items.get(aegis)
            if not info or info["type"] != "Etc":
                continue
            if rate >= 300:  # >= 3% drop rate
                prev_rate = drop_scores.get(aegis, (0, ""))[0]
                if rate > prev_rate:
                    drop_scores[aegis] = (rate, format_mob_ref(mob))

    avg_level = int(sum(levels) / len(levels)) if levels else 50

    # If dungeon has no native MVP in spawn scripts, find closest level-matched Pre-Renewal MVP (Id < 2000)
    mvp_match_type = "Native"
    if not native_mvps:
        mvp_match_type = "Nearest-Level Fallback"
        candidate_mvps = [
            m for mid, m in mobs.items()
            if mid < 2000
            and mid not in EXCLUDED_MVP_IDS
            and (m.get("Modes") or {}).get("Mvp")
            and (mid in pre_mob_maps or mid in re_mob_maps)
        ]
        candidate_mvps.sort(key=lambda m: abs(int(m.get("Level", 50)) - avg_level))
        if candidate_mvps:
            native_mvps.append(candidate_mvps[0])

    # Format MVP info with ID, AegisName, spawn maps, and drops (with Item ID & AegisName)
    mvp_summaries = []
    for mvp in native_mvps:
        mid = int(mvp["Id"])
        spawns = sorted(pre_mob_maps.get(mid, [])) or sorted(re_mob_maps.get(mid, []))
        spawn_str = ", ".join(spawns) if spawns else "Custom/Instance"

        mvp_drops = []
        for d in (mvp.get("MvpDrops") or []) + (mvp.get("Drops") or []):
            aegis = d.get("Item")
            rate = d.get("Rate", 0)
            info = items.get(aegis)
            if info and info["type"] in ("Etc", "Usable") and aegis not in [x[0] for x in mvp_drops]:
                mvp_drops.append((aegis, f"{format_item_ref(aegis, items)} ({rate/100:.1f}%)"))

        drops_str = "; ".join(x[1] for x in mvp_drops[:4])
        mvp_summaries.append(f"{format_mob_ref(mvp)} @ [{spawn_str}] | Drops: {drops_str}")

    # Top normal mob Etc materials
    sorted_drops = sorted(drop_scores.items(), key=lambda x: x[1][0], reverse=True)
    top_mats_detailed = [
        f"{format_item_ref(aegis, items)} ({rate/100:.1f}% from {mref})"
        for aegis, (rate, mref) in sorted_drops[:6]
    ]
    top_mats_compact = [format_item_ref(aegis, items) for aegis, _ in sorted_drops[:4]]
    normal_mob_refs = [format_mob_ref(m) for m in normal_mobs[:8]]

    return {
        "source_used": source_used,
        "avg_level": avg_level,
        "normal_mobs": normal_mob_refs,
        "top_mats_detailed": top_mats_detailed,
        "top_mats_compact": top_mats_compact,
        "mvp_match_type": mvp_match_type,
        "mvp_summaries": mvp_summaries,
    }


def build_prompt_header(dungeon_lines):
    dungeon_table_str = "\n".join(dungeon_lines)
    return f"""Classify every Ragnarok Online Renewal equipment item below into a power tier and thematic dungeon for a solo-progression barter system.

### TIER RULES (Max Tier is S):
- C: Starter/early gear, minor flat stats, niche effects (>5% drop rate).
- B: Solid mid-game gear, moderate single-skill or elemental boosts (2.73% - 5% drop rate).
- A: Strong build-enabler, multi-refine scaling, good ACD/VCT/damage modifiers (1.01% - 2.73% drop rate).
- S: Endgame chase gear (0.34% and top 1.01% items with massive skill multipliers, ignore DEF/MDEF, all-stat scaling, or transcendent power). Tier S items require 5x MVP drops from the dungeon's paired MVP.

### ALLOWED DUNGEONS (Ordered Low to High Level — use exact Dungeon Name in output):
{dungeon_table_str}

### MATCHING & PACING RULES:
1. Match each item's lore, element, race bonus, or class flavor to the most fitting dungeon from the table above.
2. Enforce level progression pacing:
   - Tier C items MUST go to dungeons #1–#8 (Prontera Culvert through Sphinx).
   - Tier B items MUST go to dungeons #5–#14 (Byalan Island through Glast Heim).
   - Tier A items MUST go to dungeons #12–#21 (Clock Tower through Thanatos Tower).
   - Tier S items MUST go to dungeons #14–#26 (Glast Heim through Bio Laboratory).

### OUTPUT FORMAT:
Output ONLY a raw CSV code block with these exact 3 columns and NO extra commentary:
item_id,tier,assigned_dungeon

### ITEMS TO CLASSIFY:
"""


def clean_text(text: str, max_len: int = 450) -> str:
    if not text:
        return ""
    text = re.sub(r"_{5,}", " // ", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text[:max_len]


def main():
    os.makedirs(BATCH_OUT_DIR, exist_ok=True)

    print("Loading item_db and mob_db...")
    items = load_item_db(DB_RE_PATH)
    mobs = load_mob_db(DB_RE_PATH)

    print("Scanning npc/pre-re/mobs (and npc/re/mobs fallback)...")
    pre_map_mobs, pre_mob_maps = scan_spawn_directory(NPC_PRERE_MOBS)
    re_map_mobs, re_mob_maps = scan_spawn_directory(NPC_RE_MOBS)

    dungeon_lines = []
    ref_rows = []

    for idx, (d_name, ent_map, floor_maps) in enumerate(DUNGEONS, 1):
        info = analyze_dungeon(
            d_name, floor_maps, pre_map_mobs, re_map_mobs, pre_mob_maps, re_mob_maps, mobs, items
        )

        mats_str = ", ".join(info["top_mats_compact"]) or "Jellopy [ID:909 / Jellopy]"
        mvp_str = " // ".join(info["mvp_summaries"])

        dungeon_lines.append(
            f"{idx}. {d_name} (Entrance: {ent_map}, AvgLv: {info['avg_level']}) | "
            f"Mats: [{mats_str}] | MVP ({info['mvp_match_type']}): {mvp_str}"
        )

        ref_rows.append({
            "rank": idx,
            "dungeon_name": d_name,
            "spawn_source": info["source_used"],
            "avg_mob_level": info["avg_level"],
            "db_entrance_map": ent_map,
            "db_all_maps": ", ".join(floor_maps),
            "normal_mobs_with_id_aegis": " | ".join(info["normal_mobs"]),
            "top_etc_materials_with_id_aegis": " | ".join(info["top_mats_detailed"]),
            "mvp_match_type": info["mvp_match_type"],
            "mvp_details_with_id_aegis": mvp_str,
        })

    with open(REF_CSV, "w", newline="", encoding="utf-8-sig") as rf:
        writer = csv.DictWriter(rf, fieldnames=list(ref_rows[0].keys()))
        writer.writeheader()
        writer.writerows(ref_rows)
    print(f"Saved full DB dungeon + mob + MVP audit table to:\n  {REF_CSV}")

    prompt_header = build_prompt_header(dungeon_lines)

    with open(INPUT_CSV, "r", encoding="utf-8-sig") as f:
        rows = list(csv.DictReader(f))

    total_batches = (len(rows) + BATCH_SIZE - 1) // BATCH_SIZE
    print(f"Loaded {len(rows)} items -> creating {total_batches} batch files in {BATCH_OUT_DIR}...")

    for b_idx in range(total_batches):
        chunk = rows[b_idx * BATCH_SIZE : (b_idx + 1) * BATCH_SIZE]
        out_path = os.path.join(BATCH_OUT_DIR, f"batch_{b_idx + 1}.txt")

        with open(out_path, "w", encoding="utf-8") as out:
            out.write(prompt_header)
            for r in chunk:
                desc = clean_text(r.get("description", ""), max_len=450)
                script = clean_text(r.get("script", ""), max_len=350)
                out.write(
                    f"- Item: {r.get('item_name')} [ID:{r.get('item_id')} / {r.get('aegis_name')}] | "
                    f"Slot: {r.get('category')} | Rate: {r.get('droprate_pct')} | Date: {r.get('date_added')}\n"
                    f"  Desc: {desc}\n"
                    f"  Script: {script}\n"
                )

        print(f"  Created batch_{b_idx + 1}.txt ({len(chunk)} items)")


if __name__ == "__main__":
    main()
import csv
import hashlib
import os
import re
import time
from pathlib import Path
from typing import Literal

import ollama
import yaml
from pydantic import BaseModel, Field

SCRIPT_DIR = Path(__file__).resolve().parent
REPO_DIR = SCRIPT_DIR.parent
INPUT_CSV = SCRIPT_DIR / "smro_locked_only.csv"
OUTPUT_CSV = SCRIPT_DIR / "smro_curated_gear.csv"

# Data Source Paths
MAP_LEVELS_PATH = Path(r"C:\Users\nabil\3D Objects\Rathena\Server\pyscripts\map_levels.txt")
TOWN_LEVELS_PATH = Path(r"C:\Users\nabil\3D Objects\Rathena\Server\pyscripts\town_levels.txt")
MOB_DB_PATH = Path(r"C:\Users\nabil\3D Objects\Rathena\Server\db\re\mob_db.yml")
ITEM_DB_PATHS = (
    REPO_DIR / "db" / "re" / "item_db_equip.yml",
    REPO_DIR / "db" / "re" / "item_db_etc.yml",
    REPO_DIR / "db" / "re" / "item_db_usable.yml",
    REPO_DIR / "db" / "import" / "item_db.yml",
)

MODEL_NAME = "qwen2.5-coder:7b"  # Safer transient power draw on RX 6700 XT than larger models
SLEEP_BETWEEN_CALLS = 0.15  # Brief breather to avoid sustained GPU power spikes


# ---------------------------------------------------------------------------
# 1. Strict Pydantic Schema for Structured Output
# ---------------------------------------------------------------------------
class GearClassification(BaseModel):
    tier: Literal[
        "Tier_1_Early",
        "Tier_2_Mid",
        "Tier_3_Endgame",
        "Tier_4_OP_Quarantine",
        "crap",
    ] = Field(description="Power & progression tier based on non-zero stats and Script.")
    archetype: Literal[
        "Physical_Melee",
        "Physical_Ranged",
        "Magic_Caster",
        "Tank_Support_Heal",
        "ASPD_Crit_AutoCast",
        "General_Utility_Drop",
        "Cosmetic",
    ] = Field(description="Primary combat role benefited by the Script and stats.")
    lore_theme: Literal[
        "Prontera_Capital",
        "Geffen_Magic_City",
        "Payon_Mountain_Village",
        "Morocc_Desert_City",
        "Alberta_Izlude_Port",
        "Al_De_Baran_Clock_City",
        "Juno_Sky_Capital",
        "Lighthalzen_Corporate_City",
        "Einbroch_Verus_Industrial",
        "Rachel_Veins_Holy_City",
        "Hugel_Abyss_Town",
        "Glast_Heim_Ruined_Capital",
        "Niflheim_City_Of_Dead",
        "Eclage_Mora_Bifrost",
        "Malaya_Malangdo_Overseas",
    ] = Field(
        description=(
            "RO city/region theme based on item name, class fantasy, or dungeon origin. "
            "NEVER choose Niflheim_City_Of_Dead just because the wiki mentions the Niflheim server."
        )
    )
    acquisition_channel: Literal[
        "box_random",
        "drops_mob",
        "drops_boss_rank_c",
        "drops_boss_rank_a",
        "drops_mvp_rank_c",
        "drops_mvp_rank_a",
        "drops_map",
        "barter_town",
        "zeny_shop",
    ] = Field(description="How Shining Moon Wiki context indicates this gear is obtained.")
    server_branch_hint: Literal["Both_Or_General"] = Field(
        description="Whether Wiki context mentions Helheim, Niflheim server, or general content."
    )
    reason: str = Field(description="One concise sentence (<20 words) explaining tier and city theme.")


SYSTEM_PROMPT = """You are a senior Ragnarok Online (rAthena Renewal) game balance designer curating Shining Moon RO equipment.

CRITICAL DISAMBIGUATION RULE FOR `lore_theme`:
- On Shining Moon RO, "Niflheim" is the name of the jRO/custom game server! If `Wiki_Pages` or `Sections` says "Niflheim" (meaning server availability), DO NOT classify `lore_theme` as `Niflheim_City_Of_Dead`.
- ONLY use `Niflheim_City_Of_Dead` if the item is specifically tied to Ghost Palace, Infinite Space, Otherworldly Prisoner/Reform, or explicit undead/soul/reaper lore.
- If an item is a general class item, Kachua/OCP box item, or has no specific dungeon tie, classify `lore_theme` by the item's **name, visual aesthetic, or class fantasy**, or default to `Prontera_Capital` (for knight/crusader/general royal gear) or `Alberta_Izlude_Port` (for Kachua/Overseas Care Package/cash voucher/merchant/seafaring gear). When in doubt, distribute across city themes based on the item's name and aesthetic.

TIER RULES:
- Ignore `0` values in `ATK`, `MATK`, `DEF`, or `EquipLv`—judge from `Script` and `EquipScript`.
- `Tier_1_Early`: leveling/Eden gear; non-zero EquipLv 1-99, ATK/MATK <130, DEF <45, basic flat stats.
- `Tier_2_Mid`: Ep 14-16; non-zero EquipLv 100-149, ATK/MATK 130-195, DEF 45-100, moderate % bonuses.
- `Tier_3_Endgame`: Ep 17+/Bio5/EDDA/Illusion/Thanatos/Varmundt; non-zero EquipLv 150+, ATK/MATK >195, DEF >100, strong % multipliers or skill modifiers.
- `Tier_4_OP_Quarantine`: extreme jRO/custom power creep (>30% all-race/size/element damage, massive cooldown cuts).
- `crap`: any Shadow Equipment, Costume headgear with no combat stats/script, or useless novelty/filler items.

ACQUISITION CHANNEL GUIDE:
- `box_random`: Kachua, OCP, costume boxes, gacha, vouchers, or random equipment boxes.
- `drops_mob`: Standard field/dungeon monster drops.
- `drops_boss_rank_c` / `drops_boss_rank_a`: Mini-boss / non-MVP Boss protocol monster drops (`rank_c` for early/low-mid/crap gear, `rank_a` for mid-high/endgame gear).
- `drops_mvp_rank_c` / `drops_mvp_rank_a`: MVP boss drops (`rank_c` for early/low-mid/crap gear, `rank_a` for mid-high/endgame gear).
- `drops_map`: Map-wide / regional drop pools.
- `barter_town`: Token/material exchange, instance shops, or crafting NPCs in towns.
- `zeny_shop`: Direct Zeny purchase from town armor/weapon dealers or field vendors.
- Keep evidence-based sources when the Wiki clearly identifies them. Separately, the curation pass intentionally assigns about 25% of eligible non-crap regular drop/barter gear to `zeny_shop`, sampled across progression tiers; this is a balancing choice, not a claim that the Wiki documents a vendor.
- Do not reclassify explicit random-box, boss, or MVP sources as Zeny shops.

CITY THEME GUIDE:
- `Prontera_Capital`: Default fallback for general/royal/chivalry/Novice/Swordman/Acolyte gear, Eden, Paradise Market, Banquet, Tomb of Remorse, Sealed Shrine, Hidden/Water Garden.
- `Alberta_Izlude_Port`: Overseas Care Package (OCP), Kachua, Cash Voucher, Flush Weapons, Constellation Tower, Illusion of Abyss/Under Water, Sunken Ship, Turtle Island, Pirate/Sailor/Merchant themes.
- `Geffen_Magic_City`: Wizard/Sage/Arcane/Elemental/Staff/Grimoire themes, Magic Tournament, Night Arena, Sarah & Fenrir, Orc Memory, Illusion of Vampire.
- `Payon_Mountain_Village`: Archer/Hunter/Ninja/Taekwon/Soul Linker/Eastern/Dragon-Tiger/Fox/Moonlight themes, Illusion of Moonlight/Luanda, Amatsu, Kunlun, Louyang.
- `Morocc_Desert_City`: Thief/Assassin/Guillotine Cross/Shadow Chaser/Desert/Demon/Shadow themes, Demon God, Devil's Tower, Morse's Cave, Faceworm, Sara's Memory, Muqaddas.
- `Al_De_Baran_Clock_City`: Alchemist/Genetic/Clock/Time/Toy/Doll/Candy themes, Clock Tower, Lutie, Horror Toy Factory.
- `Juno_Sky_Capital`: Varmundt's Biosphere, Illusion OS, Sage Mansion, Monster Hunter, Fortessa, Frank's Headgear, Nurah, Angel/Valkyrie/Sky themes.
- `Lighthalzen_Corporate_City`: Biolabs, Nightmare Biolabs, Edda Biolab, Wolfchev's Lab, Bio5/Rekenber Corp.
- `Einbroch_Verus_Industrial`: Mechanic/Gunslinger/Rebellion/Mecha/Robot/Steampunk/Cyber themes, Charleston Crisis, Last Room, Central/Werner Lab, Illusion of Teddy Bear.
- `Rachel_Veins_Holy_City`: Archbishop/Priest/Monk/Sura/Holy/Papal/Fire themes, Terra Gloria, Thor Volcano, Illusion of Twins.
- `Hugel_Abyss_Town`: Dragon Knight/Rune Knight/Abyss/Ancient Hero Weapons, Monster Race, Abyss Lake, Odin Temple, Thanatos Tower.
- `Glast_Heim_Ruined_Capital`: Old Glast Heim, EDDA Fall of Glast Heim, Temporal Boots/Circlets, Cursed/Royal Knighthood.
- `Niflheim_City_Of_Dead`: Ghost Palace, Infinite Space, Otherworldly Prisoner/Reform, literal Undead/Skull/Reaper/Soul themes ONLY.
- `Eclage_Mora_Bifrost`: Mora Shop, Nidhoggur's Nest, Bifrost, Fairy/Laphine/Sapha/World Tree themes.
- `Malaya_Malangdo_Overseas`: Doram/Cat/Sea-monster themes, Bakonawa, Bangungot, Buwaya, Malangdo Culvert, Octopus Cave."""


# ---------------------------------------------------------------------------
# 2. Reference Data Loaders (mob_db.yml, map_levels.txt, town_levels.txt)
# ---------------------------------------------------------------------------
def load_item_aegis_names(paths: tuple[Path, ...]) -> dict[str, str]:
    aegis_names = {}
    for path in paths:
        if not path.exists():
            continue

        with open(path, "r", encoding="utf-8") as f:
            data = yaml.safe_load(f) or {}

        for item in data.get("Body") or []:
            item_id = item.get("Id")
            aegis_name = item.get("AegisName")
            if item_id is not None and aegis_name:
                aegis_names[str(item_id)] = str(aegis_name)

    print(f"Loaded {len(aegis_names)} item AegisNames from rAthena item databases.")
    return aegis_names


def _ensure_aegis_name(row: dict, aegis_names: dict[str, str]) -> bool:
    if str(row.get("AegisName") or "").strip():
        return False

    aegis_name = aegis_names.get(str(row.get("Item_ID") or "").strip(), "")
    row["AegisName"] = aegis_name
    return bool(aegis_name)


def _headers_with_aegis_name(fieldnames: list[str]) -> list[str]:
    headers = [name for name in fieldnames if name != "AegisName"]
    insert_at = headers.index("Item_ID") + 1 if "Item_ID" in headers else 0
    headers.insert(insert_at, "AegisName")
    return headers


def load_mob_db(path: Path) -> dict[str, list[dict]]:
    pools: dict[str, list[dict]] = {
        "normal": [],
        "boss_rank_c": [],
        "boss_rank_a": [],
        "mvp_rank_c": [],
        "mvp_rank_a": [],
    }
    if not path.exists():
        print(f"Warning: {path} not found. Mob pools will be empty.")
        return pools

    with open(path, "r", encoding="utf-8") as f:
        data = yaml.safe_load(f) or {}

    for mob in data.get("Body", []):
        mob_id = int(mob.get("Id", 0))
        level = int(mob.get("Level", 1))
        if mob_id <= 0 or mob_id >= 2000 or level > 99:
            continue

        modes = mob.get("Modes") or {}
        mob_class = str(mob.get("Class", "")).strip().lower()
        mvp_exp = int(mob.get("MvpExp", 0))

        is_mvp = bool(modes.get("Mvp")) or mvp_exp > 0
        is_boss = (mob_class == "boss" or bool(modes.get("Boss"))) and not is_mvp

        entry = {
            "id": mob_id,
            "aegis": mob.get("AegisName", ""),
            "name": mob.get("Name", ""),
            "level": level,
        }

        if is_mvp:
            key = "mvp_rank_c" if level < 80 else "mvp_rank_a"
            pools[key].append(entry)
        elif is_boss:
            key = "boss_rank_c" if level < 50 else "boss_rank_a"
            pools[key].append(entry)
        else:
            pools["normal"].append(entry)

    for key in pools:
        pools[key].sort(key=lambda m: (m["level"], m["id"]))

    print(
        f"Loaded mob_db.yml (<2500, Lv<=99): "
        f"{len(pools['normal'])} normal, "
        f"{len(pools['boss_rank_c'])} boss_c, {len(pools['boss_rank_a'])} boss_a, "
        f"{len(pools['mvp_rank_c'])} mvp_c, {len(pools['mvp_rank_a'])} mvp_a."
    )
    return pools


def load_map_levels(path: Path) -> list[dict]:
    maps = []
    if not path.exists():
        print(f"Warning: {path} not found. Map pool will be empty.")
        return maps

    pattern = re.compile(
        r"^([a-z0-9_]+(?:\s*[–-]\s*[a-z0-9_]+)?)\s*[—–-]\s*(.+?)\s*\(Lv\s*(\d+)\s*[–-]\s*(\d+)\)",
        re.IGNORECASE,
    )

    with open(path, "r", encoding="utf-8") as f:
        for raw_line in f:
            line = raw_line.strip()
            m = pattern.match(line)
            if not m:
                continue
            raw_code, desc, min_lv, max_lv = m.groups()
            codes = [c.strip() for c in re.split(r"\s*[–-]\s*", raw_code) if c.strip()]
            for code in codes:
                maps.append(
                    {
                        "code": code,
                        "name": desc.strip(),
                        "min_lv": int(min_lv),
                        "max_lv": int(max_lv),
                    }
                )

    print(f"Loaded {len(maps)} maps from {path.name}.")
    return maps


def load_town_levels(path: Path) -> list[dict]:
    towns = []
    if not path.exists():
        print(f"Warning: {path} not found. Town pool will be empty.")
        return towns

    pattern = re.compile(
        r"^([a-z0-9_]+)\s*[—–-]\s*(.+?)\s*\(Lv\s*(\d+)\s*[–-]\s*(\d+)\)\s*\|\s*Theme:\s*(\S+)",
        re.IGNORECASE,
    )

    with open(path, "r", encoding="utf-8") as f:
        for raw_line in f:
            line = raw_line.strip()
            m = pattern.match(line)
            if not m:
                continue
            code, name, min_lv, max_lv, theme = m.groups()
            towns.append(
                {
                    "code": code.strip(),
                    "name": name.strip(),
                    "min_lv": int(min_lv),
                    "max_lv": int(max_lv),
                    "theme": theme.strip(),
                }
            )

    print(f"Loaded {len(towns)} towns from {path.name}.")
    return towns


# ---------------------------------------------------------------------------
# 3. Deterministic Source Resolution (Even Distribution by Item_ID)
# ---------------------------------------------------------------------------
def _deterministic_pick(pool: list, seed_key: str):
    if not pool:
        return None
    digest = hashlib.sha256(seed_key.encode("utf-8")).hexdigest()
    idx = int(digest, 16) % len(pool)
    return pool[idx]


def _tier_level_bounds(tier: str) -> tuple[int, int]:
    """Maps item power tier to a target Lv 1–99 progression band."""
    return {
        "Tier_1_Early": (1, 45),
        "Tier_2_Mid": (46, 75),
        "Tier_3_Endgame": (76, 99),
        "Tier_4_OP_Quarantine": (85, 99),
        "crap": (1, 35),
    }.get(tier, (1, 99))


def _tier_cost_label(tier: str) -> str:
    """Maps item tier to town barter/shop crafting expense."""
    return {
        "Tier_1_Early": "cheap",
        "Tier_2_Mid": "normal",
        "Tier_3_Endgame": "expensive",
        "Tier_4_OP_Quarantine": "expensive",
        "crap": "cheap",
    }.get(tier, "normal")


def _box_tier_label(tier: str) -> str:
    """Maps item tier to random box tier (box_tier_c = early/crap, box_tier_b = mid, box_tier_a = endgame)."""
    return {
        "Tier_1_Early": "box_tier_c",
        "Tier_2_Mid": "box_tier_b",
        "Tier_3_Endgame": "box_tier_a",
        "Tier_4_OP_Quarantine": "box_tier_a",
        "crap": "box_tier_c",
    }.get(tier, "box_tier_b")


def resolve_acquisition_source(
    item_id: str,
    tier: str,
    lore_theme: str,
    channel: str,
    mob_pools: dict[str, list[dict]],
    maps: list[dict],
    towns: list[dict],
) -> str:
    min_lv, max_lv = _tier_level_bounds(tier)
    seed = f"{item_id}:{channel}:{tier}:{lore_theme}"

    # 1. Random Boxes
    if channel == "box_random":
        return _box_tier_label(tier)

    # 2. Normal Mob Drops
    if channel == "drops_mob":
        candidates = [m for m in mob_pools["normal"] if min_lv <= m["level"] <= max_lv]
        if not candidates:
            candidates = mob_pools["normal"]
        picked = _deterministic_pick(candidates, seed)
        return (
            f"{picked['name']} (AegisName: {picked.get('aegis') or 'Unknown'}, "
            f"ID:{picked['id']}, Lv {picked['level']})"
            if picked
            else "unknown_mob"
        )

    # 3. Boss & MVP Drops
    mob_channel_map = {
        "drops_boss_rank_c": "boss_rank_c",
        "drops_boss_rank_a": "boss_rank_a",
        "drops_mvp_rank_c": "mvp_rank_c",
        "drops_mvp_rank_a": "mvp_rank_a",
    }
    if channel in mob_channel_map:
        pool_key = mob_channel_map[channel]
        pool = mob_pools[pool_key]
        candidates = [m for m in pool if min_lv <= m["level"] <= max_lv] or pool
        picked = _deterministic_pick(candidates, seed)
        return (
            f"{picked['name']} (AegisName: {picked.get('aegis') or 'Unknown'}, "
            f"ID:{picked['id']}, Lv {picked['level']})"
            if picked
            else f"unknown_{pool_key}"
        )

    # 4. Map Drops
    if channel == "drops_map":
        candidates = [
            mp for mp in maps if mp["max_lv"] >= min_lv and mp["min_lv"] <= max_lv
        ] or maps
        picked = _deterministic_pick(candidates, seed)
        return (
            f"{picked['code']} ({picked['name']}, Lv {picked['min_lv']}-{picked['max_lv']})"
            if picked
            else "unknown_map"
        )

    # 5. Zeny shops are split between tier-matched fields and towns.
    if channel == "zeny_shop":
        cost = _tier_cost_label(tier)
        location_seed = hashlib.sha256(
            f"{item_id}:zeny_location:{tier}".encode("utf-8")
        ).digest()
        if location_seed[0] % 2 == 0:
            candidates = [
                mp for mp in maps if mp["max_lv"] >= min_lv and mp["min_lv"] <= max_lv
            ] or maps
            picked = _deterministic_pick(candidates, seed)
            if picked:
                return (
                    f"{picked['code']} ({picked['name']}, "
                    f"Lv {picked['min_lv']}-{picked['max_lv']}, cost: {cost})"
                )

    # 6. Town Barter & Zeny Shop
    if channel in ("barter_town", "zeny_shop"):
        cost = _tier_cost_label(tier)
        theme_towns = [t for t in towns if t["theme"] == lore_theme]
        leveled_theme_towns = [
            t for t in theme_towns if t["max_lv"] >= min_lv and t["min_lv"] <= max_lv
        ]
        candidates = (
            leveled_theme_towns
            or theme_towns
            or [t for t in towns if t["max_lv"] >= min_lv and t["min_lv"] <= max_lv]
            or towns
        )
        picked = _deterministic_pick(candidates, seed)
        if picked:
            return f"{picked['code']} ({picked['name']}, cost: {cost})"
        return f"prontera (Prontera, cost: {cost})"

    return "unknown_source"


def _should_assign_zeny_shop(item_id: str, tier: str, channel: str) -> bool:
    if tier == "crap" or channel not in ("drops_mob", "drops_map", "barter_town"):
        return False

    digest = hashlib.sha256(
        f"{item_id}:{tier}:zeny_shop_sample".encode("utf-8")
    ).digest()
    return digest[0] < 64


def _update_existing_zeny_sources(
    rows: list[dict],
    mob_pools: dict[str, list[dict]],
    maps: list[dict],
    towns: list[dict],
) -> int:
    updated = 0
    for row in rows:
        item_id = row.get("Item_ID", "")
        tier = row.get("AI_Tier", "")
        channel = row.get("AI_acquisition_detail", "")
        if not _should_assign_zeny_shop(item_id, tier, channel):
            continue

        row["AI_acquisition_detail"] = "zeny_shop"
        row["acquisition_source"] = resolve_acquisition_source(
            item_id=item_id,
            tier=tier,
            lore_theme=row.get("AI_Lore_Theme", "Prontera_Capital"),
            channel="zeny_shop",
            mob_pools=mob_pools,
            maps=maps,
            towns=towns,
        )
        updated += 1
    return updated


def _update_existing_mob_sources(
    rows: list[dict],
    mob_pools: dict[str, list[dict]],
    maps: list[dict],
    towns: list[dict],
) -> int:
    mob_channels = {
        "drops_mob",
        "drops_boss_rank_c",
        "drops_boss_rank_a",
        "drops_mvp_rank_c",
        "drops_mvp_rank_a",
    }
    updated = 0
    for row in rows:
        channel = row.get("AI_acquisition_detail", "")
        if channel not in mob_channels:
            continue

        source = resolve_acquisition_source(
            item_id=row.get("Item_ID", ""),
            tier=row.get("AI_Tier", ""),
            lore_theme=row.get("AI_Lore_Theme", "Prontera_Capital"),
            channel=channel,
            mob_pools=mob_pools,
            maps=maps,
            towns=towns,
        )
        if source.startswith("unknown_") or source == row.get("acquisition_source"):
            continue

        row["acquisition_source"] = source
        updated += 1
    return updated


# ---------------------------------------------------------------------------
# 4. Helpers & Classification
# ---------------------------------------------------------------------------
def _is_zero_or_empty(val: str | None) -> bool:
    return val is None or str(val).strip() in ("", "0", "None")


def _is_crap_fast_path(row: dict) -> bool:
    """Identifies Shadow Gear and statless Costumes without needing an LLM call."""
    cat = (row.get("Category") or "").strip().lower()
    itype = (row.get("Type") or "").strip().lower()
    if "shadow" in cat or "shadow" in itype:
        return True
    if (
        cat == "costume"
        and not row.get("Script")
        and not row.get("EquipScript")
        and all(_is_zero_or_empty(row.get(col)) for col in ("ATK", "MATK", "DEF"))
    ):
        return True
    return False


def _has_niflheim_lore(row: dict) -> bool:
    text = " ".join(
        str(row.get(col, "") or "")
        for col in ("Name", "Wiki_Pages", "Sections", "Raw_Context_Sample")
    ).lower()
    return any(
        marker in text
        for marker in (
            "ghost palace",
            "infinite space",
            "otherworldly prisoner",
            "undead",
            "skull",
            "reaper",
            "soul",
            "cursed spirit",
        )
    )


def _repair_niflheim_lore(row: dict) -> bool:
    if row.get("AI_Lore_Theme") != "Niflheim_City_Of_Dead":
        return False
    if _has_niflheim_lore(row):
        return False

    row["AI_Lore_Theme"] = "Prontera_Capital"
    row["AI_Reason"] = "No explicit Niflheim-lore evidence; corrected to the general Prontera fallback."
    return True


def _enforce_rank_consistency(channel: str, tier: str) -> str:
    """Ensures rank_c vs rank_a aligns with the classified item tier."""
    is_low = tier in ("Tier_1_Early", "crap")
    if channel in ("drops_boss_rank_c", "drops_boss_rank_a"):
        return "drops_boss_rank_c" if is_low else "drops_boss_rank_a"
    if channel in ("drops_mvp_rank_c", "drops_mvp_rank_a"):
        return "drops_mvp_rank_c" if is_low else "drops_mvp_rank_a"
    return channel


def classify_row(row: dict) -> GearClassification:
    if _is_crap_fast_path(row):
        is_shadow = "shadow" in (row.get("Category") or "").lower() or "shadow" in (row.get("Type") or "").lower()
        return GearClassification(
            tier="crap",
            archetype="General_Utility_Drop" if is_shadow else "Cosmetic",
            lore_theme="Prontera_Capital",
            acquisition_channel="barter_town",
            server_branch_hint="Both_Or_General",
            reason="Shadow gear or statless costume merged into crap tier; source unverified, so town barter is the fallback.",
        )

    stat_parts = []
    for stat_col in ("EquipLv", "WeaponLv", "ATK", "MATK", "DEF"):
        raw_val = row.get(stat_col, "")
        if _is_zero_or_empty(raw_val):
            stat_parts.append(f"{stat_col}: 0 (ignore)")
        else:
            stat_parts.append(f"{stat_col}: {raw_val}")
    stat_parts.append(f"Refineable: {row['Refineable']}")

    user_prompt = f"""Item ID: {row['Item_ID']}
AegisName: {row.get('AegisName') or 'Unknown'}
Name: {row['Name']}
Category: {row['Category']} | Type: {row['Type']} ({row['SubType']}) | Locations: {row['Locations']} | Slots: {row['Slots']}
Stats: {' | '.join(stat_parts)}
Script: {row['Script'] or 'None'}
EquipScript: {row['EquipScript'] or 'None'}
Wiki_Pages: {row['Wiki_Pages']}
Sections: {row['Sections']}
Raw_Context_Sample: {row['Raw_Context_Sample']}"""

    response = ollama.chat(
        model=MODEL_NAME,
        messages=[
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": user_prompt},
        ],
        format=GearClassification.model_json_schema(),
        options={
            "temperature": 0.1,
            "num_ctx": 3072,
        },
    )
    result = GearClassification.model_validate_json(response["message"]["content"])
    if result.lore_theme == "Niflheim_City_Of_Dead" and not _has_niflheim_lore(row):
        result = result.model_copy(
            update={
                "lore_theme": "Prontera_Capital",
                "reason": "No explicit Niflheim-lore evidence; corrected to the general Prontera fallback.",
            }
        )

    fixed_channel = _enforce_rank_consistency(result.acquisition_channel, result.tier)
    if fixed_channel != result.acquisition_channel:
        result = result.model_copy(update={"acquisition_channel": fixed_channel})

    return result


# ---------------------------------------------------------------------------
# 5. Main Execution Loop
# ---------------------------------------------------------------------------
def main():
    if not os.path.exists(INPUT_CSV):
        print(f"Error: {INPUT_CSV} not found. Run your extraction script first.")
        return

    mob_pools = load_mob_db(MOB_DB_PATH)
    maps = load_map_levels(MAP_LEVELS_PATH)
    towns = load_town_levels(TOWN_LEVELS_PATH)
    item_aegis_names = load_item_aegis_names(ITEM_DB_PATHS)

    processed_ids = set()
    file_exists = os.path.exists(OUTPUT_CSV)
    if file_exists:
        with open(OUTPUT_CSV, "r", encoding="utf-8") as f:
            reader = csv.DictReader(f)
            existing_fieldnames = list(reader.fieldnames or [])
            existing_rows = list(reader)

        repaired_count = sum(_repair_niflheim_lore(r) for r in existing_rows)
        aegis_filled_count = sum(
            _ensure_aegis_name(r, item_aegis_names) for r in existing_rows
        )
        zeny_updated_count = _update_existing_zeny_sources(
            existing_rows, mob_pools, maps, towns
        )
        mob_sources_updated_count = _update_existing_mob_sources(
            existing_rows, mob_pools, maps, towns
        )
        migrated_fieldnames = _headers_with_aegis_name(existing_fieldnames)
        if (
            repaired_count
            or aegis_filled_count
            or zeny_updated_count
            or mob_sources_updated_count
            or migrated_fieldnames != existing_fieldnames
        ):
            with open(OUTPUT_CSV, "w", newline="", encoding="utf-8") as f:
                writer = csv.DictWriter(f, fieldnames=migrated_fieldnames)
                writer.writeheader()
                writer.writerows(existing_rows)
            if repaired_count:
                print(f"Corrected {repaired_count} misleading Niflheim classifications.")
            if aegis_filled_count or migrated_fieldnames != existing_fieldnames:
                print(f"Added or populated AegisName for {aegis_filled_count} existing items.")
            if zeny_updated_count:
                print(f"Reassigned {zeny_updated_count} existing items to progression-tier Zeny shops.")
            if mob_sources_updated_count:
                print(f"Added mob AegisNames to {mob_sources_updated_count} existing acquisition sources.")

        for r in existing_rows:
            if r.get("Item_ID"):
                processed_ids.add(r["Item_ID"])
        print(f"Resuming: {len(processed_ids)} items already classified in {OUTPUT_CSV}.")

    with open(INPUT_CSV, "r", encoding="utf-8") as infile:
        rows = list(csv.DictReader(infile))

    total = len(rows)
    if total == 0:
        print(f"Error: {INPUT_CSV} contains no rows to classify.")
        return

    for row in rows:
        _ensure_aegis_name(row, item_aegis_names)

    out_headers = _headers_with_aegis_name(list(rows[0].keys())) + [
        "AI_Tier",
        "AI_Archetype",
        "AI_Lore_Theme",
        "AI_acquisition_detail",
        "acquisition_source",
        "AI_Server_Branch",
        "AI_Reason",
    ]

    with open(OUTPUT_CSV, "a", newline="", encoding="utf-8") as outfile:
        writer = csv.DictWriter(outfile, fieldnames=out_headers)
        if not file_exists:
            writer.writeheader()

        for idx, row in enumerate(rows, start=1):
            iid = row["Item_ID"]
            if iid in processed_ids:
                continue

            try:
                fast_path = _is_crap_fast_path(row)
                result = classify_row(row)
                if _should_assign_zeny_shop(
                    iid, result.tier, result.acquisition_channel
                ):
                    result = result.model_copy(
                        update={"acquisition_channel": "zeny_shop"}
                    )

                source = resolve_acquisition_source(
                    item_id=iid,
                    tier=result.tier,
                    lore_theme=result.lore_theme,
                    channel=result.acquisition_channel,
                    mob_pools=mob_pools,
                    maps=maps,
                    towns=towns,
                )

                row["AI_Tier"] = result.tier
                row["AI_Archetype"] = result.archetype
                row["AI_Lore_Theme"] = result.lore_theme
                row["AI_acquisition_detail"] = result.acquisition_channel
                row["acquisition_source"] = source
                row["AI_Server_Branch"] = result.server_branch_hint
                row["AI_Reason"] = result.reason

                writer.writerow(row)
                outfile.flush()

                print(
                    f"[{idx}/{total}] {row['Name']} -> "
                    f"{result.tier} | {result.acquisition_channel} -> {source}"
                )

                if not fast_path:
                    time.sleep(SLEEP_BETWEEN_CALLS)

            except KeyboardInterrupt:
                print("\nStopped by user. Progress saved safely.")
                break
            except Exception as e:
                print(f"[{idx}/{total}] ERROR on {iid} ({row['Name']}): {e}")
                continue


if __name__ == "__main__":
    main()
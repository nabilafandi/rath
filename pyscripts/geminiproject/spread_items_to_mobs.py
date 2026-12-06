import csv
import json
import os
import re
import time
from collections import defaultdict
from pathlib import Path
from typing import Dict, List, Literal, Optional

import yaml
from google import genai
from google.genai import types
from pydantic import BaseModel, Field

# =====================================================================
# 1. CONFIGURATION
# =====================================================================
SCRIPT_DIR = Path(__file__).resolve().parent
SERVER_ROOT = SCRIPT_DIR.parents[1]  # Resolves to ...\Rathena\Server

INPUT_CSV = SCRIPT_DIR / "input_csv" / "mob_spread_input.csv"   # Update to your 900-row CSV filename
CHECKPOINT_FILE = SCRIPT_DIR / "mob_spread_checkpoint.json"
OUTPUT_CSV = SCRIPT_DIR / "mob_spread_result.csv"

PRERE_MOBS_DIR = SERVER_ROOT / "npc" / "pre-re" / "mobs"
PRERE_FIELDS_DIR = PRERE_MOBS_DIR / "fields"
PRERE_DUNGEONS_DIR = PRERE_MOBS_DIR / "dungeons"
MOB_DB_PATHS = [
    SERVER_ROOT / "db" / "re" / "mob_db.yml",
    # SERVER_ROOT / "db" / "import" / "mob_db.yml",
]

MODEL_NAME = "gemini-3.5-flash-lite"
BATCH_SIZE = 25
SLEEP_BETWEEN_BATCHES = 1.5

# Proportional level matching tolerance (0.20 = +/- 20% of the category's level span)
LEVEL_WINDOW_PCT = 0.20

# Configurable Drop Rate Template (out of 10,000, matching rAthena mob_db.yml)
# Format: (Tier, MobCategory): (min_rate_at_low_power, max_rate_at_high_power)
# Example: 100 = 1.00%, 1000 = 10.00%, 10 = 0.10%
DROP_RATE_TEMPLATE = {
    ("F", "Normal"): (150, 80),    # 1.50% -> 0.80%
    ("C", "Normal"): (80,  35),    # 0.80% -> 0.35%
    ("B", "Normal"): (35,  15),    # 0.35% -> 0.15%
    ("C", "Boss"):   (800, 500),   # 8.00% -> 5.00%
    ("B", "Boss"):   (500, 300),   # 5.00% -> 3.00%
    ("A", "Boss"):   (300, 150),   # 3.00% -> 1.50%
    ("A", "MVP"):    (1500, 800),  # 15.00% -> 8.00%
    ("S", "MVP"):    (800, 300),   # 8.00% -> 3.00%
}

# Maps dungeon files in npc/pre-re/mobs/dungeons/ to their parent town from fields/
DUNGEON_TO_TOWN = {
    "abbey":     "rachel",
    "abyss":     "hugel",
    "alde_dun":  "yuno",       # Aldebaran / Juno border region
    "ama_dun":   "amatsu",
    "anthell":   "morocc",
    "ayo_dun":   "ayothaya",
    "beach_dun": "comodo",
    "bra_dun":   "brasilis",
    "c_tower":   "yuno",
    "ein_dun":   "einbroch",
    "gef_dun":   "geffen",
    "gefenia":   "geffen",
    "glastheim": "geffen",
    "gld_dun":   "prontera",
    "gld_dunse": "rachel",
    "gon_dun":   "gonryun",
    "ice_dun":   "rachel",
    "in_sphinx": "morocc",
    "iz_dun":    "prontera",   # Izlude / Prontera port
    "juperos":   "yuno",
    "kh_dun":    "yuno",
    "lhz_dun":   "lighthalzen",
    "lou_dun":   "louyang",
    "mag_dun":   "yuno",
    "mjo_dun":   "mjolnir",
    "moc_pryd":  "morocc",
    "mosk_dun":  "moscovia",
    "nyd_dun":   "splendide",
    "odin":      "hugel",
    "orcsdun":   "geffen",
    "pay_dun":   "payon",
    "prt_maze":  "prontera",
    "prt_sew":   "prontera",
    "ra_san":    "rachel",
    "tha_t":     "yuno",
    "thor_v":    "veins",
    "treasure":  "payon",      # Alberta / Payon coastal region
    "tur_dun":   "payon",      # Alberta / Turtle Island
    "um_dun":    "umbala",
    "xmas_dun":  "lutie",
    "yggdrasil": "umbala",
}

# =====================================================================
# 2. PYDANTIC SCHEMAS FOR STRUCTURED GEMINI OUTPUT
# =====================================================================
TierLiteral = Literal["S", "A", "B", "C", "F"]

class ItemEvaluation(BaseModel):
    item_id: int = Field(description="Exact Item_ID from the input row.")
    tier: TierLiteral = Field(
        description="Power tier: F (cosmetic/statless/novice), C (early/basic), B (mid-tier/niche), A (strong/late-game), S (endgame/godlike)."
    )
    power_level: int = Field(
        ge=1,
        le=100,
        description="Granular power score 1-100 aligned with tier: F=1-20, C=21-40, B=41-65, A=66-85, S=86-100."
    )
    town_theme: str = Field(
        description="Best matching town name from the provided VALID_TOWNS list based on item name, lore, wiki pages, sections, and element/class vibe."
    )
    reasoning: str = Field(
        description="Concise 1-sentence explanation for the tier, power level, and town theme."
    )

class BatchEvaluationResponse(BaseModel):
    evaluations: List[ItemEvaluation]

# =====================================================================
# 3. LOAD TOWNS, MOB_DB STATS, AND PRE-RE SPAWN POOL
# =====================================================================
def get_valid_towns() -> List[str]:
    """Reads town names directly from filenames in npc/pre-re/mobs/fields/*.txt."""
    if not PRERE_FIELDS_DIR.exists():
        raise FileNotFoundError(f"Pre-re fields folder not found: {PRERE_FIELDS_DIR}")
    towns = sorted(p.stem.lower() for p in PRERE_FIELDS_DIR.glob("*.txt"))
    print(f"[Info] Loaded {len(towns)} towns from {PRERE_FIELDS_DIR}: {', '.join(towns)}")
    return towns

def load_mob_db(paths: List[Path]) -> Dict[int, dict]:
    """Loads Mob ID -> {AegisName, Name, Lv, Category (Normal/Boss/MVP)} from mob_db.yml."""
    mobs: Dict[int, dict] = {}
    for path in paths:
        if not path.exists():
            print(f"[Warn] mob_db file not found: {path}")
            continue
        with path.open("r", encoding="utf-8") as f:
            data = yaml.safe_load(f) or {}

        for entry in data.get("Body", []) or []:
            mid = entry.get("Id")
            if not mid:
                continue
            mid = int(mid)
            lv = int(entry.get("Lv", 1))
            mob_class = str(entry.get("Class", "Normal")).strip().lower()
            mvp_exp = int(entry.get("MvpExp", 0) or 0)

            # Determine category per your exact rule:
            # Both Boss and MVP have Class: Boss, while MVP has MvpExp > 0
            if mob_class == "boss" and mvp_exp > 0:
                category = "MVP"
            elif mob_class == "boss":
                category = "Boss"
            else:
                category = "Normal"

            mobs[mid] = {
                "mob_id": mid,
                "aegis_name": entry.get("AegisName", f"MOB_{mid}"),
                "name": entry.get("Name", f"Mob {mid}"),
                "lv": lv,
                "category": category,
            }
    print(f"[Info] Loaded {len(mobs)} monster definitions from mob_db.yml.")
    return mobs

def parse_prere_spawns(mob_db: Dict[int, dict], valid_towns: List[str]) -> List[dict]:
    """
    Scans npc/pre-re/mobs/fields and npc/pre-re/mobs/dungeons to find every
    monster that actually spawns in pre-re, tagged with its Town Region & Maps.
    """
    valid_town_set = set(valid_towns)
    spawned_mobs: Dict[int, dict] = {}

    # Regex matches: mapname,x,y,xs,ys<tab>monster<tab>DisplayName<tab>MobID,Count,...
    spawn_re = re.compile(
        r"^([a-zA-Z0-9_]+),\d+,\d+,\d+,\d+\t(?:boss_)?monster\t[^\t]+\t(\d+),(\d+)",
        re.MULTILINE,
    )

    folders_to_scan = []
    if PRERE_FIELDS_DIR.exists():
        folders_to_scan.append(("field", PRERE_FIELDS_DIR))
    if PRERE_DUNGEONS_DIR.exists():
        folders_to_scan.append(("dungeon", PRERE_DUNGEONS_DIR))

    for kind, folder in folders_to_scan:
        for txt_file in folder.glob("*.txt"):
            stem = txt_file.stem.lower()
            if kind == "field":
                town = stem if stem in valid_town_set else "prontera"
            else:
                town = DUNGEON_TO_TOWN.get(stem, "prontera")
                if town not in valid_town_set:
                    town = "prontera"

            content = txt_file.read_text(encoding="utf-8", errors="ignore")
            for m in spawn_re.finditer(content):
                map_name = m.group(1).lower()
                mob_id = int(m.group(2))
                count = int(m.group(3))
                if mob_id not in mob_db:
                    continue

                if mob_id not in spawned_mobs:
                    info = mob_db[mob_id]
                    spawned_mobs[mob_id] = {
                        "mob_id": mob_id,
                        "aegis_name": info["aegis_name"],
                        "name": info["name"],
                        "lv": info["lv"],
                        "category": info["category"],
                        "towns": set(),
                        "maps": set(),
                        "total_spawn_count": 0,
                    }
                spawned_mobs[mob_id]["towns"].add(town)
                spawned_mobs[mob_id]["maps"].add(map_name)
                spawned_mobs[mob_id]["total_spawn_count"] += count

    pool = list(spawned_mobs.values())
    counts_by_cat = defaultdict(int)
    for m in pool:
        counts_by_cat[m["category"]] += 1

    print(
        f"[Info] Indexed {len(pool)} unique spawned pre-re mobs "
        f"(Normal: {counts_by_cat['Normal']}, Boss: {counts_by_cat['Boss']}, MVP: {counts_by_cat['MVP']})."
    )
    return pool

# =====================================================================
# 4. GEMINI TIERING, POWER LEVEL & TOWN THEMING (BATCHED + CHECKPOINT)
# =====================================================================
def load_checkpoint() -> dict:
    if CHECKPOINT_FILE.exists():
        with CHECKPOINT_FILE.open("r", encoding="utf-8") as f:
            return json.load(f)
    return {"evaluations": {}}

def save_checkpoint(data: dict):
    with CHECKPOINT_FILE.open("w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)

def evaluate_items_with_gemini(
    client: genai.Client,
    rows: List[dict],
    valid_towns: List[str],
    checkpoint: dict,
):
    pending = [r for r in rows if str(r["Item_ID"]).strip() not in checkpoint["evaluations"]]
    print(f"[Info] Total items: {len(rows)} | Remaining to evaluate with Gemini: {len(pending)}")

    if not pending:
        return

    towns_str = ", ".join(valid_towns)
    system_instruction = f"""You are a senior Ragnarok Online game balance & lore designer.
Evaluate each equipment item and assign:
1. 'tier' (S, A, B, C, or F) and 'power_level' (1-100):
   - Analyze Slots, ATK, MATK, DEF, EquipLv, and MOST IMPORTANTLY the 'Script' bonuses (skill damage %, cast reduction, trait stats like PAtk/SMatk/CRate, refine scaling, enchant grades).
   - Ignore 0 values on accessories/headgears when judging power—judge by the Script!
   - F (1-20): Purely cosmetic, zero stats/script, or starter/novice gear.
   - C (21-40): Early leveling gear, flat stats, minor bonuses, basic 1st/2nd job gear.
   - B (41-65): Solid mid-game / early Transcendent / Illusion-entry gear with noticeable % modifiers or skill cooldowns.
   - A (66-85): Strong late-game / OCP / jRO reform gear with heavy skill multipliers, ignore DEF/MDEF, or strong refine scaling.
   - S (86-100): Endgame / 4th-Job / Dimensions / Biosphere / godlike gear with massive multi-line scaling, enchant grades, and trait stats.
2. 'town_theme':
   - Pick the SINGLE best-fitting town ONLY from this exact list: [{towns_str}]
   - Base your choice on Item Name, AegisName, Wiki_Pages, Sections, and elemental/lore identity:
     * Undead / Cursed / Gothic / Thanatos / Valkyrie / Holy -> rachel, niflheim, hugel, or prontera
     * Magic / Arcane / Elemental / Wizard / Clock Tower -> geffen or yuno
     * Tech / Mechanical / Biolabs / Werner / Sci-Fi / Gunslinger -> einbroch, lighthalzen, or yuno
     * Dragon / Fire / Volcano / Lava -> veins or hugel
     * Nature / Elven / Biosphere / Flora / Poison -> splendide, umbala, or payon
     * Ice / Snow / Frost / Giant -> lutie, rachel, or manuk
     * Eastern / Ninja / Samurai / Dragon-Eastern -> amatsu, louyang, or gonryun
     * Desert / Assassin / Thief / Cursed Sands -> morocc
     * Coastal / Water / Sea / Beach / Assassin-Cross -> comodo or brasilis
     * Forest / Archer / Soul / Fox / Temple -> payon or ayothaya
     * Chivalry / Knight / Crusader / Royal -> prontera
     * Russian / Winter-Forest / Bard-Dancer -> moscovia
"""

    for i in range(0, len(pending), BATCH_SIZE):
        batch = pending[i : i + BATCH_SIZE]
        payload = []
        for r in batch:
            payload.append({
                "Item_ID": int(str(r["Item_ID"]).strip()),
                "AegisName": r.get("AegisName", "").strip(),
                "Name": r.get("Name", "").strip(),
                "Archetype": r.get("AI_Archetype", "").strip(),
                "Locations": r.get("Locations", "").strip(),
                "Slots": r.get("Slots", "0").strip(),
                "EquipLv": r.get("EquipLv", "0").strip(),
                "ATK": r.get("ATK", "0").strip(),
                "MATK": r.get("MATK", "0").strip(),
                "DEF": r.get("DEF", "0").strip(),
                "Script": r.get("Script", "").strip()[:1200],  # Trim overly huge scripts safely
                "Wiki_Pages": r.get("Wiki_Pages", "").strip(),
                "Sections": r.get("Sections", "").strip(),
            })

        prompt = (
            "Evaluate these Ragnarok Online items and return tier, power_level (1-100), town_theme, and reasoning "
            "for every single Item_ID:\n\n" + json.dumps(payload, indent=2)
        )

        print(f"[Batch {i // BATCH_SIZE + 1}/{(len(pending) + BATCH_SIZE - 1) // BATCH_SIZE}] Evaluating {len(batch)} items...")

        for attempt in range(3):
            try:
                response = client.models.generate_content(
                    model=MODEL_NAME,
                    contents=prompt,
                    config=types.GenerateContentConfig(
                        system_instruction=system_instruction,
                        response_mime_type="application/json",
                        response_schema=BatchEvaluationResponse,
                        temperature=0.3,
                    ),
                )
                parsed = BatchEvaluationResponse.model_validate_json(response.text)
                eval_map = {ev.item_id: ev for ev in parsed.evaluations}

                valid_town_set = set(valid_towns)
                for item_in in payload:
                    iid = item_in["Item_ID"]
                    ev = eval_map.get(iid)
                    if ev:
                        town = ev.town_theme.strip().lower()
                        if town not in valid_town_set:
                            town = "prontera"
                        checkpoint["evaluations"][str(iid)] = {
                            "tier": ev.tier,
                            "power_level": ev.power_level,
                            "town_theme": town,
                            "reasoning": ev.reasoning.strip(),
                        }
                    else:
                        checkpoint["evaluations"][str(iid)] = {
                            "tier": "C",
                            "power_level": 30,
                            "town_theme": "prontera",
                            "reasoning": "Fallback evaluation.",
                        }

                save_checkpoint(checkpoint)
                break
            except Exception as e:
                print(f"  [Retry {attempt + 1}/3] Batch error: {e}")
                time.sleep(3 * (attempt + 1))

        time.sleep(SLEEP_BETWEEN_BATCHES)

# =====================================================================
# 5. PROPORTIONAL LEVEL MAPPING & LOAD-BALANCED MOB DISTRIBUTION
# =====================================================================
def get_allowed_categories(tier: str) -> List[str]:
    """
    Your exact tier-to-mob-class rules:
      - Tier F, C, B -> Normal mobs
      - Tier C, B, A -> Boss mobs (mini-bosses)
      - Tier A, S    -> MVPs
    """
    mapping = {
        "F": ["Normal"],
        "C": ["Normal", "Boss"],
        "B": ["Normal", "Boss"],
        "A": ["Boss", "MVP"],
        "S": ["MVP"],
    }
    return mapping.get(tier, ["Normal"])

def calculate_drop_rate(tier: str, mob_category: str, power_level: int) -> int:
    """Calculates drop rate (out of 10,000) from DROP_RATE_TEMPLATE scaled by power_level."""
    low_rate, high_rate = DROP_RATE_TEMPLATE.get((tier, mob_category), (50, 25))
    # Normalize power_level within its tier's expected 20-point band
    tier_bounds = {
        "F": (1, 20),
        "C": (21, 40),
        "B": (41, 65),
        "A": (66, 85),
        "S": (86, 100),
    }
    t_min, t_max = tier_bounds.get(tier, (1, 100))
    ratio = max(0.0, min(1.0, (power_level - t_min) / max(1, t_max - t_min)))
    rate = int(round(low_rate + ratio * (high_rate - low_rate)))
    return max(1, min(10000, rate))

def distribute_items_to_mobs(rows: List[dict], checkpoint: dict, spawn_pool: List[dict]) -> List[dict]:
    # Precompute min & max mob levels per category for proportional mapping
    cat_mobs: Dict[str, List[dict]] = defaultdict(list)
    for m in spawn_pool:
        cat_mobs[m["category"]].append(m)

    cat_lv_bounds: Dict[str, tuple[int, int]] = {}
    for cat, mlist in cat_mobs.items():
        lvs = [m["lv"] for m in mlist]
        cat_lv_bounds[cat] = (min(lvs), max(lvs))

    # Track how many items each mob has been assigned so no single mob hoards drops
    mob_load: Dict[int, int] = defaultdict(int)
    results = []

    # Sort items by rarest/strictest category first (S -> A -> B -> C -> F)
    # so high-tier items claim appropriate MVPs/Bosses cleanly before load balancing settles
    tier_priority = {"S": 0, "A": 1, "B": 2, "C": 3, "F": 4}
    sorted_rows = sorted(
        rows,
        key=lambda r: (
            tier_priority.get(checkpoint["evaluations"][str(r["Item_ID"]).strip()]["tier"], 5),
            -checkpoint["evaluations"][str(r["Item_ID"]).strip()]["power_level"],
        ),
    )

    for r in sorted_rows:
        iid = str(r["Item_ID"]).strip()
        ev = checkpoint["evaluations"][iid]
        tier = ev["tier"]
        power = ev["power_level"]
        town = ev["town_theme"]
        allowed_cats = get_allowed_categories(tier)

        # Build candidate pool across allowed categories
        candidates_strict = []     # Matches Town + Category + Proportional Level Window
        candidates_town_only = []  # Matches Town + Category (any level)
        candidates_global = []     # Matches Category + Proportional Level Window (any town)

        for cat in allowed_cats:
            if cat not in cat_lv_bounds:
                continue
            min_lv, max_lv = cat_lv_bounds[cat]
            lv_span = max(1, max_lv - min_lv)
            # Map power_level (1-100) proportionally onto [min_lv, max_lv]
            target_lv = min_lv + ((power - 1) / 99.0) * lv_span
            tolerance = max(8.0, lv_span * LEVEL_WINDOW_PCT)

            for m in cat_mobs[cat]:
                lv_diff = abs(m["lv"] - target_lv)
                in_town = town in m["towns"]
                in_lv_band = lv_diff <= tolerance

                if in_town and in_lv_band:
                    candidates_strict.append((m, lv_diff))
                if in_town:
                    candidates_town_only.append((m, lv_diff))
                if in_lv_band:
                    candidates_global.append((m, lv_diff))

        # Fallback cascade so every single item gets a valid spawned monster
        chosen_pool = (
            candidates_strict
            or candidates_town_only
            or candidates_global
            or [(m, 0) for cat in allowed_cats for m in cat_mobs[cat]]
        )

        # Pick the candidate with the LOWEST assigned item count first (equal spread!),
        # breaking ties by closest proportional level match.
        chosen_mob, _ = min(chosen_pool, key=lambda pair: (mob_load[pair[0]["mob_id"]], pair[1]))
        mob_load[chosen_mob["mob_id"]] += 1

        drop_rate = calculate_drop_rate(tier, chosen_mob["category"], power)
        assigned_town = town if town in chosen_mob["towns"] else sorted(chosen_mob["towns"])[0]

        results.append({
            "Item_ID": iid,
            "AegisName": r.get("AegisName", "").strip(),
            "Name": r.get("Name", "").strip(),
            "AI_Archetype": r.get("AI_Archetype", "").strip(),
            "Assigned_Tier": tier,
            "Power_Level": power,
            "Theme_Town": town,
            "Spawn_Town": assigned_town,
            "Mob_ID": chosen_mob["mob_id"],
            "Mob_AegisName": chosen_mob["aegis_name"],
            "Mob_Name": chosen_mob["name"],
            "Mob_Lv": chosen_mob["lv"],
            "Mob_Category": chosen_mob["category"],
            "Spawn_Maps": ", ".join(sorted(chosen_mob["maps"])),
            "Drop_Rate_10000": drop_rate,
            "Drop_Rate_Pct": f"{drop_rate / 100:.2f}%",
            "AI_Reasoning": ev["reasoning"],
        })

    # Restore original CSV row order
    id_order = {str(r["Item_ID"]).strip(): idx for idx, r in enumerate(rows)}
    results.sort(key=lambda x: id_order.get(x["Item_ID"], 999999))
    return results, mob_load

# =====================================================================
# 6. MAIN ENTRYPOINT
# =====================================================================
def detect_delimiter(filepath: Path) -> str:
    with filepath.open("r", encoding="utf-8-sig") as f:
        first_line = f.readline()
    return "\t" if "\t" in first_line else ","

def main():
    from dotenv import load_dotenv
    load_dotenv(SCRIPT_DIR / ".env")
    if not os.environ.get("GEMINI_API_KEY"):
        raise RuntimeError(f"GEMINI_API_KEY not found in environment or {SCRIPT_DIR / '.env'}")

    client = genai.Client()
    valid_towns = get_valid_towns()
    mob_db = load_mob_db(MOB_DB_PATHS)
    spawn_pool = parse_prere_spawns(mob_db, valid_towns)

    delimiter = detect_delimiter(INPUT_CSV)
    rows = []
    with INPUT_CSV.open("r", encoding="utf-8-sig") as f:
        reader = csv.DictReader(f, delimiter=delimiter)
        for row in reader:
            raw_id = str(row.get("Item_ID", "")).strip()
            if not raw_id.isdigit():
                continue
            rows.append(row)

    checkpoint = load_checkpoint()
    evaluate_items_with_gemini(client, rows, valid_towns, checkpoint)

    results, mob_load = distribute_items_to_mobs(rows, checkpoint, spawn_pool)

    # Export clean review CSV
    fieldnames = [
        "Item_ID", "AegisName", "Name", "AI_Archetype",
        "Assigned_Tier", "Power_Level", "Theme_Town", "Spawn_Town",
        "Mob_ID", "Mob_AegisName", "Mob_Name", "Mob_Lv", "Mob_Category",
        "Spawn_Maps", "Drop_Rate_10000", "Drop_Rate_Pct", "AI_Reasoning",
    ]
    with OUTPUT_CSV.open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(results)

    # Print distribution diagnostics
    max_items_on_one_mob = max(mob_load.values()) if mob_load else 0
    avg_items_per_used_mob = len(results) / max(1, len(mob_load))
    tier_counts = defaultdict(int)
    cat_counts = defaultdict(int)
    for res in results:
        tier_counts[res["Assigned_Tier"]] += 1
        cat_counts[res["Mob_Category"]] += 1

    print("\n========================================================")
    print(f"SUCCESS! Processed {len(results)} items -> {OUTPUT_CSV}")
    print(f"Tier breakdown    : {dict(sorted(tier_counts.items()))}")
    print(f"Mob class spread  : {dict(sorted(cat_counts.items()))}")
    print(f"Unique mobs used  : {len(mob_load)} / {len(spawn_pool)} spawned pre-re mobs")
    print(f"Load balance      : avg {avg_items_per_used_mob:.2f} items/mob (max on any single mob: {max_items_on_one_mob})")

if __name__ == "__main__":
    main()
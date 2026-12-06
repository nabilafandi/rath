import csv
import json
import os
import random
import re
import time
from pathlib import Path
from typing import List

import yaml
from google import genai
from google.genai import types
from pydantic import BaseModel, Field

# =====================================================================
# 1. CONFIGURATION
# =====================================================================
SCRIPT_DIR = Path(__file__).resolve().parent
SERVER_ROOT = SCRIPT_DIR.parents[1]  # Resolves to ...\Rathena\Server

INPUT_CSV = str(SCRIPT_DIR / "input_csv" / "zeny_input.csv")
CHECKPOINT_FILE = str(SCRIPT_DIR / "zeny_checkpoint.json")
OUTPUT_BARTER_YML = str(SCRIPT_DIR / "barter_zeny.yml")

ITEM_DB_PATHS = [
    str(SERVER_ROOT / "db/re/item_db_etc.yml"),
    str(SERVER_ROOT / "db/re/item_db_usable.yml"),
    str(SERVER_ROOT / "db/re/item_db_equip.yml"),
    # str(SERVER_ROOT / "db/import/item_db.yml"),
]

MODEL_NAME = "gemini-3.5-flash-lite"
BATCH_SIZE = 20
SLEEP_BETWEEN_BATCHES = 1.5

# Official rAthena NPC sprite constants (from nn.ai4rei.net/dev/npclist/)
# Mapped to visual descriptions so Gemini names each NPC to match its sprite
# Descriptions for real JT_* sprites inside your src/map/npc.hpp
SPRITE_DESCRIPTIONS = {
    "1_M_SMITH":         "Veteran male blacksmith with hammer and apron",
    "1_M_WIZARD":        "Robed male wizard with tall pointed hat",
    "1_M_MERCHANT":      "Traveling male merchant with heavy pack",
    "1_M_KNIGHTMASTER":  "Armored knight commander in formal plate",
    "1_M_LIBRARYMASTER": "Elder scholar and keeper of ancient tomes",
    "1_M_BARD":          "Wandering minstrel carrying a lute",
    "1_M_INNKEEPER":     "Friendly tavern keeper in vest",
    "1_M_PASTOR":        "Devout male cleric in church robes",
    "1_M_YOUNGKNIGHT":   "Young squire in light armor",
    "1_M_MOC_LORD":      "Noble desert lord in Morocc silk robes",
    "1_M_ORIENT01":      "Eastern swordsman in traditional attire",
    "1_F_PRIEST":        "Devout female priestess in white vestments",
    "1_F_MERCHANT_01":   "Female shopkeeper in merchant attire",
    "1_F_MERCHANT_02":   "Young female trader",
    "1_F_LIBRARYGIRL":   "Studious female librarian with books",
    "1_F_GYPSY":         "Colorful wandering fortune teller",
    "1_F_ORIENT_01":     "Eastern maiden in silk kimono",
    "4_M_01":            "Townsman merchant in tunic",
    "4_M_02":            "Stout bearded shopkeeper",
    "4_M_03":            "Young traveling trader",
    "4_M_04":            "Veteran guild merchant",
    "4_M_BARBER":        "Dapper stylist and artisan",
    "4_F_01":            "Friendly town merchant maiden",
    "4_F_02":            "Elegant city shopkeeper",
    "4_F_MAID":          "Tidy manor attendant",
    "4_F_SISTER":        "Devout sanctuary sister",
    "4W_SAILOR":         "Seafaring sailor in naval attire",
    "8W_SOLDIER":        "Armored town guard with spear",
}

def load_sprites_from_npc_hpp(_unused=None) -> dict[str, str]:
    """
    Parses JT_* NPC sprite constants from enum e_job_types in src/map/npc.hpp,
    strips the JT_ prefix, and returns a verified {sprite_name: description} map.
    """
    hpp_path = SERVER_ROOT / "src" / "map" / "npc.hpp"
    if not hpp_path.exists():
        print(f"[Warn] {hpp_path} not found, using fallback.")
        return {"1_M_04": "Town merchant"}

    content = hpp_path.read_text(encoding="utf-8", errors="ignore")
    clean = re.sub(r"//.*?$|/\*.*?\*/", "", content, flags=re.MULTILINE | re.DOTALL)

    enum_match = re.search(r"enum\s+e_job_types\s*\{(.*?)\};", clean, re.DOTALL)
    if not enum_match:
        print("[Warn] enum e_job_types not found in npc.hpp, using fallback.")
        return {"1_M_04": "Town merchant"}

    # Extract all JT_* constants and strip 'JT_'
    jt_names = re.findall(r"\bJT_([A-Za-z0-9_]+)", enum_match.group(1))
    valid_sprites = set(jt_names)

    # First prioritize our richly described sprites that exist in npc.hpp
    verified = {k: v for k, v in SPRITE_DESCRIPTIONS.items() if k in valid_sprites}

    # Also include any other human NPC sprites (1_M_, 1_F_, 4_M_, 4_F_, 4W_) from npc.hpp
    for name in sorted(valid_sprites):
        if name.startswith(("1_M_", "1_F_", "4_M_", "4_F_", "4W_")) and name not in verified:
            verified[name] = f"Ragnarok NPC ({name})"

    print(f"[Info] Verified {len(verified)} valid sprites from src/map/npc.hpp.")
    return verified or {"1_M_04": "Town merchant"}

NPC_DIRECTIONS = ["South", "SouthWest", "SouthEast", "East", "West"]

# Verified walkable coordinates for towns, fields, and dungeons
MAP_COORDS = {
    # Towns
    "prontera":    ("prontera", 156, 183),
    "geffen":      ("geffen", 115, 72),
    "izlude":      ("izlude", 134, 120),
    "alberta":     ("alberta", 113, 66),
    "payon":       ("payon", 165, 98),
    "morocc":      ("morocc", 160, 102),
    "aldebaran":   ("aldebaran", 143, 115),
    "yuno":        ("yuno", 162, 182),
    "amatsu":      ("amatsu", 192, 90),
    "gonryun":     ("gonryun", 163, 112),
    "louyang":     ("louyang", 212, 108),
    "ayothaya":    ("ayothaya", 154, 114),
    "einbroch":    ("einbroch", 225, 202),
    "lighthalzen": ("lighthalzen", 164, 98),
    "hugel":       ("hugel", 101, 148),
    "rachel":      ("rachel", 132, 120),
    "veins":       ("veins", 202, 132),
    "comodo":      ("comodo", 188, 152),
    "jawaii":      ("jawaii", 210, 285),
    "malangdo":    ("malangdo", 180, 138),
    "mora":        ("mora", 116, 102),
    "eclage":      ("eclage", 280, 310),
    "brasilis":    ("brasilis", 200, 212),
    "dewata":      ("dewata", 204, 186),
    "malaya":      ("malaya", 220, 200),
    # Fields & Dungeons from your dataset
    "prt_fild01":  ("prt_fild01", 136, 365),
    "prt_fild03":  ("prt_fild03", 365, 255),
    "prt_fild04":  ("prt_fild04", 360, 250),
    "prt_fild07":  ("prt_fild07", 255, 365),
    "prt_fild08":  ("prt_fild08", 170, 365),
    "prt_fild11":  ("prt_fild11", 185, 355),
    "prt_sewb4":   ("prt_sewb4", 100, 92),
    "prt_maze01":  ("prt_maze01", 100, 100),
    "gef_fild00":  ("gef_fild00", 72, 230),
    "gef_fild03":  ("gef_fild03", 250, 145),
    "gef_fild04":  ("gef_fild04", 195, 210),
    "gef_fild07":  ("gef_fild07", 320, 195),
    "gef_fild10":  ("gef_fild10", 75, 340),
    "gef_dun00":   ("gef_dun00", 104, 100),
    "gef_dun02":   ("gef_dun02", 106, 132),
    "pay_dun04":   ("pay_dun04", 120, 115),
    "moc_fild01":  ("moc_fild01", 340, 260),
    "moc_fild17":  ("moc_fild17", 210, 340),
    "iz_dun00":    ("iz_dun00", 168, 168),
    "iz_dun04":    ("iz_dun04", 130, 225),
    "treasure02":  ("treasure02", 102, 150),
    "mjolnir_05":  ("mjolnir_05", 170, 230),
    # Additional Fields & Dungeons from your 137-row dataset
    "anthell01":   ("anthell01", 35, 260),
    "gef_fild01":  ("gef_fild01", 210, 220),
    "gef_fild09":  ("gef_fild09", 225, 200),
    "gef_fild11":  ("gef_fild11", 250, 210),
    "gef_fild13":  ("gef_fild13", 195, 230),
    "gef_fild14":  ("gef_fild14", 210, 210),
    "gl_cas02":    ("gl_cas02", 104, 180),
    "gl_church":   ("gl_church", 156, 100),
    "gl_chyard":   ("gl_chyard", 147, 150),
    "gl_step":     ("gl_step", 12, 120),
    "glast_01":    ("glast_01", 200, 130),
    "mjo_dun03":   ("mjo_dun03", 170, 170),
    "mjolnir_01":  ("mjolnir_01", 210, 210),
    "mjolnir_03":  ("mjolnir_03", 210, 210),
    "mjolnir_08":  ("mjolnir_08", 200, 200),
    "mjolnir_09":  ("mjolnir_09", 190, 210),
    "moc_fild11":  ("moc_fild11", 200, 200),
    "moc_fild12":  ("moc_fild12", 180, 200),
    "moc_fild13":  ("moc_fild13", 175, 210),
    "moc_fild19":  ("moc_fild19", 107, 100),
    "pay_fild01":  ("pay_fild01", 158, 200),
    "pay_fild02":  ("pay_fild02", 210, 210),
    "pay_fild07":  ("pay_fild07", 210, 210),
    "pay_fild10":  ("pay_fild10", 148, 210),
    "prt_fild06":  ("prt_fild06", 200, 210),
    "prt_sewb1":   ("prt_sewb1", 131, 247),
}

# Way higher Zeny pricing since zeny_shop is Zeny-oriented + 1 ingredient
ZENY_RANGES = {
    "cheap":     (150000, 450000),
    "normal":    (800000, 2000000),
    "expensive": (3000000, 8000000),
    "op":        (10000000, 25000000),
}

# =====================================================================
# 2. PYDANTIC SCHEMAS FOR STRUCTURED GEMINI OUTPUT
# =====================================================================
class SingleIngredient(BaseModel):
    aegis_name: str = Field(description="Exact AegisName from the provided valid item list.")
    amount: int = Field(description="Quantity required (1 for base gear, 1-100 for drops/ores/gems).")

class ZenyShopRecipe(BaseModel):
    item_id: int = Field(description="Exact Item_ID from the input row.")
    target_aegis: str = Field(description="Exact AegisName of the item being sold.")
    zeny: int = Field(description="High Zeny cost strictly within the item's cost tier bounds.")
    ingredient: SingleIngredient = Field(
        description="STRICTLY ONE type of thematic ingredient (monster drop, ore, gem, or base weapon/armor)."
    )

class BatchZenyResponse(BaseModel):
    recipes: List[ZenyShopRecipe]

class SpriteThemedNpc(BaseModel):
    shop_id: str
    npc_display_name: str = Field(
        description="Unique, lore-friendly RO NPC name & title matching the assigned sprite's appearance & map (MAX 23 chars)."
    )

class BatchNpcResponse(BaseModel):
    npcs: List[SpriteThemedNpc]

# =====================================================================
# 3. LOAD SERVER ITEM_DB & AUTO-DISCOVER MAP COORDINATES
# =====================================================================
def load_server_items(paths: List[str]) -> tuple[set[str], str]:
    valid_aegis = set()
    etc_list, usable_list, equip_list = [], [], []

    for p in paths:
        path = Path(p)
        if not path.exists():
            print(f"[Warn] item_db file not found: {p}")
            continue
        with path.open("r", encoding="utf-8") as f:
            data = yaml.safe_load(f) or {}

        for entry in data.get("Body", []):
            aegis = entry.get("AegisName")
            name = entry.get("Name", "")
            itype = entry.get("Type", "Etc")
            if not aegis:
                continue
            valid_aegis.add(aegis)

            label = f"{aegis} ({name})" if name and name.lower() != aegis.replace("_", " ").lower() else aegis
            if itype == "Etc":
                etc_list.append(label)
            elif itype in ("Healing", "Usable", "DelayConsume", "Cash"):
                usable_list.append(label)
            elif itype in ("Weapon", "Armor", "ShadowGear"):
                if not aegis.startswith(("C_", "Costume_")):
                    equip_list.append(label)

    if not valid_aegis:
        fallback = [
            "Jellopy", "Sticky_Mucus", "Feather_Of_Birds", "Oridecon", "Elunium",
            "Gold", "Silver_Bullion", "Steel", "Iron", "Phracon", "Emveretarcon",
            "Blue_Gemstone", "Red_Gemstone", "Yellow_Gemstone", "Poring_Coin",
            "Sword_", "Blade_", "Katana_", "Axe_", "Mace_", "Staff_", "Bow_",
        ]
        valid_aegis.update(fallback)
        etc_list = fallback

    catalog_text = (
        "=== VALID ETC ITEMS ===\n" + ", ".join(etc_list[:1500]) + "\n\n"
        "=== VALID USABLE/GEMS ===\n" + ", ".join(usable_list[:400]) + "\n\n"
        "=== VALID BASE EQUIPMENT ===\n" + ", ".join(equip_list[:1200])
    )
    print(f"[Info] Loaded {len(valid_aegis)} valid AegisNames from server item_db.")
    return valid_aegis, catalog_text

def discover_fallback_coords() -> dict[str, tuple[str, int, int]]:
    """
    Scans rAthena npc/ scripts for existing map,x,y warp/NPC placements so any
    unlisted map gets a real walkable tile instead of defaulting to prontera.
    """
    discovered = dict(MAP_COORDS)
    npc_dir = SERVER_ROOT / "npc"
    if not npc_dir.exists():
        return discovered

    coord_re = re.compile(r"^([a-zA-Z0-9_]+),(\d+),(\d+)(?:,\d+)?\t(?:warp|script)\t", re.MULTILINE)
    for txt_file in npc_dir.rglob("*.txt"):
        try:
            content = txt_file.read_text(encoding="utf-8", errors="ignore")
            for m in coord_re.finditer(content):
                mname, mx, my = m.group(1).lower(), int(m.group(2)), int(m.group(3))
                if mname not in discovered and 15 <= mx <= 280 and 15 <= my <= 280:
                    discovered[mname] = (mname, mx, my)
        except Exception:
            continue
    return discovered

# =====================================================================
# 4. CSV PARSING HELPERS
# =====================================================================
def detect_delimiter(filepath: str) -> str:
    with open(filepath, "r", encoding="utf-8-sig") as f:
        first_line = f.readline()
    return "\t" if "\t" in first_line else ","

def parse_map_and_cost(acq_str: str, ai_tier: str) -> tuple[str, str]:
    map_m = re.match(r"^([a-zA-Z0-9_]+)", acq_str.strip())
    cost_m = re.search(r"cost:\s*(cheap|normal|expensive)", acq_str, re.IGNORECASE)
    map_name = map_m.group(1).lower() if map_m else "prontera"
    if "op" in ai_tier.lower() or "tier_4" in ai_tier.lower():
        cost = "op"
    else:
        cost = cost_m.group(1).lower() if cost_m else "cheap"
    return map_name, cost

def normalize_tier(ai_tier: str) -> str:
    t = ai_tier.strip().lower()
    if "crap" in t or "cosmetic" in t:
        return "shadow_novice"
    if "tier_1" in t or "early" in t:
        return "early"
    if "tier_2" in t or "mid" in t:
        return "mid"
    if "tier_3" in t or "endgame" in t:
        return "endgame"
    if "tier_4" in t or "op" in t:
        return "legendary"
    return "general"

# =====================================================================
# 5. GEMINI GENERATION WITH CHECKPOINTING
# =====================================================================
def load_checkpoint() -> dict:
    if Path(CHECKPOINT_FILE).exists():
        with open(CHECKPOINT_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    return {"recipes": {}, "npcs": {}}

def save_checkpoint(data: dict):
    with open(CHECKPOINT_FILE, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)

def generate_zeny_recipes(
    client: genai.Client,
    rows: List[dict],
    valid_aegis: set[str],
    catalog_text: str,
    checkpoint: dict,
):
    pending = [r for r in rows if str(r["Item_ID"]) not in checkpoint["recipes"]]
    print(f"[Info] Total zeny_shop rows: {len(rows)} | Remaining to process: {len(pending)}")

    system_instruction = f"""You are a senior Ragnarok Online (rAthena Renewal) game economy designer.
Design high-Zeny shop entries where players pay a substantial amount of Zeny PLUS strictly ONE type of thematic ingredient.

RULES:
1. STRICTLY ONE INGREDIENT: Output ONLY ONE ingredient ('aegis_name' + 'amount') per item. Never include multiple ingredients.
2. STRICT WHITELIST: The 'aegis_name' MUST be copied EXACTLY from the provided valid item list below. NEVER invent or guess an AegisName.
3. THEMATIC MATCHING: Match the single ingredient to the map, item subtype (1hSword, 2hAxe, Staff, Armor, etc.), and AI_Reason:
   - Shadow/crap weapons/armors on fields/dungeons -> local monster drop from that field/dungeon (e.g., Worm_Peelings, Sticky_Mucus, Iron_Ore, Phracon, Emveretarcon, Shell, Gill) or base weapon/armor (Amount: 1).
   - Elemental staves (Golden Rod, Aqua, Crimson, Forest) -> matching elemental stones/gems (Wind_Of_Verdure, Crystal_Blue, Red_Blood, Green_Live) or gemstones.
   - Endgame/OP gear (Deflation Axe, Requiem Lance) -> high-tier ores/drops (Oridecon, Elunium, Gold, Rough_Oridecon).
4. HIGH ZENY SCALING (Zeny is the primary cost):
   - cost: cheap -> Zeny 150,000 - 450,000 (ingredient qty: 5-30, or 1 if base gear)
   - cost: normal -> Zeny 800,000 - 2,000,000 (ingredient qty: 10-50, or 1 if base gear)
   - cost: expensive -> Zeny 3,000,000 - 8,000,000 (ingredient qty: 10-50)
   - tier: Tier_4_OP_Quarantine -> Zeny 10,000,000 - 25,000,000 (ingredient qty: 20-80)

{catalog_text}
"""

    for i in range(0, len(pending), BATCH_SIZE):
        batch = pending[i : i + BATCH_SIZE]
        batch_payload = []
        for r in batch:
            _, cost_tag = parse_map_and_cost(r.get("acquisition_source", ""), r.get("AI_Tier", ""))
            batch_payload.append({
                "Item_ID": int(r["Item_ID"]),
                "Target_AegisName": r["AegisName"].strip(),
                "Name": r["Name"].strip(),
                "Archetype": r.get("AI_Archetype", "").strip(),
                "Lore_Theme": r.get("AI_Lore_Theme", "").strip(),
                "Tier": r.get("AI_Tier", "").strip(),
                "Cost_Bracket": cost_tag,
                "Map_And_Cost": r.get("acquisition_source", "").strip(),
                "Type_SubType": f"{r.get('Type', '')} / {r.get('SubType', '')}".strip(" /"),
                "Lore_Context": r.get("AI_Reason", "").strip(),
            })

        prompt = (
            "Generate the high-Zeny + single-ingredient barter recipes for these items. "
            "Ensure every single Item_ID in the input appears in the output:\n\n"
            + json.dumps(batch_payload, indent=2)
        )

        print(f"[Batch {i // BATCH_SIZE + 1}/{(len(pending) + BATCH_SIZE - 1) // BATCH_SIZE}] Requesting {len(batch)} zeny shop recipes...")

        for attempt in range(3):
            try:
                response = client.models.generate_content(
                    model=MODEL_NAME,
                    contents=prompt,
                    config=types.GenerateContentConfig(
                        system_instruction=system_instruction,
                        response_mime_type="application/json",
                        response_schema=BatchZenyResponse,
                        temperature=0.4,
                    ),
                )
                parsed = BatchZenyResponse.model_validate_json(response.text)
                recipe_map = {rec.item_id: rec for rec in parsed.recipes}

                for item_in in batch_payload:
                    iid = item_in["Item_ID"]
                    rec = recipe_map.get(iid)
                    cost_tag = item_in["Cost_Bracket"]
                    min_z, max_z = ZENY_RANGES.get(cost_tag, (150000, 450000))

                    if rec and rec.ingredient.aegis_name in valid_aegis:
                        ing_aegis = rec.ingredient.aegis_name
                        ing_amt = max(1, min(30000, rec.ingredient.amount))
                        zeny_val = max(min_z, min(max_z, rec.zeny))
                    else:
                        ing_aegis = "Oridecon" if cost_tag in ("expensive", "op") else "Phracon"
                        if ing_aegis not in valid_aegis:
                            ing_aegis = next(iter(valid_aegis))
                        ing_amt = 10
                        zeny_val = min_z

                    checkpoint["recipes"][str(iid)] = {
                        "Item_ID": iid,
                        "AegisName": item_in["Target_AegisName"],
                        "Zeny": zeny_val,
                        "RequiredItems": [{"Item": ing_aegis, "Amount": ing_amt}],
                    }

                save_checkpoint(checkpoint)
                break
            except Exception as e:
                print(f"  [Retry {attempt + 1}/3] Batch error: {e}")
                time.sleep(3 * (attempt + 1))

        time.sleep(SLEEP_BETWEEN_BATCHES)

def generate_sprite_themed_names(client: genai.Client, shop_summaries: List[dict], checkpoint: dict):
    missing = [s for s in shop_summaries if s["shop_id"] not in checkpoint["npcs"]]
    if not missing:
        return

    print(f"[Info] Generating sprite-themed NPC names for {len(missing)} shops...")
    prompt = (
        "Create a unique, lore-friendly Ragnarok Online NPC display name (STRICT MAX 23 characters so it "
        "never truncates in the RO client) for each shop. The name MUST match BOTH the NPC's assigned "
        "sprite visual appearance AND the map/gear they sell (e.g., if sprite is 4_M_BLACKSMITH -> "
        "'Forgemaster Borin', if 4_F_VALKYRIE -> 'Valkyrie Astraea', if 4_M_WIZARD -> 'Warlock Zephyr', "
        "if 4_M_ASSASSIN -> 'Shadow Broker Kael'):\n\n"
        + json.dumps(missing, indent=2)
    )
    response = client.models.generate_content(
        model=MODEL_NAME,
        contents=prompt,
        config=types.GenerateContentConfig(
            response_mime_type="application/json",
            response_schema=BatchNpcResponse,
            temperature=0.7,
        ),
    )
    parsed = BatchNpcResponse.model_validate_json(response.text)
    for npc in parsed.npcs:
        checkpoint["npcs"][npc.shop_id] = npc.npc_display_name.strip()[:23]
    save_checkpoint(checkpoint)

# =====================================================================
# 6. EXPORT RATHENA BARTER_ZENY.YML (VERSION 2)
# =====================================================================
def main():
    from dotenv import load_dotenv
    load_dotenv(SCRIPT_DIR / ".env")
    if not os.environ.get("GEMINI_API_KEY"):
        raise RuntimeError(f"GEMINI_API_KEY not found in environment or {SCRIPT_DIR / '.env'}")

    client = genai.Client()
    valid_aegis, catalog_text = load_server_items(ITEM_DB_PATHS)
    all_map_coords = discover_fallback_coords()

    delimiter = detect_delimiter(INPUT_CSV)
    rows = []

    with open(INPUT_CSV, "r", encoding="utf-8-sig") as f:
        reader = csv.DictReader(f, delimiter=delimiter)
        for row in reader:
            raw_id = str(row.get("Item_ID", "")).strip()
            # Skip summary/header rows like "AI_acquisition_detail: zeny_shop Count: 137"
            if not raw_id.isdigit():
                continue
            source_col = row.get("AI_acquisition_detail", "") + " " + row.get("acquisition_source", "")
            if "zeny_shop" not in source_col:
                continue
            rows.append(row)

    checkpoint = load_checkpoint()
    generate_zeny_recipes(client, rows, valid_aegis, catalog_text, checkpoint)

    # Group items by (map + tier) and pre-assign a sprite per shop
    shops: dict[str, dict] = {}
    verified_sprites = load_sprites_from_npc_hpp(SPRITE_DESCRIPTIONS)
    sprite_names = list(verified_sprites.keys())

    for r in rows:
        iid = str(r["Item_ID"]).strip()
        rec = checkpoint["recipes"].get(iid)
        if not rec:
            print(f"[Warn] Missing recipe for Item_ID {iid}, skipping.")
            continue

        map_name, _ = parse_map_and_cost(r.get("acquisition_source", ""), r.get("AI_Tier", ""))
        tier_slug = normalize_tier(r.get("AI_Tier", ""))
        shop_id = f"{map_name}_{tier_slug}"

        if shop_id not in shops:
            chosen_sprite = random.choice(sprite_names)
            shops[shop_id] = {
                "map": map_name,
                "tier": tier_slug,
                "sprite": chosen_sprite,
                "sprite_desc": verified_sprites[chosen_sprite],
                "items": [],
                "sample_names": [],
            }

        entry_idx = len(shops[shop_id]["items"])
        shops[shop_id]["items"].append({
            "Index": entry_idx,
            "Item": rec["AegisName"],
            "Zeny": rec["Zeny"],
            "RequiredItems": [
                {"Index": 0, "Item": rec["RequiredItems"][0]["Item"], "Amount": rec["RequiredItems"][0]["Amount"]}
            ],
        })
        if len(shops[shop_id]["sample_names"]) < 6:
            shops[shop_id]["sample_names"].append(r["Name"].strip())

    # Generate sprite-themed NPC names
    shop_summaries = [
        {
            "shop_id": sid,
            "map": info["map"],
            "tier": info["tier"],
            "assigned_sprite": info["sprite"],
            "sprite_appearance": info["sprite_desc"],
            "item_count": len(info["items"]),
            "sample_items": info["sample_names"],
        }
        for sid, info in sorted(shops.items())
    ]
    generate_sprite_themed_names(client, shop_summaries, checkpoint)

    # Build Version 2 BARTER_DB entries
    map_offsets: dict[str, int] = {}
    used_names: set[str] = set()
    body_entries = []

    for sid, info in sorted(shops.items()):
        mname = info["map"]
        if mname not in all_map_coords:
            print(f"[Warn] No coordinate preset for '{mname}', defaulting to prontera.")
        base_map, base_x, base_y = all_map_coords.get(mname, ("prontera", 150, 150))

        offset = map_offsets.get(base_map, 0)
        map_offsets[base_map] = offset + 1

        raw_npc_name = checkpoint["npcs"].get(sid, f"{mname.title()} Dealer")
        npc_name = raw_npc_name[:23]
        if npc_name in used_names:
            suffix = f" {offset + 1}"
            npc_name = f"{npc_name[:23 - len(suffix)]}{suffix}"
        used_names.add(npc_name)

        body_entries.append({
            "Name": npc_name,
            "Map": base_map,
            "X": base_x + (offset * 3),
            "Y": base_y,
            "Direction": random.choice(NPC_DIRECTIONS),
            "Sprite": info["sprite"],
            "Items": info["items"],
        })

    Path(OUTPUT_BARTER_YML).parent.mkdir(parents=True, exist_ok=True)
    barter_yml_data = {
        "Header": {
            "Type": "BARTER_DB",
            "Version": 2,
        },
        "Body": body_entries,
    }

    with open(OUTPUT_BARTER_YML, "w", encoding="utf-8") as f:
        yaml.safe_dump(barter_yml_data, f, sort_keys=False, default_flow_style=False)

    total_written = sum(len(entry["Items"]) for entry in body_entries)
    print("\n========================================================")
    print(f"SUCCESS! Input rows: {len(rows)} | Exported items: {total_written}")
    print(f"Generated {len(body_entries)} Version 2 zeny-barter NPCs in {OUTPUT_BARTER_YML}:")
    for entry in body_entries:
        print(f"  - {entry['Name']} ({entry['Map']} {entry['X']},{entry['Y']} | {entry['Sprite']}): {len(entry['Items'])} items")

if __name__ == "__main__":
    main()
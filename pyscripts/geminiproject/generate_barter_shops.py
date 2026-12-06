import csv
import json
import os
import random
import re
import time
from pathlib import Path
from typing import List, Optional

import yaml
from google import genai
from google.genai import types
from pydantic import BaseModel, Field

# =====================================================================
# 1. CONFIGURATION
# =====================================================================
SCRIPT_DIR = Path(__file__).resolve().parent
SERVER_ROOT = SCRIPT_DIR.parents[1]  # Resolves to ...\Rathena\Server

INPUT_CSV = str(SCRIPT_DIR / "input_csv" / "barter_input.csv")
CHECKPOINT_FILE = str(SCRIPT_DIR / "barter_checkpoint.json")
OUTPUT_BARTER_YML = str(SCRIPT_DIR / "barter.yml")

# Paths to your rAthena item_db files (used to whitelist valid AegisNames)
ITEM_DB_PATHS = [
    str(SERVER_ROOT / "db/re/item_db_etc.yml"),
    str(SERVER_ROOT / "db/re/item_db_usable.yml"),
    str(SERVER_ROOT / "db/re/item_db_equip.yml"),
    # str(SERVER_ROOT / "db/import/item_db.yml"),
]
# Gemini settings
MODEL_NAME = "gemini-3.5-flash-lite"
BATCH_SIZE = 20               # Number of target items per API request
SLEEP_BETWEEN_BATCHES = 1.5   # Seconds (increase to ~4.0 if hitting free-tier RPM limits)

# List of rAthena NPC sprite constants for random assignment
NPC_SPRITES = [
    "4_M_MERCHANT",
    "4_F_01",
    "4_M_04",
    "4_F_CAPTAIN",
    "4_M_BARBER",
    "4_F_JOB_BLACKSMITH",
    "4_M_SAGE_A",
    "4_F_SISTER",
    "4_M_ALCHE_A",
    "4_F_KAFRA1",
    "4_M_ORIENT01",
    "4_F_ORIENT02",
    "4_M_RACHMAN1",
    "4_F_NOVICE",
    "4_M_MANAGER",
]

NPC_DIRECTIONS = ["South", "SouthWest", "SouthEast", "East", "West"]

# Standard walkable coordinates per town (map_name, base_x, base_y)
TOWN_COORDS = {
    "prontera":    ("prontera", 146, 173),
    "geffen":      ("geffen", 124, 65),
    "izlude":      ("izlude", 122, 114),
    "alberta":     ("alberta", 107, 60),
    "jawaii":      ("jawaii", 204, 290),
    "amatsu":      ("amatsu", 197, 83),
    "yuno":        ("yuno", 152, 187),
    "payon":       ("payon", 173, 102),
    "morocc":      ("morocc", 152, 97),
    "aldebaran":   ("aldebaran", 134, 119),
    "comodo":      ("comodo", 195, 148),
    "gonryun":     ("gonryun", 159, 116),
    "louyang":     ("louyang", 217, 104),
    "ayothaya":    ("ayothaya", 149, 118),
    "einbroch":    ("einbroch", 232, 198),
    "lighthalzen": ("lighthalzen", 158, 94),
    "hugel":       ("hugel", 95, 145),
    "rachel":      ("rachel", 125, 116),
    "veins":       ("veins", 208, 128),
    "malangdo":    ("malangdo", 175, 134),
    "mora":        ("mora", 112, 97),
    "eclage":      ("eclage", 275, 315),
    "brasilis":    ("brasilis", 195, 217),
    "dewata":      ("dewata", 198, 182),
    "malaya":      ("malaya", 225, 204),
}

ZENY_RANGES = {
    "cheap":     (10000, 50000),
    "normal":    (100000, 300000),
    "expensive": (500000, 1500000),
}

# =====================================================================
# 2. PYDANTIC SCHEMAS FOR STRUCTURED GEMINI OUTPUT
# =====================================================================
class IngredientSpec(BaseModel):
    aegis_name: str = Field(description="Exact AegisName from the provided valid item list.")
    amount: int = Field(description="Quantity required (1 for base equipment evolutions, 1-150 for materials).")

class BarterRecipe(BaseModel):
    item_id: int = Field(description="Exact Item_ID from the input row.")
    target_aegis: str = Field(description="Exact AegisName of the item being sold.")
    zeny: int = Field(description="Zeny cost matching the item's cost tier.")
    ingredients: List[IngredientSpec] = Field(
        min_length=1,
        max_length=5,
        description="1 to 5 valid ingredients (can include base equipment + thematic monster drops/gems)."
    )

class BatchRecipeResponse(BaseModel):
    recipes: List[BarterRecipe]

class ShopNpcProfile(BaseModel):
    shop_id: str
    npc_display_name: str = Field(
        description="Unique, lore-friendly Ragnarok NPC name & title (max 23 chars for RO client), e.g. 'Archmage Vaelen' or 'Armorer Cedric'."
    )

class BatchNpcResponse(BaseModel):
    npcs: List[ShopNpcProfile]

# =====================================================================
# 3. LOAD SERVER ITEM_DB WHITELIST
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
        print("[Warn] No item_db files loaded! Using minimal fallback whitelist.")
        fallback = [
            "Jellopy", "Sticky_Mucus", "Feather_Of_Birds", "Clover", "Four_Leaf_Clover",
            "Oridecon", "Elunium", "Gold", "Silver_Bullion", "Steel", "Iron",
            "Blue_Gemstone", "Red_Gemstone", "Yellow_Gemstone", "Yggdrasil_Leaf",
            "Yggdrasil_Seed", "Poring_Coin", "Coagulated_Spell", "Temporal_Crystal",
            "Old_Magic_Book", "Brigan", "Cyfar", "Pearl", "Witherless_Rose",
            "Cat_Hairband", "Boots_", "Shoes_", "Earring_", "Ring_", "Brooch_",
            "Cap_", "Hat_", "Ribbon_", "Sunglasses", "Glasses", "Mantle_",
        ]
        valid_aegis.update(fallback)
        etc_list = fallback

    catalog_text = (
        "=== VALID ETC ITEMS ===\n" + ", ".join(etc_list[:1500]) + "\n\n"
        "=== VALID USABLE/GEMS ===\n" + ", ".join(usable_list[:400]) + "\n\n"
        "=== VALID BASE EQUIPMENT FOR EVOLUTIONS ===\n" + ", ".join(equip_list[:1200])
    )
    print(f"[Info] Loaded {len(valid_aegis)} valid AegisNames from server item_db.")
    return valid_aegis, catalog_text

# =====================================================================
# 4. CSV PARSING & PROGRESSION LINK DETECTION
# =====================================================================
def detect_delimiter(filepath: str) -> str:
    with open(filepath, "r", encoding="utf-8-sig") as f:
        first_line = f.readline()
    return "\t" if "\t" in first_line else ","

def parse_acquisition(acq_str: str) -> tuple[str, str]:
    town_m = re.match(r"^([a-zA-Z0-9_]+)", acq_str.strip())
    cost_m = re.search(r"cost:\s*(cheap|normal|expensive)", acq_str, re.IGNORECASE)
    town = town_m.group(1).lower() if town_m else "prontera"
    cost = cost_m.group(1).lower() if cost_m else "cheap"
    return town, cost

def normalize_tier(ai_tier: str) -> str:
    t = ai_tier.strip().lower()
    if "crap" in t or "cosmetic" in t:
        return "cosmetic"
    if "tier_1" in t or "early" in t:
        return "early"
    if "tier_2" in t or "mid" in t:
        return "mid"
    if "tier_3" in t or "endgame" in t:
        return "endgame"
    return "general"

def find_prerequisite_item(row: dict, all_by_name: dict[str, str]) -> Optional[str]:
    name = row["Name"].strip()
    replacements = [
        ("Greater ", "Intermediate "),
        ("Intermediate ", "Lesser "),
        ("Second Place", "Third Place"),
        ("First Place", "Second Place"),
    ]
    for target_prefix, prev_prefix in replacements:
        if target_prefix in name:
            candidate = name.replace(target_prefix, prev_prefix, 1).lower()
            if candidate in all_by_name:
                return all_by_name[candidate]
    return None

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

def generate_recipes_with_gemini(
    client: genai.Client,
    rows: List[dict],
    all_by_name: dict[str, str],
    valid_aegis: set[str],
    catalog_text: str,
    checkpoint: dict,
):
    pending = [r for r in rows if str(r["Item_ID"]) not in checkpoint["recipes"]]
    print(f"[Info] Total barter_town rows: {len(rows)} | Remaining to process: {len(pending)}")

    system_instruction = f"""You are a senior Ragnarok Online (rAthena Renewal) game economy designer.
Create lore-accurate, balanced Barter Shop recipes for each target item.

RULES:
1. STRICT WHITELIST: Every ingredient 'aegis_name' MUST be copied EXACTLY from the provided valid item list below. NEVER invent or guess an AegisName.
2. CREATIVE EQUIPMENT EVOLUTION: Whenever logical, require 1 base piece of equipment (Amount: 1) that evolves into the target gear (e.g., Boots_ -> Shoes_Of_Judgement, Earring_ -> Earring_Of_Sarah_L, Cat_Hairband -> C_CatEars_Cyber_HeadP, Sunglasses -> C_New_Wave_Sunglass, Temporal_Int_Boots -> Modified_Int_Boots), paired with 1-3 thematic monster drops/ores/gems.
3. FORCED PREREQUISITES: If a row specifies 'Forced_Prerequisite_Aegis', you MUST include that exact item with Amount: 1 as the FIRST ingredient.
4. LORE & REASON MATCHING: Read 'AI_Lore_Theme', 'acquisition_source' (town & cost), and 'AI_Reason'. Match drops to the lore context (e.g., Old Glast Heim -> Temporal_Crystal / Coagulated_Spell; Last Room -> Broken_Chip / Old_Fuel_Tank / Iron; Illusion OS -> Cor_Core / Illusion_Stone / Oridecon / Elunium; Doram/Alberta/Izlude -> coastal/nature drops).
5. ECONOMY SCALING:
   - cost: cheap -> Zeny 10,000-50,000; 2-3 common drops (10-50 qty) or 1 base equip + 1-2 drops.
   - cost: normal -> Zeny 100,000-300,000; 3-4 mid-tier drops/ores/base equip (15-60 qty).
   - cost: expensive -> Zeny 500,000-1,500,000; 4-5 high-tier drops, Oridecon/Elunium, gemstones, or base equipment (10-100 qty).
6. MAX INGREDIENTS: Between 1 and 5 ingredients per recipe (rAthena hard limit is 5).

{catalog_text}
"""

    for i in range(0, len(pending), BATCH_SIZE):
        batch = pending[i : i + BATCH_SIZE]
        batch_payload = []
        for r in batch:
            prereq = find_prerequisite_item(r, all_by_name)
            batch_payload.append({
                "Item_ID": int(r["Item_ID"]),
                "Target_AegisName": r["AegisName"].strip(),
                "Name": r["Name"].strip(),
                "Archetype": r["AI_Archetype"].strip(),
                "Lore_Theme": r["AI_Lore_Theme"].strip(),
                "Tier": r["AI_Tier"].strip(),
                "Town_And_Cost": r["acquisition_source"].strip(),
                "Lore_Context": r["AI_Reason"].strip(),
                "Forced_Prerequisite_Aegis": prereq,
            })

        prompt = (
            "Generate the barter recipes for these items. Ensure every single Item_ID in the input "
            "appears in the output with valid AegisNames from your catalog:\n\n"
            + json.dumps(batch_payload, indent=2)
        )

        print(f"[Batch {i // BATCH_SIZE + 1}/{(len(pending) + BATCH_SIZE - 1) // BATCH_SIZE}] Requesting {len(batch)} recipes...")

        for attempt in range(3):
            try:
                response = client.models.generate_content(
                    model=MODEL_NAME,
                    contents=prompt,
                    config=types.GenerateContentConfig(
                        system_instruction=system_instruction,
                        response_mime_type="application/json",
                        response_schema=BatchRecipeResponse,
                        temperature=0.4,
                    ),
                )
                parsed = BatchRecipeResponse.model_validate_json(response.text)
                recipe_map = {rec.item_id: rec for rec in parsed.recipes}

                for item_in in batch_payload:
                    iid = item_in["Item_ID"]
                    rec = recipe_map.get(iid)
                    clean_ings = []

                    prereq = item_in["Forced_Prerequisite_Aegis"]
                    if prereq and prereq in valid_aegis:
                        clean_ings.append({"Item": prereq, "Amount": 1})

                    if rec:
                        for ing in rec.ingredients:
                            if ing.aegis_name in valid_aegis and all(x["Item"] != ing.aegis_name for x in clean_ings):
                                amt = max(1, min(30000, ing.amount))
                                clean_ings.append({"Item": ing.aegis_name, "Amount": amt})

                    if not clean_ings:
                        fallback_mat = "Oridecon" if "expensive" in item_in["Town_And_Cost"] else "Jellopy"
                        if fallback_mat not in valid_aegis:
                            fallback_mat = next(iter(valid_aegis))
                        clean_ings.append({"Item": fallback_mat, "Amount": 10})

                    _, cost_tag = parse_acquisition(item_in["Town_And_Cost"])
                    min_z, max_z = ZENY_RANGES.get(cost_tag, (10000, 50000))
                    zeny_val = rec.zeny if rec else min_z
                    zeny_val = max(min_z, min(max_z, zeny_val))

                    checkpoint["recipes"][str(iid)] = {
                        "Item_ID": iid,
                        "AegisName": item_in["Target_AegisName"],
                        "Zeny": zeny_val,
                        "RequiredItems": clean_ings[:5],
                    }

                save_checkpoint(checkpoint)
                break
            except Exception as e:
                print(f"  [Retry {attempt + 1}/3] Batch error: {e}")
                time.sleep(3 * (attempt + 1))

        time.sleep(SLEEP_BETWEEN_BATCHES)

def generate_npc_names(client: genai.Client, shop_summaries: List[dict], checkpoint: dict):
    missing = [s for s in shop_summaries if s["shop_id"] not in checkpoint["npcs"]]
    if not missing:
        return

    print(f"[Info] Generating lore-friendly NPC names for {len(missing)} shops...")
    prompt = (
        "Create a unique, lore-friendly Ragnarok Online NPC display name (23 characters max so it doesn't "
        "truncate in the RO client, e.g. 'Archmage Vaelen', 'Smithing Master Borin', 'Lady Seraphina') "
        "for each barter shop based on its town, tier, and sample items sold:\n\n"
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
        # Enforce rAthena 23-character NPC name limit
        checkpoint["npcs"][npc.shop_id] = npc.npc_display_name.strip()[:23]
    save_checkpoint(checkpoint)

# =====================================================================
# 6. EXPORT RATHENA BARTER.YML (VERSION 2)
# =====================================================================
def main():
    from dotenv import load_dotenv
    load_dotenv(SCRIPT_DIR / ".env")
    if not os.environ.get("GEMINI_API_KEY"):
        raise RuntimeError(f"GEMINI_API_KEY not found in environment or {SCRIPT_DIR / '.env'}")

    client = genai.Client()
    valid_aegis, catalog_text = load_server_items(ITEM_DB_PATHS)

    delimiter = detect_delimiter(INPUT_CSV)
    rows = []
    all_by_name = {}

    with open(INPUT_CSV, "r", encoding="utf-8-sig") as f:
        reader = csv.DictReader(f, delimiter=delimiter)
        for row in reader:
            source_col = row.get("AI_acquisition_detail", "") + " " + row.get("acquisition_source", "")
            if "barter_town" not in source_col:
                continue
            rows.append(row)
            all_by_name[row["Name"].strip().lower()] = row["AegisName"].strip()

    checkpoint = load_checkpoint()
    generate_recipes_with_gemini(client, rows, all_by_name, valid_aegis, catalog_text, checkpoint)

    # Group items by (town + tier)
    shops: dict[str, dict] = {}
    for r in rows:
        iid = str(r["Item_ID"])
        rec = checkpoint["recipes"].get(iid)
        if not rec:
            print(f"[Warn] Missing recipe for Item_ID {iid}, skipping.")
            continue

        town, _ = parse_acquisition(r["acquisition_source"])
        tier_slug = normalize_tier(r["AI_Tier"])
        shop_id = f"{town}_{tier_slug}"

        if shop_id not in shops:
            shops[shop_id] = {
                "town": town,
                "tier": tier_slug,
                "items": [],
                "sample_names": [],
            }

        entry_idx = len(shops[shop_id]["items"])
        item_block = {
            "Index": entry_idx,
            "Item": rec["AegisName"],
        }
        if rec["Zeny"] > 0:
            item_block["Zeny"] = rec["Zeny"]
        item_block["RequiredItems"] = [
            {"Index": idx, "Item": ing["Item"], "Amount": ing["Amount"]}
            for idx, ing in enumerate(rec["RequiredItems"])
        ]

        shops[shop_id]["items"].append(item_block)
        if len(shops[shop_id]["sample_names"]) < 6:
            shops[shop_id]["sample_names"].append(r["Name"].strip())

    # Generate unique lore-friendly NPC names per shop
    shop_summaries = [
        {
            "shop_id": sid,
            "town": info["town"],
            "tier": info["tier"],
            "item_count": len(info["items"]),
            "sample_items": info["sample_names"],
        }
        for sid, info in sorted(shops.items())
    ]
    generate_npc_names(client, shop_summaries, checkpoint)

    # Build Version 2 BARTER_DB entries
    town_offsets: dict[str, int] = {}
    used_names: set[str] = set()
    body_entries = []

    for sid, info in sorted(shops.items()):
        town = info["town"]
        base_map, base_x, base_y = TOWN_COORDS.get(town, ("prontera", 150, 150))
        offset = town_offsets.get(base_map, 0)
        town_offsets[base_map] = offset + 1

        # Guarantee unique NPC Name in Version 2 barter.yml
        raw_npc_name = checkpoint["npcs"].get(sid, f"{town.title()} {info['tier'].title()}")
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
            "Sprite": random.choice(NPC_SPRITES),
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
    print(f"Generated {len(body_entries)} Version 2 barter NPCs in {OUTPUT_BARTER_YML}:")
    for entry in body_entries:
        print(f"  - {entry['Name']} ({entry['Map']} {entry['X']},{entry['Y']} | {entry['Sprite']}): {len(entry['Items'])} items")

if __name__ == "__main__":
    main()
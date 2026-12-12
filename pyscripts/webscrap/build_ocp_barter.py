import csv
import glob
import os
import re
import yaml

# --- CONFIGURATION ---
RATHENA_ROOT = r"C:\Users\nabil\3D Objects\Rathena\Server"
DB_RE_PATH = os.path.join(RATHENA_ROOT, "db", "re")
NPC_PATH = os.path.join(RATHENA_ROOT, "npc")
WEB_SCRAP_DIR = os.path.join(RATHENA_ROOT, "pyscripts", "webscrap")

CLASSIFIED_CSV = os.path.join(WEB_SCRAP_DIR, "gemini_classified_results.csv")
REF_CSV = os.path.join(WEB_SCRAP_DIR, "gemini_batches", "dungeon_mvp_db_reference.csv")
CONSUMABLES_CSV = os.path.join(WEB_SCRAP_DIR, "input", "ocp_consumables_misc.csv")

ENRICHED_OUT_CSV = os.path.join(WEB_SCRAP_DIR, "ocp_equip_final_enriched.csv")
BARTER_YML_OUT = os.path.join(RATHENA_ROOT, "db", "import", "barter_ocp.yml")

# Zeny & Material Scaling by Tier (Max Tier = S)
TIER_PRICING = {
    "C": {"zeny": 1_000_000,  "mob_qty": 30,  "mvp_qty": 0},
    "B": {"zeny": 5_000_000,  "mob_qty": 60,  "mvp_qty": 0},
    "A": {"zeny": 20_000_000, "mob_qty": 100, "mvp_qty": 0},
    "S": {"zeny": 60_000_000, "mob_qty": 150, "mvp_qty": 5},
}

# Izlude Coastal Loot Pool for Consumables & Misc Barter
IZLUDE_LOOT_POOL = [
    ("Tentacle", 15),
    ("Sticky_Webfoot", 15),
    ("Clam_Shell", 15),
    ("Sharp_Scale", 15),
    ("Gill", 15),
    ("Fin", 10),
]

# Valid sprites from e_job_types (without JT_ prefix) paired per dungeon theme
DUNGEON_SPRITES = {
    "Prontera Culvert":      ("4_M_JOB_KNIGHT1",  "4_F_JOB_KNIGHT"),
    "Payon Cave":            ("1_M_PAY_ELDER",    "4_F_MUNAK"),
    "Ant Hell":              ("4_M_MOC_SOLDIER",  "4_F_DESERT"),
    "Orc Dungeon":           ("4_ORCWARRIOR",     "4_ORCLADY"),
    "Byalan Island":         ("4_M_SEAMAN",       "4_F_STARFISHGIRL"),
    "Sunken Ship":           ("4W_SAILOR",        "4_M_DRAKE"),
    "Pyramid":               ("1_M_MOC_LORD",     "4_F_GENIE"),
    "Sphinx":                ("4_M_DST_MASTER",   "4_F_DST_GRAND"),
    "Toy Factory":           ("4_M_SANTA",        "4_F_CLOCKDOLL"),
    "Mjolnir Dead Pit":      ("4_M_EINMINER",     "4_M_DWARF"),
    "Einbroch Mine Dungeon": ("4_M_EINCPTMINER",  "4_M_REPAIR"),
    "Clock Tower":           ("4_M_ALCHE_C",      "4_ALIZA"),
    "Geffen Dungeon":        ("2_M_SAGE_B",       "2_F_MAGICMASTER"),
    "Glast Heim":            ("4_M_KY_KNT",       "4_F_KHALITZBURG"),
    "Magma Dungeon":         ("4_M_JOB_BLACKSMITH","4_F_JOB_BLACKSMITH"),
    "Juperos Ruins":         ("4_LGTSCIENCE",     "4_F_CHARLESTON01"),
    "Kiel Robot Factory":    ("4_M_KHKIEL",       "4_ALICE"),
    "Rachel Sanctuary":      ("4_M_RACHMAN1",     "4_F_ARUNA_POP"),
    "Odin Temple":           ("4_M_CRU_KNT",      "4_F_VALKYRIE"),
    "Abyss Lake Dungeon":    ("4_M_DRAGONHAT",    "4_F_DRAGONHAT"),
    "Thanatos Tower":        ("4_TOWER_01",       "4_TOWER_02"),
    "Nidhoggur's Dungeon":   ("4_F_NYDHOG",       "4_F_NYDHOG2"),
    "Scaraba Hall":          ("4_M_MAN_GALTUN",   "4_F_MORAFINE1"),
    "Nameless Island Abbey": ("4_M_DARKPRIEST",   "4_F_NFDEADKAFRA"),
    "Thor Volcano":          ("4_M_RASWORD",      "4_F_HIMEL"),
    "Bio Laboratory":        ("4_M_SCIENCE",      "4_F_SCIENCE"),
}


def load_all_items(db_re_path):
    """Loads Id -> {id, aegis, name, type, locations} across all item_db files."""
    by_id = {}
    for fname in ["item_db_equip.yml", "item_db_usable.yml", "item_db_etc.yml"]:
        fpath = os.path.join(db_re_path, fname)
        if not os.path.exists(fpath):
            continue
        with open(fpath, "r", encoding="utf-8") as f:
            data = yaml.safe_load(f) or {}
            for entry in data.get("Body", []):
                iid = int(entry.get("Id", 0))
                if iid:
                    by_id[iid] = {
                        "id": iid,
                        "aegis": entry.get("AegisName", ""),
                        "name": entry.get("Name", ""),
                        "type": entry.get("Type", ""),
                        "locations": entry.get("Locations") or {},
                    }
    return by_id


def scan_warp_destinations(npc_path):
    """Scans warps/*.txt to find valid walkable arrival coordinates (x, y) for each dungeon map."""
    map_coords = {}
    warp_re = re.compile(
        r"^[a-zA-Z0-9_@]+,\d+,\d+,\d+\s+warp\s+[^\t]+\t\d+,\d+,([a-zA-Z0-9_@]+),(\d+),(\d+)",
        re.MULTILINE,
    )
    for folder in ["pre-re", "re"]:
        warps_dir = os.path.join(npc_path, folder, "warps")
        if not os.path.exists(warps_dir):
            continue
        for txt_file in glob.glob(os.path.join(warps_dir, "**", "*.txt"), recursive=True):
            with open(txt_file, "r", encoding="utf-8", errors="ignore") as f:
                content = f.read()
            for m in warp_re.finditer(content):
                dest_map = m.group(1).lower()
                dest_x = int(m.group(2))
                dest_y = int(m.group(3))
                if dest_map not in map_coords and dest_x > 0 and dest_y > 0:
                    map_coords[dest_map] = (dest_x, dest_y)
    return map_coords


def parse_ref_entries(raw_text):
    pattern = re.compile(r"\[ID:(\d+)\s*/\s*([A-Za-z0-9_]+)\]\s*\(([0-9.]+)%")
    return [(int(m.group(1)), m.group(2), float(m.group(3))) for m in pattern.finditer(raw_text or "")]


def load_dungeon_reference(ref_csv_path):
    dungeons = {}
    with open(ref_csv_path, "r", encoding="utf-8-sig") as f:
        for row in csv.DictReader(f):
            d_name = row["dungeon_name"].strip()
            mats = parse_ref_entries(row.get("top_etc_materials_with_id_aegis", ""))
            mvp_drops = parse_ref_entries(row.get("mvp_details_with_id_aegis", ""))

            filtered_mats = [m for m in mats if m[1] not in ("Jellopy", "Empty_Bottle", "Garlet", "Scell")]
            if not filtered_mats:
                filtered_mats = mats or [(909, "Jellopy", 70.0)]

            mvp_drop = mvp_drops[0] if mvp_drops else (607, "Yggdrasilberry", 10.0)

            dungeons[d_name] = {
                "rank": int(row["rank"]),
                "name": d_name,
                "entrance_map": row["db_entrance_map"].strip().lower(),
                "materials": filtered_mats,
                "mvp_drop": mvp_drop,
            }
    return dungeons


def is_weapon_or_armor(item_info):
    itype = item_info.get("type", "")
    locs = item_info.get("locations", {})
    if itype == "Weapon":
        return True
    head_or_acc = {"Head_Top", "Head_Mid", "Head_Low", "Right_Accessory", "Left_Accessory", "Both_Accessory"}
    return not any(k in locs for k in head_or_acc)


def main():
    items_by_id = load_all_items(DB_RE_PATH)
    dungeon_ref = load_dungeon_reference(REF_CSV)
    warp_coords = scan_warp_destinations(NPC_PATH)

    equip_entries = []
    izlude_item_ids = set()

    with open(CLASSIFIED_CSV, "r", encoding="utf-8-sig") as f:
        for row in csv.DictReader(f):
            iid = int(row["item_id"])
            info = items_by_id.get(iid)
            if not info:
                print(f"[!] Warning: Item ID {iid} not found in local item_db, skipping.")
                continue

            # Route non-equipment (Consumables, Blacksmith Blessing, Bloody Branch, etc.) to Izlude
            if info["type"] not in ("Weapon", "Armor"):
                izlude_item_ids.add(iid)
                continue

            tier = row["tier"].strip().upper()
            d_name = row["assigned_dungeon"].strip()
            if d_name not in dungeon_ref:
                d_name = "Glast Heim"

            d_cfg = dungeon_ref[d_name]
            price_cfg = TIER_PRICING.get(tier, TIER_PRICING["B"])

            mat_pool = d_cfg["materials"][:3]
            chosen_mat_id, chosen_mat_aegis, chosen_mat_pct = mat_pool[iid % len(mat_pool)]

            mob_qty = price_cfg["mob_qty"]
            if chosen_mat_pct < 10.0:
                mob_qty = max(10, mob_qty // 3)
            elif chosen_mat_pct < 20.0:
                mob_qty = max(15, mob_qty // 2)

            mvp_id, mvp_aegis, _ = d_cfg["mvp_drop"]
            mvp_qty = price_cfg["mvp_qty"]

            equip_entries.append({
                "item_id": iid,
                "aegis_name": info["aegis"],
                "item_name": info["name"],
                "type": info["type"],
                "is_main_gear": is_weapon_or_armor(info),
                "tier": tier,
                "dungeon_rank": d_cfg["rank"],
                "assigned_dungeon": d_name,
                "entrance_map": d_cfg["entrance_map"],
                "zeny_cost": price_cfg["zeny"],
                "mob_mat_id": chosen_mat_id,
                "mob_mat_aegis": chosen_mat_aegis,
                "mob_mat_qty": mob_qty,
                "mvp_mat_id": mvp_id if mvp_qty > 0 else "",
                "mvp_mat_aegis": mvp_aegis if mvp_qty > 0 else "",
                "mvp_mat_qty": mvp_qty,
                "reason": row.get("reason", ""),
            })

    if os.path.exists(CONSUMABLES_CSV):
        with open(CONSUMABLES_CSV, "r", encoding="utf-8-sig") as f:
            for row in csv.DictReader(f):
                if row.get("item_id"):
                    izlude_item_ids.add(int(row["item_id"]))

    equip_entries.sort(key=lambda x: (x["dungeon_rank"], x["tier"], x["item_id"]))
    if equip_entries:
        with open(ENRICHED_OUT_CSV, "w", newline="", encoding="utf-8-sig") as f:
            writer = csv.DictWriter(f, fieldnames=list(equip_entries[0].keys()))
            writer.writeheader()
            writer.writerows(equip_entries)
        print(f"Exported {len(equip_entries)} enriched equipment rows to {ENRICHED_OUT_CSV}")

    # Build BARTER_DB Version 2 directly with Map, X, Y, Direction, Sprite
    os.makedirs(os.path.dirname(BARTER_YML_OUT), exist_ok=True)
    barter_shops = []

    # 1. Single Izlude Consumables & Misc Barter NPC
    izlude_shop_items = []
    for idx, iid in enumerate(sorted(izlude_item_ids)):
        info = items_by_id.get(iid)
        if not info:
            continue
        loot_aegis, loot_qty = IZLUDE_LOOT_POOL[iid % len(IZLUDE_LOOT_POOL)]
        izlude_shop_items.append({
            "Index": idx,
            "Item": info["aegis"],
            "Zeny": 250000,
            "RequiredItems": [{"Index": 0, "Item": loot_aegis, "Amount": loot_qty}],
        })

    if izlude_shop_items:
        barter_shops.append({
            "Name": "OCP Supply Quartermaster",
            "Map": "izlude",
            "X": 132,
            "Y": 148,
            "Direction": "SouthEast",
            "Sprite": "4_M_ALCHE_A",
            "Items": izlude_shop_items,
        })

    # 2. 26 Dungeon Equipment Barter NPCs (1 or 2 side-by-side NPCs per dungeon)
    by_dungeon = {}
    for e in equip_entries:
        by_dungeon.setdefault(e["assigned_dungeon"], []).append(e)

    for d_cfg in sorted(dungeon_ref.values(), key=lambda d: d["rank"]):
        d_name = d_cfg["name"]
        d_items = by_dungeon.get(d_name, [])
        if not d_items:
            continue

        ent_map = d_cfg["entrance_map"]
        base_x, base_y = warp_coords.get(ent_map, (50, 50))
        sprite_1, sprite_2 = DUNGEON_SPRITES.get(d_name, ("4_M_KY_KNT", "4_F_VALKYRIE"))

        if len(d_items) > 25:
            splits = [
                (f"{d_name} Armory", sprite_1, 2, [x for x in d_items if x["is_main_gear"]]),
                (f"{d_name} Relics", sprite_2, 4, [x for x in d_items if not x["is_main_gear"]]),
            ]
        else:
            splits = [(f"{d_name} Outfitter", sprite_1, 2, d_items)]

        for npc_name, sprite, x_offset, sub_items in splits:
            if not sub_items:
                continue
            yml_items = []
            for idx, item in enumerate(sub_items):
                req = [{"Index": 0, "Item": item["mob_mat_aegis"], "Amount": item["mob_mat_qty"]}]
                if item["mvp_mat_qty"] > 0 and item["mvp_mat_aegis"]:
                    req.append({"Index": 1, "Item": item["mvp_mat_aegis"], "Amount": item["mvp_mat_qty"]})
                yml_items.append({
                    "Index": idx,
                    "Item": item["aegis_name"],
                    "Zeny": item["zeny_cost"],
                    "RequiredItems": req,
                })

            barter_shops.append({
                "Name": npc_name,
                "Map": ent_map,
                "X": base_x + x_offset,
                "Y": base_y,
                "Direction": "South",
                "Sprite": sprite,
                "Items": yml_items,
            })

    barter_doc = {
        "Header": {"Type": "BARTER_DB", "Version": 2},
        "Body": barter_shops,
    }
    with open(BARTER_YML_OUT, "w", encoding="utf-8") as yf:
        yaml.safe_dump(barter_doc, yf, sort_keys=False, default_flow_style=False)

    print(f"Generated {len(barter_shops)} Version 2 barter NPCs directly in {BARTER_YML_OUT}")


if __name__ == "__main__":
    main()
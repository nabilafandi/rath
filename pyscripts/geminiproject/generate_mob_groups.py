import csv
import os
import re
import yaml

# --- CONFIGURATION ---
INPUT_FILE = "pyscripts/geminiproject/input_csv/mob_spread_result.csv"  # Supports tab- or comma-delimited
RATHENA_DIR = "."  # Path to your rAthena root folder
MODE = "re"  # "re" or "pre-re"
START_CONST_ID = 10000  # Starting numeric ID for custom IG_* constants
SCALE_WITH_SERVER_RATE = True  # True = affected by drops.conf; False = flat StealProtected: true

BASE_MOB_DB = os.path.join(RATHENA_DIR, "db", MODE, "mob_db.yml")
IMPORT_CONST = os.path.join(RATHENA_DIR, "db", "import", "const.yml")
IMPORT_ITEM_GROUP = os.path.join(RATHENA_DIR, "db", "import", "item_group_db.yml")
IMPORT_MOB_DB = os.path.join(RATHENA_DIR, "db", "import", "mob_db.yml")


def sanitize_aegis(name):
    """Ensure valid rAthena constant characters (alphanumeric + underscore)."""
    return re.sub(r"[^A-Za-z0-9_]", "_", name.strip()).upper()


def load_base_mobs(path):
    """Load base mob_db.yml keyed by Mob ID to preserve existing normal Drops."""
    mobs = {}
    if not os.path.exists(path):
        print(f"Warning: {path} not found. Generated mob_db.yml will only contain custom group drops.")
        return mobs
    with open(path, "r", encoding="utf-8") as f:
        data = yaml.safe_load(f) or {}
    for entry in data.get("Body", []):
        mobs[entry["Id"]] = entry
    return mobs


def parse_spread_file(path):
    """Group rows by Mob_ID / Mob_Aegis. Auto-detects tab vs comma delimiter."""
    mob_items = {}
    with open(path, "r", encoding="utf-8") as f:
        sample = f.read(2048)
        f.seek(0)
        dialect = csv.Sniffer().sniff(sample, delimiters="\t,")
        reader = csv.reader(f, dialect)

        for row in reader:
            if not row or len(row) < 16:
                continue
            if not row[0].strip().isdigit():
                continue

            item_aegis = row[1].strip()
            mob_id = int(row[8].strip())
            mob_aegis = row[9].strip()
            rate = int(row[15].strip())  # 1/10000 scale (e.g., 41 = 0.41%, 1279 = 12.79%)

            if mob_id not in mob_items:
                mob_items[mob_id] = {
                    "mob_aegis": mob_aegis,
                    "items": []
                }
            mob_items[mob_id]["items"].append({
                "Item": item_aegis,
                "Rate": rate
            })
    return mob_items


def main():
    base_mobs = load_base_mobs(BASE_MOB_DB)
    mob_items = parse_spread_file(INPUT_FILE)

    const_lines = [
        "# Auto-generated custom mob drop group constants",
        "# Append or merge into db/import/const.yml"
    ]
    item_group_body = []
    mob_db_body = []

    used_group_names = set()
    current_const_id = START_CONST_ID

    for mob_id, data in sorted(mob_items.items(), key=lambda x: x[1]["mob_aegis"]):
        mob_aegis = data["mob_aegis"]
        items = data["items"]

        # Build IG_<MOB_AEGIS> (fallback with _<ID> only if duplicate Aegis exists)
        group_name = f"IG_{sanitize_aegis(mob_aegis)}"
        if group_name in used_group_names:
            group_name = f"{group_name}_{mob_id}"
        used_group_names.add(group_name)

        # 1. Register constant
        const_lines.append(f"{group_name}: {current_const_id}")
        current_const_id += 1

        # 2. Build item_group_db.yml entry
        group_list = [{"Item": it["Item"], "Rate": it["Rate"]} for it in items]
        item_group_body.append({
            "Group": group_name,
            "SubGroups": [
                {
                    "SubGroup": 1,
                    "List": group_list
                }
            ]
        })

        # 3. Build mob_db.yml override (normal Drops only, preserving existing drops)
        total_rate = min(sum(it["Rate"] for it in items), 10000)
        base_entry = base_mobs.get(mob_id, {})
        existing_drops = list(base_entry.get("Drops", []))

        custom_drop_entry = {
            "Group": group_name,
            "Rate": total_rate
        }
        if not SCALE_WITH_SERVER_RATE:
            custom_drop_entry["StealProtected"] = True

        if len(existing_drops) >= 10:
            print(f"Note: {mob_aegis} (Id: {mob_id}) already has 10 normal drops; replacing slot 10.")
            existing_drops[9] = custom_drop_entry
        else:
            existing_drops.append(custom_drop_entry)

        mob_entry = {
            "Id": mob_id,
            "AegisName": base_entry.get("AegisName", mob_aegis),
            "Drops": existing_drops
        }
        mob_db_body.append(mob_entry)

    # Write db/import/const.yml
    os.makedirs(os.path.dirname(IMPORT_CONST), exist_ok=True)
    with open(IMPORT_CONST, "w", encoding="utf-8") as f:
        f.write("\n".join(const_lines) + "\n")

    # Write db/import/item_group_db.yml
    with open(IMPORT_ITEM_GROUP, "w", encoding="utf-8") as f:
        yaml.dump({
            "Header": {"Type": "ITEM_GROUP_DB", "Version": 3},
            "Body": item_group_body
        }, f, sort_keys=False, default_flow_style=False)

    # Write db/import/mob_db.yml
    with open(IMPORT_MOB_DB, "w", encoding="utf-8") as f:
        yaml.dump({
            "Header": {"Type": "MOB_DB", "Version": 3},
            "Body": mob_db_body
        }, f, sort_keys=False, default_flow_style=False)

    print(f"Done! Generated Aegis-named groups for {len(mob_items)} mobs:")
    print(f"  - {IMPORT_CONST}")
    print(f"  - {IMPORT_ITEM_GROUP}")
    print(f"  - {IMPORT_MOB_DB}")


if __name__ == "__main__":
    main()
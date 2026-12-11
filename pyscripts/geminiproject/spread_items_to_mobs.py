import csv
import re
from pathlib import Path
import yaml

# =====================================================================
# 1. CONFIGURATION
# =====================================================================
SCRIPT_DIR = Path(__file__).resolve().parent
SERVER_ROOT = SCRIPT_DIR.parents[1]  # Resolves to ...\Rathena\Server

INPUT_CSV = SCRIPT_DIR / "mob_spread_result.csv"
BASE_MOB_DB = SERVER_ROOT / "db" / "re" / "mob_db.yml"

IMPORT_DIR = SERVER_ROOT / "db" / "import"
IMPORT_CONST = IMPORT_DIR / "const.yml"
IMPORT_ITEM_GROUP = IMPORT_DIR / "item_group_db.yml"
IMPORT_MOB_DB = IMPORT_DIR / "mob_db.yml"

START_CONST_ID = 10000          # Starting numeric value for custom IG_MOB_* constants
SCALE_WITH_SERVER_RATE = True   # True = affected by drops.conf; False = flat StealProtected: true


def sanitize_aegis(name: str) -> str:
    """Ensure valid rAthena constant characters (alphanumeric + underscore)."""
    return re.sub(r"[^A-Za-z0-9_]", "_", name.strip()).upper()


def detect_delimiter(filepath: Path) -> str:
    with filepath.open("r", encoding="utf-8-sig") as f:
        first_line = f.readline()
    return "\t" if "\t" in first_line else ","


def load_base_mobs(path: Path) -> dict[int, dict]:
    """Load base mob_db.yml keyed by Mob ID to check AegisName and existing drop count."""
    mobs = {}
    if not path.exists():
        return mobs

    with path.open("r", encoding="utf-8") as f:
        data = yaml.safe_load(f) or {}

    for entry in data.get("Body", []) or []:
        mid = entry.get("Id")
        if mid is not None:
            mobs[int(mid)] = entry
    return mobs


def parse_spread_file(path: Path) -> dict[int, dict]:
    """Group mob_spread_result.csv rows by Mob_ID using DictReader."""
    delimiter = detect_delimiter(path)
    mob_items: dict[int, dict] = {}

    with path.open("r", encoding="utf-8-sig") as f:
        reader = csv.DictReader(f, delimiter=delimiter)
        for row in reader:
            raw_mob_id = str(row.get("Mob_ID", "")).strip()
            if not raw_mob_id.isdigit():
                continue

            mob_id = int(raw_mob_id)
            mob_aegis = row.get("Mob_AegisName", "").strip()
            item_aegis = row.get("AegisName", "").strip()
            rate = int(str(row.get("Drop_Rate_10000", "0")).strip())

            if mob_id not in mob_items:
                mob_items[mob_id] = {
                    "mob_aegis": mob_aegis,
                    "items": [],
                }
            mob_items[mob_id]["items"].append({
                "Item": item_aegis,
                "Rate": rate,
            })

    return mob_items


def main():
    base_mobs = load_base_mobs(BASE_MOB_DB)
    mob_items = parse_spread_file(INPUT_CSV)

    const_body = []
    item_group_body = []
    mob_db_body = []

    used_group_keys = set()
    current_const_id = START_CONST_ID

    for mob_id, data in sorted(mob_items.items(), key=lambda x: x[1]["mob_aegis"]):
        mob_aegis = data["mob_aegis"]
        items = data["items"]

        group_key = f"MOB_{sanitize_aegis(mob_aegis)}"
        if group_key in used_group_keys:
            group_key = f"{group_key}_{mob_id}"
        used_group_keys.add(group_key)

        const_name = f"IG_{group_key}"

        # 1. CONSTANT_DB entry for db/import/const.yml
        const_body.append({
            "Name": const_name,
            "Value": current_const_id,
        })
        current_const_id += 1

        # 2. ITEM_GROUP_DB v5 entry for db/import/item_group_db.yml (no Index in v5)
        item_group_body.append({
            "Group": group_key,
            "SubGroups": [
                {
                    "SubGroup": 1,
                    "List": [
                        {
                            "Item": it["Item"],
                            "Rate": it["Rate"],
                        }
                        for it in items
                    ],
                }
            ],
        })

        # 3. MOB_DB entry for db/import/mob_db.yml
        # Note: rAthena MOB_DB v3 only allows 'Group:' under MvpDrops (Drops strictly requires 'Item:')
        total_rate = min(sum(it["Rate"] for it in items), 10000)
        base_entry = base_mobs.get(mob_id, {})

        custom_drop_entry = {
            "Group": group_key,
            "Rate": total_rate,
        }
        if not SCALE_WITH_SERVER_RATE:
            custom_drop_entry["StealProtected"] = True

        mob_db_body.append({
            "Id": mob_id,
            "AegisName": base_entry.get("AegisName", mob_aegis),
            "MvpDrops": [custom_drop_entry],
        })

    IMPORT_DIR.mkdir(parents=True, exist_ok=True)

    with IMPORT_CONST.open("w", encoding="utf-8") as f:
        yaml.dump(
            {"Header": {"Type": "CONSTANT_DB", "Version": 1}, "Body": const_body},
            f,
            sort_keys=False,
            default_flow_style=False,
        )

    with IMPORT_ITEM_GROUP.open("w", encoding="utf-8") as f:
        yaml.dump(
            {"Header": {"Type": "ITEM_GROUP_DB", "Version": 5}, "Body": item_group_body},
            f,
            sort_keys=False,
            default_flow_style=False,
        )

    with IMPORT_MOB_DB.open("w", encoding="utf-8") as f:
        yaml.dump(
            {"Header": {"Type": "MOB_DB", "Version": 3}, "Body": mob_db_body},
            f,
            sort_keys=False,
            default_flow_style=False,
        )

    print(f"[Success] Generated {len(mob_items)} appended drop groups:")
    print(f"  - {IMPORT_CONST}")
    print(f"  - {IMPORT_ITEM_GROUP}")
    print(f"  - {IMPORT_MOB_DB}")


if __name__ == "__main__":
    main()
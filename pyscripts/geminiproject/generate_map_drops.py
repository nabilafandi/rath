import csv
import hashlib
import re
import shutil
from pathlib import Path
import yaml

# =====================================================================
# 1. CONFIGURATION
# =====================================================================
SCRIPT_DIR = Path(__file__).resolve().parent
SERVER_ROOT = SCRIPT_DIR.parents[1]  # Resolves to ...\Rathena\Server

INPUT_CSV = SCRIPT_DIR / "input_csv" / "mapdrop_input.csv"
BASE_MAP_DROPS_YML = SERVER_ROOT / "db" / "re" / "map_drops.yml"
IMPORT_MAP_DROPS_YML = SERVER_ROOT / "db" / "import" / "map_drops.yml"

# Drop rate ranges out of 100,000 (1000 = 1%, 5000 = 5%)
TIER_RATE_RANGES = {
    "crap":      (4000, 5000),  # 4.0% - 5.0%
    "early":     (3000, 4000),  # 3.0% - 4.0%
    "mid":       (2000, 3000),  # 2.0% - 3.0%
    "endgame":   (1000, 1500),  # 1.0% - 1.5%
    "legendary": (1000, 1000),  # 1.0%
}

# =====================================================================
# 2. HELPERS
# =====================================================================
def detect_delimiter(filepath: Path) -> str:
    with filepath.open("r", encoding="utf-8-sig") as f:
        first_line = f.readline()
    return "\t" if "\t" in first_line else ","

def load_yaml_doc(path: Path) -> dict:
    if not path.exists():
        return {"Header": {"Type": "MAP_DROP_DB", "Version": 2}, "Body": []}
    with path.open("r", encoding="utf-8") as f:
        doc = yaml.safe_load(f) or {}
    doc.setdefault("Header", {"Type": "MAP_DROP_DB", "Version": 2})
    if doc.get("Body") is None:
        doc["Body"] = []
    return doc

def get_base_max_indices(base_doc: dict) -> dict[str, int]:
    """Finds the highest GlobalDrops Index per map in db/re/map_drops.yml."""
    max_indices: dict[str, int] = {}
    for entry in base_doc.get("Body", []):
        mname = str(entry.get("Map", "")).strip().lower()
        if not mname:
            continue
        for drop in entry.get("GlobalDrops", []) or []:
            idx = int(drop.get("Index", 0))
            if idx > max_indices.get(mname, -1):
                max_indices[mname] = idx
    return max_indices

def parse_map_name(acq_str: str) -> str:
    m = re.match(r"^([a-zA-Z0-9_]+)", acq_str.strip())
    return m.group(1).lower() if m else ""

def normalize_tier(ai_tier: str) -> str:
    t = ai_tier.strip().lower()
    if "crap" in t or "cosmetic" in t:
        return "crap"
    if "tier_1" in t or "early" in t:
        return "early"
    if "tier_2" in t or "mid" in t:
        return "mid"
    if "tier_3" in t or "endgame" in t:
        return "endgame"
    if "tier_4" in t or "op" in t:
        return "legendary"
    return "early"

def deterministic_rate(item_id: str, aegis: str, tier_key: str) -> int:
    low, high = TIER_RATE_RANGES.get(tier_key, (2500, 3500))
    if low == high:
        return low
    digest = hashlib.sha256(f"{item_id}:{aegis}".encode()).hexdigest()
    span = (high - low) // 50
    step = int(digest, 16) % (span + 1)
    return low + (step * 50)

# =====================================================================
# 3. IN-PLACE MERGE INTO db/import/map_drops.yml
# =====================================================================
def main():
    base_doc = load_yaml_doc(BASE_MAP_DROPS_YML)
    base_max = get_base_max_indices(base_doc)

    import_doc = load_yaml_doc(IMPORT_MAP_DROPS_YML)
    import_doc["Header"] = {"Type": "MAP_DROP_DB", "Version": 2}

    # Index existing map entries inside db/import/map_drops.yml
    import_by_map: dict[str, dict] = {}
    for entry in import_doc["Body"]:
        mname = str(entry.get("Map", "")).strip().lower()
        if mname:
            import_by_map[mname] = entry

    delimiter = detect_delimiter(INPUT_CSV)
    added_count = 0
    updated_count = 0

    with INPUT_CSV.open("r", encoding="utf-8-sig") as f:
        reader = csv.DictReader(f, delimiter=delimiter)
        for row in reader:
            raw_id = str(row.get("Item_ID", "")).strip()
            if not raw_id.isdigit():
                continue

            source_col = row.get("AI_acquisition_detail", "") + " " + row.get("acquisition_source", "")
            if "drops_map" not in source_col:
                continue

            aegis = row["AegisName"].strip()
            map_name = parse_map_name(row.get("acquisition_source", ""))
            if not aegis or not map_name:
                continue

            tier_key = normalize_tier(row.get("AI_Tier", ""))
            rate = deterministic_rate(raw_id, aegis, tier_key)

            # Create map block in import if not yet present
            if map_name not in import_by_map:
                new_entry = {"Map": map_name, "GlobalDrops": []}
                import_doc["Body"].append(new_entry)
                import_by_map[map_name] = new_entry

            map_entry = import_by_map[map_name]
            global_drops = map_entry.setdefault("GlobalDrops", [])

            # Check if this item already exists in GlobalDrops on this map
            existing_drop = next((d for d in global_drops if d.get("Item") == aegis), None)
            if existing_drop:
                existing_drop["Rate"] = rate
                updated_count += 1
            else:
                # Find next free Index higher than both db/re/map_drops.yml and existing import drops
                current_max = max(
                    [base_max.get(map_name, -1)]
                    + [int(d.get("Index", -1)) for d in global_drops]
                )
                global_drops.append({
                    "Index": current_max + 1,
                    "Item": aegis,
                    "Rate": rate,
                })
                added_count += 1

    # Keep Body sorted cleanly by Map name
    import_doc["Body"].sort(key=lambda e: str(e.get("Map", "")).lower())

    # Backup existing db/import/map_drops.yml before overwriting
    IMPORT_MAP_DROPS_YML.parent.mkdir(parents=True, exist_ok=True)
    if IMPORT_MAP_DROPS_YML.exists():
        backup_path = IMPORT_MAP_DROPS_YML.with_suffix(".yml.bak")
        shutil.copy2(IMPORT_MAP_DROPS_YML, backup_path)
        print(f"[Info] Backup saved -> {backup_path}")

    with IMPORT_MAP_DROPS_YML.open("w", encoding="utf-8") as f:
        yaml.safe_dump(import_doc, f, sort_keys=False, default_flow_style=False)

    print("========================================================")
    print(f"SUCCESS! Updated {IMPORT_MAP_DROPS_YML} in place:")
    print(f"  - Newly added GlobalDrops : {added_count}")
    print(f"  - Updated existing rates  : {updated_count}")
    print(f"  - Total maps in import    : {len(import_doc['Body'])}")

if __name__ == "__main__":
    main()
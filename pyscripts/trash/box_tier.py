import csv
import os
import re
import subprocess
from datetime import datetime
from pathlib import Path
import yaml

# --- CONFIGURATION ---
RATHENA_DIR = Path(".")  # Path to your rAthena git repository root
INPUT_CSV = Path("pyscripts/item_box.csv")
OUTPUT_CSV = Path("pyscripts/tiered_item_boxes.csv")
MAX_MOB_LEVEL = 200  # Adjust to your server's max monster/base level

# Use C-accelerated YAML loader for speed on large rAthena DBs
Loader = getattr(yaml, "CSafeLoader", yaml.SafeLoader)


def load_yaml_files(paths):
    """Loads and merges rAthena YAML files in order (base -> import)."""
    merged = {}
    for path in paths:
        if not path.exists():
            continue
        with open(path, "r", encoding="utf-8", errors="ignore") as f:
            data = yaml.load(f, Loader=Loader)
            if not data or "Body" not in data or not data["Body"]:
                continue
            for entry in data["Body"]:
                key = entry.get("Id") or entry.get("Group")
                if key is not None:
                    merged[key] = entry
    return merged


def build_db_index(rathena_dir: Path):
    """Loads item_db and item_group_db from Renewal + import folders."""
    item_files = [
        rathena_dir / "db/re/item_db_usable.yml",
        rathena_dir / "db/re/item_db_equip.yml",
        rathena_dir / "db/re/item_db_etc.yml",
        rathena_dir / "db/import/item_db.yml",
    ]
    group_files = [
        rathena_dir / "db/re/item_group_db.yml",
        rathena_dir / "db/import/item_group_db.yml",
    ]

    items_by_id = load_yaml_files(item_files)
    items_by_aegis = {
        v["AegisName"]: v for v in items_by_id.values() if "AegisName" in v
    }
    groups_by_name = load_yaml_files(group_files)
    return items_by_id, items_by_aegis, groups_by_name


def extract_box_contents(box_id, items_by_id, items_by_aegis, groups_by_name, visited=None):
    """Recursively extracts all leaf item IDs from a box script or item group."""
    if visited is None:
        visited = set()
    if box_id in visited:
        return []
    visited.add(box_id)

    item = items_by_id.get(box_id)
    if not item:
        return []

    script = item.get("Script", "") or ""
    found_ids = []

    # Match getgroupitem(IG_NAME) or getgroupitem("IG_NAME")
    for grp in re.findall(r'getgroupitem\(\s*"?([A-Za-z0-9_]+)"?\s*\)', script):
        found_ids.extend(unpack_group(grp, items_by_id, items_by_aegis, groups_by_name, visited))

    # Match getitem(ID_OR_AEGIS, amount) or rentitem(...)
    for target in re.findall(r'(?:getitem|rentitem)\(\s*"?([A-Za-z0-9_]+)"?\s*,', script):
        resolved = int(target) if target.isdigit() else items_by_aegis.get(target, {}).get("Id")
        if resolved:
            found_ids.append(resolved)

    return list(set(found_ids))


def unpack_group(group_name, items_by_id, items_by_aegis, groups_by_name, visited):
    """Recursively unpacks an item_group_db entry."""
    if group_name in visited:
        return []
    visited.add(group_name)

    group = groups_by_name.get(group_name)
    if not group:
        return []

    results = []
    for sub in group.get("SubGroups", []) or []:
        for entry in sub.get("List", []) or []:
            aegis = entry.get("Item")
            item_obj = items_by_aegis.get(aegis)
            if not item_obj:
                continue
            iid = item_obj["Id"]
            # If the item inside the group is itself a box, unpack it too
            sub_script = item_obj.get("Script", "") or ""
            if "getgroupitem(" in sub_script or "getitem(" in sub_script:
                results.extend(extract_box_contents(iid, items_by_id, items_by_aegis, groups_by_name, visited))
            else:
                results.append(iid)
    return results


def build_git_first_seen_map(rathena_dir: Path):
    """
    Scans git history of db/ ONCE to map every AegisName to its earliest commit date & subject.
    Much faster than spawning 2,000 individual git log processes.
    """
    print("Scanning git log for db/ (this takes ~5-15 seconds once)...")
    cmd = [
        "git", "-C", str(rathena_dir),
        "log", "--reverse", "--format=COMMIT|%cs|%s", "-p", "-U0", "--", "db/"
    ]
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, errors="ignore")

    first_seen = {}
    cur_date = "2020-01-01"
    cur_msg = ""

    aegis_pattern = re.compile(r'^\+\s*(?:AegisName|Group|Item):\s*"?([A-Za-z0-9_]+)"?')

    for line in proc.stdout:
        if line.startswith("COMMIT|"):
            parts = line.strip().split("|", 2)
            if len(parts) == 3:
                cur_date, cur_msg = parts[1], parts[2]
        else:
            m = aegis_pattern.match(line)
            if m:
                name = m.group(1)
                if name not in first_seen:
                    first_seen[name] = (cur_date, cur_msg)

    proc.wait()
    print(f"Indexed {len(first_seen)} database symbols from git history.")
    return first_seen


def score_equipment_level(item, commit_year: int):
    """Calculates an effective monster level (1..MAX_MOB_LEVEL) for a single equipment item."""
    locations = item.get("Locations", {}) or {}
    # Skip pure visual costumes
    if any(k.startswith("Costume_") for k, v in locations.items() if v):
        return None

    script = (item.get("Script") or "") + "\n" + (item.get("EquipScript") or "")
    # Strip comments
    script_clean = re.sub(r'//.*', '', script)
    script_clean = re.sub(r'/\*.*?\*/', '', script_clean, flags=re.DOTALL).strip()

    equip_min = int(item.get("EquipLevelMin") or 1)
    weapon_lv = int(item.get("WeaponLevel") or 0)

    # Base floor from hard database requirements
    base_lv = max(equip_min, weapon_lv * 32)

    # Era baseline from git commit year (Renewal progression)
    era_map = {
        2011: 45, 2012: 55, 2013: 65, 2014: 80,
        2015: 95, 2016: 110, 2017: 125, 2018: 140,
        2019: 150, 2020: 160, 2021: 170, 2022: 180,
        2023: 188, 2024: 195, 2025: 200, 2026: 200,
    }
    era_lv = era_map.get(commit_year, 100 if commit_year < 2011 else 200)

    # Script power adjustment
    power_bonus = 0
    if not script_clean:
        # Statless non-costume gear -> early game
        return max(10, min(base_lv, 40))

    if "getrefine()" in script_clean:
        power_bonus += 25
    if "bIgnoreDef" in script_clean or "bIgnoreMdef" in script_clean:
        power_bonus += 35
    if "bDelayrate" in script_clean or "bFixedCast" in script_clean:
        power_bonus += 30
    if "bSkillAtk" in script_clean:
        power_bonus += 25
    if any(k in script_clean for k in ("bAtkRate", "bMatkRate", "bLongAtkRate", "bCritAtkRate")):
        power_bonus += 15
    if "bAllStats" in script_clean:
        power_bonus += 15

    # Combine hard floor, era baseline, and script intensity
    estimated = max(base_lv, int(era_lv * 0.65 + power_bonus))
    return max(5, min(estimated, MAX_MOB_LEVEL))


def main():
    items_by_id, items_by_aegis, groups_by_name = build_db_index(RATHENA_DIR)
    first_seen = build_git_first_seen_map(RATHENA_DIR)

    # Detect delimiter (tab vs comma) from item_box.csv
    with open(INPUT_CSV, "r", encoding="utf-8", errors="ignore") as f:
        sample = f.read(2048)
        f.seek(0)
        delimiter = "\t" if "\t" in sample else ","
        reader = csv.reader(f, delimiter=delimiter)
        rows = list(reader)

    output_rows = []
    for row in rows:
        if not row or not row[0].strip().isdigit():
            continue

        box_id = int(row[0].strip())
        box_name = row[1].strip() if len(row) > 1 else ""
        aegis_name = row[2].strip() if len(row) > 2 else ""

        # Lookup git date
        commit_date, commit_msg = first_seen.get(aegis_name, ("UNKNOWN", ""))
        commit_year = int(commit_date[:4]) if commit_date != "UNKNOWN" else 2020

        # Unpack contents
        leaf_ids = extract_box_contents(box_id, items_by_id, items_by_aegis, groups_by_name)
        equip_levels = []
        equip_names = []
        has_costume = False

        for iid in leaf_ids:
            it = items_by_id.get(iid)
            if not it:
                continue
            itype = it.get("Type", "")
            if itype in ("Weapon", "Armor", "ShadowGear"):
                lv = score_equipment_level(it, commit_year)
                if lv is None:
                    has_costume = True
                else:
                    equip_levels.append(lv)
                    equip_names.append(f"{it.get('Name')} (Lv~{lv})")

        if equip_levels:
            # Gate box by 80th percentile / max so endgame items aren't farmed on low-level mobs
            equip_levels.sort()
            idx = min(len(equip_levels) - 1, int(len(equip_levels) * 0.8))
            target_level = equip_levels[idx]
            category = "COMBAT_GEAR"
        elif has_costume:
            target_level = 0
            category = "COSTUME_ONLY"
        elif leaf_ids:
            target_level = 0
            category = "CONSUMABLE_OR_ETC"
        else:
            target_level = -1
            category = "UNRESOLVED_EMPTY"

        output_rows.append({
            "BoxID": box_id,
            "BoxName": box_name,
            "AegisName": aegis_name,
            "Category": category,
            "TargetMobLevel": target_level,
            "GitFirstAdded": commit_date,
            "GitCommitMsg": commit_msg[:80],
            "CombatGearCount": len(equip_levels),
            "SampleGear": "; ".join(equip_names[:5]),
        })

    with open(OUTPUT_CSV, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=output_rows[0].keys())
        writer.writeheader()
        writer.writerows(output_rows)

    print(f"Done! Wrote {len(output_rows)} tiered boxes to {OUTPUT_CSV}.")


if __name__ == "__main__":
    main()
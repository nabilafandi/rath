import csv
import json
import re
import time
from pathlib import Path
import requests
import yaml

# --- CONFIGURATION ---
API_KEY = "390c63e7d5ba0481499e1ec23470f106"
PREFERRED_SERVERS = ["kRO", "twRO", "jRO", "iRO"]  # Fallback order if default returns 404
RATHENA_DIR = Path(".")
INPUT_CSV = Path("pyscripts/item_box.csv")
OUTPUT_CSV = Path("pyscripts/tiered_item_boxes_dp.csv")
CACHE_DIR = Path("pyscripts/dp_cache")
MAX_MOB_LEVEL = 200
REQUEST_DELAY = 1.15  # Respect Divine Pride's strict 1 req/sec limit

Loader = getattr(yaml, "CSafeLoader", yaml.SafeLoader)
CACHE_DIR.mkdir(exist_ok=True)


def load_local_items(rathena_dir: Path):
    """Loads local item_db YAML files so we don't waste API calls on known equipment."""
    paths = [
        rathena_dir / "db/re/item_db_usable.yml",
        rathena_dir / "db/re/item_db_equip.yml",
        rathena_dir / "db/re/item_db_etc.yml",
        rathena_dir / "db/import/item_db.yml",
    ]
    items_by_id = {}
    for p in paths:
        if not p.exists():
            continue
        with open(p, "r", encoding="utf-8", errors="ignore") as f:
            data = yaml.load(f, Loader=Loader)
            for entry in (data or {}).get("Body") or []:
                if "Id" in entry:
                    items_by_id[int(entry["Id"])] = entry
    return items_by_id


class DivinePrideClient:
    def __init__(self, api_key: str, cache_dir: Path):
        self.api_key = api_key
        self.cache_dir = cache_dir
        self.session = requests.Session()
        self.session.headers.update({"Accept": "application/json"})
        self.last_call = 0.0

    def _throttle(self):
        elapsed = time.time() - self.last_call
        if elapsed < REQUEST_DELAY:
            time.sleep(REQUEST_DELAY - elapsed)
        self.last_call = time.time()

    def get_item(self, item_id: int):
        cache_file = self.cache_dir / f"{item_id}.json"
        if cache_file.exists():
            with open(cache_file, "r", encoding="utf-8") as f:
                return json.load(f)

        # Try default endpoint first, then region-specific servers if 404
        urls = [f"https://www.divine-pride.net/api/database/Item/{item_id}?apiKey={self.api_key}"]
        urls += [
            f"https://www.divine-pride.net/api/database/Item/{item_id}?apiKey={self.api_key}&server={srv}"
            for srv in PREFERRED_SERVERS
        ]

        for url in urls:
            self._throttle()
            try:
                resp = self.session.get(url, timeout=15)
                if resp.status_code == 429:
                    print("Rate limited (429). Sleeping 10 seconds...")
                    time.sleep(10)
                    continue
                if resp.status_code == 200:
                    data = resp.json()
                    with open(cache_file, "w", encoding="utf-8") as f:
                        json.dump(data, f, ensure_ascii=False, indent=2)
                    return data
            except requests.RequestException as e:
                print(f"Network error for {item_id}: {e}")
                time.sleep(3)

        # Cache negative miss so we don't retry dead IDs
        with open(cache_file, "w", encoding="utf-8") as f:
            json.dump({"_not_found": True}, f)
        return {"_not_found": True}


def resolve_dp_box_contents(box_id: int, dp: DivinePrideClient, local_items: dict, visited=None):
    """Recursively unpacks Divine Pride `contains` arrays into leaf item IDs + release date."""
    if visited is None:
        visited = set()
    if box_id in visited:
        return [], None
    visited.add(box_id)

    data = dp.get_item(box_id)
    if not data or data.get("_not_found"):
        return [], None

    release_date = data.get("firstAppearance") or data.get("date")
    contains = data.get("contains") or []

    if not contains:
        return [box_id], release_date

    leaf_ids = []
    for entry in contains:
        child_id = entry.get("itemId")
        if not child_id:
            continue
        child_id = int(child_id)

        # If child exists locally as non-usable gear/etc, no need to query DP for it
        local_it = local_items.get(child_id)
        if local_it and local_it.get("Type") in ("Weapon", "Armor", "ShadowGear", "Card", "Healing", "Etc"):
            leaf_ids.append(child_id)
        else:
            # Might be a nested sub-box or missing from local DB -> inspect via DP
            sub_leaves, sub_date = resolve_dp_box_contents(child_id, dp, local_items, visited)
            leaf_ids.extend(sub_leaves)
            if not release_date and sub_date:
                release_date = sub_date

    return list(set(leaf_ids)), release_date


def score_equipment(item_id: int, local_items: dict, dp: DivinePrideClient, release_year: int):
    """Scores combat equipment level (1..MAX_MOB_LEVEL) using local YAML or DP fallback."""
    local_it = local_items.get(item_id)

    if local_it:
        itype = local_it.get("Type", "")
        if itype not in ("Weapon", "Armor", "ShadowGear"):
            return "NON_EQUIP", None
        locations = local_it.get("Locations") or {}
        if any(k.startswith("Costume_") for k, v in locations.items() if v):
            return "COSTUME", None

        equip_min = int(local_it.get("EquipLevelMin") or 1)
        weapon_lv = int(local_it.get("WeaponLevel") or 0)
        script = (local_it.get("Script") or "") + "\n" + (local_it.get("EquipScript") or "")
        script_clean = re.sub(r"//.*|/\*.*?\*/", "", script, flags=re.DOTALL).strip()
        name = local_it.get("Name", str(item_id))
    else:
        # Fallback to Divine Pride description if item isn't in local DB yet
        dp_it = dp.get_item(item_id)
        if not dp_it or dp_it.get("_not_found"):
            return "UNKNOWN", None
        item_type_id = dp_it.get("itemTypeId")
        # DP itemTypeId: 4 = Armor, 5 = Weapon, 19 = Shadow
        if item_type_id not in (4, 5, 19):
            return "NON_EQUIP", None
        desc = "\n".join(dp_it.get("description") or [])
        if "Costume" in desc or dp_it.get("slots", 0) == 0 and "Class : Costume" in desc:
            return "COSTUME", None
        equip_min = int(dp_it.get("requiredLevel") or 1)
        weapon_lv = int(dp_it.get("weaponLevel") or 0)
        script_clean = desc
        name = dp_it.get("name", str(item_id))

    base_lv = max(equip_min, weapon_lv * 32)
    era_map = {
        2012: 55, 2013: 65, 2014: 80, 2015: 95, 2016: 110,
        2017: 125, 2018: 140, 2019: 150, 2020: 160, 2021: 170,
        2022: 180, 2023: 188, 2024: 195, 2025: 200, 2026: 200,
    }
    era_lv = era_map.get(release_year, 100 if release_year < 2012 else 200)

    power_bonus = 0
    for kw, pts in [
        ("getrefine()", 25),
        ("bIgnoreDef", 35), ("Ignore", 30),
        ("bDelayrate", 30), ("after cast delay", 30),
        ("bFixedCast", 30), ("fixed cast", 30),
        ("bSkillAtk", 25),
        ("bAtkRate", 15), ("bMatkRate", 15), ("bLongAtkRate", 15), ("bCritAtkRate", 15),
    ]:
        if kw.lower() in script_clean.lower():
            power_bonus += pts

    estimated = max(base_lv, int(era_lv * 0.65 + power_bonus))
    return "COMBAT_GEAR", (max(5, min(estimated, MAX_MOB_LEVEL)), name)


def main():
    local_items = load_local_items(RATHENA_DIR)
    dp = DivinePrideClient(API_KEY, CACHE_DIR)

    with open(INPUT_CSV, "r", encoding="utf-8", errors="ignore") as f:
        sample = f.read(2048)
        f.seek(0)
        delimiter = "\t" if "\t" in sample else ","
        rows = list(csv.reader(f, delimiter=delimiter))

    output_rows = []
    total = len(rows)

    for idx, row in enumerate(rows, 1):
        if not row or not row[0].strip().isdigit():
            continue

        box_id = int(row[0].strip())
        box_name = row[1].strip() if len(row) > 1 else ""
        aegis_name = row[2].strip() if len(row) > 2 else ""

        leaf_ids, release_date = resolve_dp_box_contents(box_id, dp, local_items)
        release_year = int(release_date[:4]) if release_date and release_date[:4].isdigit() else 2022

        equip_scores = []
        equip_names = []
        has_costume = False

        for iid in leaf_ids:
            kind, res = score_equipment(iid, local_items, dp, release_year)
            if kind == "COMBAT_GEAR" and res:
                lv, nm = res
                equip_scores.append(lv)
                equip_names.append(f"{nm} (Lv~{lv})")
            elif kind == "COSTUME":
                has_costume = True

        if equip_scores:
            equip_scores.sort()
            p80 = equip_scores[min(len(equip_scores) - 1, int(len(equip_scores) * 0.8))]
            target_level = p80
            category = "COMBAT_GEAR"
        elif has_costume:
            target_level = 0
            category = "COSTUME_ONLY"
        elif leaf_ids:
            target_level = 0
            category = "CONSUMABLE_OR_ETC"
        else:
            target_level = -1
            category = "NOT_IN_DIVINE_PRIDE"

        if idx % 25 == 0 or idx == total:
            print(f"[{idx}/{total}] {box_id} ({aegis_name}) -> {category} Lv {target_level}")

        output_rows.append({
            "BoxID": box_id,
            "BoxName": box_name,
            "AegisName": aegis_name,
            "Category": category,
            "TargetMobLevel": target_level,
            "DPReleaseDate": release_date or "UNKNOWN",
            "CombatGearCount": len(equip_scores),
            "SampleGear": "; ".join(equip_names[:5]),
        })

    with open(OUTPUT_CSV, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=output_rows[0].keys())
        writer.writeheader()
        writer.writerows(output_rows)

    print(f"Finished! Saved {len(output_rows)} rows to {OUTPUT_CSV}.")


if __name__ == "__main__":
    main()
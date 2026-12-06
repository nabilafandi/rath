import csv
import json
import re
import yaml


def flatten_script(raw_script):
    """Collapse multiline rAthena scripts into a single readable line for CSV/LLM parsing."""
    if not raw_script:
        return ""
    # Remove single-line // comments and collapse whitespace
    no_comments = re.sub(r"//.*", "", str(raw_script))
    return re.sub(r"\s+", " ", no_comments).strip()


# 1. Load rAthena item_db (with stats & scripts) + optional client itemInfo.lub
def load_rathena_gear(db_paths, iteminfo_lub_path=None):
    id_to_item = {}
    name_to_ids = {}

    def register_name(raw_name, item_id):
        clean = re.sub(r"\s*\[[0-4]\]\s*$", "", raw_name).strip()
        norm = re.sub(r"[^a-z0-9]", "", clean.lower())
        if len(norm) >= 4:
            name_to_ids.setdefault(norm, set()).add(item_id)

    for path in db_paths:
        with open(path, "r", encoding="utf-8") as f:
            data = yaml.safe_load(f) or {}
        for item in data.get("Body") or []:
            item_id = item.get("Id")
            if not item_id:
                continue

            # If item already exists (e.g., overridden in db/import/item_db.yml), merge fields
            existing = id_to_item.get(item_id, {})

            itype = item.get("Type", existing.get("type", ""))
            locs = item.get("Locations", existing.get("raw_locs", {})) or {}
            is_costume = any(k.startswith("Costume_") for k in locs)

            if itype not in ("Weapon", "Armor", "ShadowGear") and not is_costume:
                continue

            name = item.get("Name", existing.get("raw_name", ""))
            slots = item.get("Slots", existing.get("slots", 0))
            display_name = f"{name} [{slots}]" if slots else name
            category = (
                "Costume"
                if is_costume
                else ("Shadow" if itype == "ShadowGear" else "Combat_Gear")
            )

            loc_str = ",".join(k for k, v in locs.items() if v)

            id_to_item[item_id] = {
                "id": item_id,
                "name": display_name,
                "raw_name": name,
                "category": category,
                "type": itype,
                "sub_type": item.get("SubType", existing.get("sub_type", "")),
                "raw_locs": locs,
                "locations": loc_str,
                "slots": slots,
                "atk": item.get("Attack", existing.get("atk", 0)),
                "matk": item.get("MagicAttack", existing.get("matk", 0)),
                "def": item.get("Defense", existing.get("def", 0)),
                "equip_lv": item.get("EquipLevelMin", existing.get("equip_lv", 0)),
                "weapon_lv": item.get("WeaponLevel", existing.get("weapon_lv", 0)),
                "refineable": item.get("Refineable", existing.get("refineable", False)),
                "script": flatten_script(item["Script"])
                if "Script" in item
                else existing.get("script", ""),
                "equip_script": flatten_script(item["EquipScript"])
                if "EquipScript" in item
                else existing.get("equip_script", ""),
                "unequip_script": flatten_script(item["UnEquipScript"])
                if "UnEquipScript" in item
                else existing.get("unequip_script", ""),
            }
            if name:
                register_name(name, item_id)

    # Optional: parse client itemInfo.lub to catch iRO/kRO display name aliases
    if iteminfo_lub_path:
        with open(iteminfo_lub_path, "r", encoding="utf-8", errors="ignore") as f:
            lub_text = f.read()
        for m in re.finditer(
            r"\[(\d+)\]\s*=\s*\{.*?identifiedDisplayName\s*=\s*\"([^\"]+)\"",
            lub_text,
            re.S,
        ):
            iid = int(m.group(1))
            if iid in id_to_item:
                register_name(m.group(2), iid)

    return id_to_item, name_to_ids


# 2. Extract all gear + log anything suspicious that failed to match
def parse_wiki_for_gear(dump_path, id_to_item, name_to_ids):
    with open(dump_path, "r", encoding="utf-8") as f:
        wiki = json.load(f)

    gear_sources = {}
    unmatched_audit = []

    any_id_regex = re.compile(
        r"(?:divine-pride\.net/database/item/|iteminfo\.net/item/|id\s*=|\{\{[A-Za-z0-9_]+\|)\s*(\d{4,6})\b"
    )
    wikilink_regex = re.compile(r"\[\[([^|\]]+)(?:\|([^\]]+))?\]\]")
    slotted_regex = re.compile(r"\b([A-Z][A-Za-z0-9'\- ]{2,50}?)\s*\[([0-4])\]")

    for title, text in wiki.items():
        current_section = "Overview"
        for line in text.splitlines():
            sec_match = re.match(r"^={2,4}\s*(.+?)\s*={2,4}$", line)
            if sec_match:
                current_section = sec_match.group(1)
                continue

            matched_ids = set()
            clean_line = re.sub(r"\s+", " ", line).strip()

            # A. Numeric IDs from any URL or template
            for m in any_id_regex.finditer(line):
                iid = int(m.group(1))
                if iid in id_to_item:
                    matched_ids.add(iid)
                else:
                    unmatched_audit.append(
                        (title, current_section, f"ID:{iid}", clean_line[:180])
                    )

            # B. MediaWiki [[Page|Display]] links
            for m in wikilink_regex.finditer(line):
                for group in (m.group(1), m.group(2)):
                    if not group:
                        continue
                    norm = re.sub(
                        r"[^a-z0-9]", "", re.sub(r"\s*\[[0-4]\]", "", group).lower()
                    )
                    if norm in name_to_ids:
                        matched_ids.update(name_to_ids[norm])

            # C. Explicit slotted items e.g. "Illusion Armor Type A [1]"
            for m in slotted_regex.finditer(line):
                raw_guess = m.group(1).strip()
                norm = re.sub(r"[^a-z0-9]", "", raw_guess.lower())
                if norm in name_to_ids:
                    matched_ids.update(name_to_ids[norm])
                else:
                    unmatched_audit.append(
                        (
                            title,
                            current_section,
                            f"{raw_guess} [{m.group(2)}]",
                            clean_line[:180],
                        )
                    )

            # D. Unslotted gear inside table cells (lines starting with |)
            if line.lstrip().startswith("|"):
                cells = re.split(r"\|\||\|", line)
                for cell in cells:
                    cell_clean = re.sub(
                        r"\{\{.*?\}\}|\[\[|\]\]|'''|''", "", cell
                    ).strip()
                    norm = re.sub(r"[^a-z0-9]", "", cell_clean.lower())
                    if norm in name_to_ids:
                        matched_ids.update(name_to_ids[norm])

            for iid in matched_ids:
                gear_sources.setdefault(iid, []).append(
                    {
                        "page": title,
                        "section": current_section,
                        "context": clean_line[:220],
                    }
                )

    return gear_sources, unmatched_audit


# 3. Export master CSV with full stats & scripts for AI tiering
if __name__ == "__main__":
    db_files = [
        "db/re/item_db_equip.yml",
        "db/re/item_db_etc.yml",
        # "db/import/item_db.yml"
    ]
    id_to_item, name_to_ids = load_rathena_gear(db_files, iteminfo_lub_path=None)
    sources, unmatched_audit = parse_wiki_for_gear(
        "smro_wiki_dump.json", id_to_item, name_to_ids
    )

    with open("smro_all_gear_sources.csv", "w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        writer.writerow(
            [
                "Item_ID",
                "Name",
                "Category",
                "Type",
                "SubType",
                "Locations",
                "Slots",
                "EquipLv",
                "WeaponLv",
                "ATK",
                "MATK",
                "DEF",
                "Refineable",
                "Script",
                "EquipScript",
                "UnEquipScript",
                "Wiki_Pages",
                "Sections",
                "Raw_Context_Sample",
            ]
        )
        for iid, refs in sorted(sources.items()):
            info = id_to_item[iid]
            pages = " | ".join(sorted({r["page"] for r in refs}))
            sections = " | ".join(
                sorted({f"{r['page']} > {r['section']}" for r in refs})
            )
            sample = refs[0]["context"]
            writer.writerow(
                [
                    iid,
                    info["name"],
                    info["category"],
                    info["type"],
                    info["sub_type"],
                    info["locations"],
                    info["slots"],
                    info["equip_lv"],
                    info["weapon_lv"],
                    info["atk"],
                    info["matk"],
                    info["def"],
                    info["refineable"],
                    info["script"],
                    info["equip_script"],
                    info["unequip_script"],
                    pages,
                    sections,
                    sample,
                ]
            )

    with open("smro_unmatched_audit.csv", "w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        writer.writerow(["Wiki_Page", "Section", "Unmatched_Token", "Raw_Context"])
        writer.writerows(unmatched_audit)

    print(f"Extracted {len(sources)} unique gear items with full stats & scripts.")
    print(f"Logged {len(unmatched_audit)} unmatched candidates to smro_unmatched_audit.csv.")
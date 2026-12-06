import csv
import glob
import os
import re
import yaml

INPUT_CSV = "pyscripts/smro_all_gear_sources.csv"
LOCKED_OUT_CSV = "pyscripts/smro_locked_only.csv"
OBTAINABLE_OUT_CSV = "pyscripts/smro_already_obtainable.csv"
BOX_SOURCES_OUT_CSV = "pyscripts/smro_box_sources.csv"

ITEM_DB_FILES = [
    "db/re/item_db_equip.yml",
    "db/re/item_db_etc.yml",
    "db/re/item_db_usable.yml",
    "db/import/item_db.yml",
]
MOB_DB_FILES = [
    "db/re/mob_db.yml",
    "db/import/mob_db.yml",
]
ITEM_GROUP_FILES = [
    "db/re/item_group_db.yml",
    "db/import/item_group_db.yml",
]
NPC_SCRIPT_GLOBS = [
    "npc/re/**/*.txt",
    "npc/instances/**/*.txt",
    "npc/merchants/**/*.txt",
]
BARTER_YAML_GLOBS = [
    "npc/re/**/*.yml",
    "npc/merchants/**/*.yml",
    "npc/custom/barters.yml",
]

OBTAINABLE_SOURCE_COLUMNS = [
    "Monster_Drops",
    "NPC_Shops",
    "NPC_Script_References",
    "Barter_Sources",
    "Other_Sources",
]


def build_aegis_maps(item_db_paths):
    """Map item AegisNames to IDs and display names."""
    aegis_to_id = {}
    aegis_to_name = {}
    for path in item_db_paths:
        if not os.path.exists(path):
            continue
        with open(path, "r", encoding="utf-8") as f:
            data = yaml.safe_load(f) or {}
        for item in data.get("Body") or []:
            iid = item.get("Id")
            aegis = item.get("AegisName")
            if iid and aegis:
                aegis_to_id[aegis] = iid
                aegis_to_name[aegis] = item.get("Name", aegis)
    return aegis_to_id, aegis_to_name


def scan_mob_drops(mob_db_paths, aegis_to_id):
    """Find monster drops and include the monster ID and configured drop rate."""
    obtainable = {}
    for path in mob_db_paths:
        if not os.path.exists(path):
            continue
        with open(path, "r", encoding="utf-8") as f:
            data = yaml.safe_load(f) or {}
        for mob in data.get("Body") or []:
            mob_name = mob.get("Name", "UnknownMob")
            mob_id = mob.get("Id", "unknown ID")
            for drop_list_key in ("Drops", "MvpDrops"):
                for drop in mob.get(drop_list_key) or []:
                    aegis = drop.get("Item")
                    iid = aegis_to_id.get(aegis)
                    if iid:
                        drop_type = "MVP reward" if drop_list_key == "MvpDrops" else "monster drop"
                        rate = drop.get("Rate")
                        detail = f"{drop_type}: {mob_name} (ID {mob_id}"
                        if rate is not None:
                            detail += f"; rate {rate}/10,000"
                        detail += ")"
                        obtainable.setdefault(iid, set()).add(detail)
    return obtainable


def scan_npc_scripts_and_shops(script_globs, aegis_to_id, obtainable):
    """Find NPC shops and scripted item grants, retaining their file and details."""
    shop_header_re = re.compile(
        r"\t(shop|cashshop|itemshop|pointshop|marketshop)\t([^\t]+)\t([^\r\n]+)",
        re.IGNORECASE,
    )
    getitem_re = re.compile(
        r"\b(getitem|getitem2|rentitem)\s+([A-Za-z0-9_]+)\s*,",
        re.IGNORECASE,
    )

    files = []
    for pattern in script_globs:
        files.extend(glob.glob(pattern, recursive=True))

    for filepath in set(files):
        rel_path = os.path.relpath(filepath)
        with open(filepath, "r", encoding="utf-8", errors="ignore") as f:
            content = f.read()

        # Strip /* ... */ block comments and // line comments
        content = re.sub(r"/\*.*?\*/", "", content, flags=re.S)
        content = re.sub(r"//.*", "", content)

        # 1. Shop lines
        for m in shop_header_re.finditer(content):
            shop_type, shop_name, tail = m.groups()
            tokens = tail.split(",")
            currency = tokens[1].split(":", 1)[0].strip() if len(tokens) > 1 else ""
            first_item_index = 1
            if shop_type.lower() in ("itemshop", "pointshop"):
                first_item_index = 2
            elif (
                shop_type.lower() == "shop"
                and len(tokens) > 2
                and tokens[1].strip().lower() in ("yes", "no")
            ):
                first_item_index = 2
            line_start = content.rfind("\n", 0, m.start()) + 1
            line_number = content.count("\n", 0, m.start()) + 1
            location_match = re.match(
                r"([^,\s]+),(\d+),(\d+),\d+\s*$",
                content[line_start:m.start()].strip(),
            )
            location = ""
            if location_match:
                map_name, x, y = location_match.groups()
                location = f"; {map_name} ({x}, {y})"
            for tok in tokens[first_item_index:]:
                item_part, separator, price_text = tok.partition(":")
                item_part = item_part.strip()
                if item_part.isdigit():
                    iid = int(item_part)
                elif item_part in aegis_to_id:
                    iid = aegis_to_id[item_part]
                else:
                    continue
                detail = (
                    f"NPC {shop_type.lower()} '{shop_name}'{location} "
                    f"({rel_path}:{line_number}"
                )
                if separator:
                    price_parts = price_text.split(":")
                    price = price_parts[0].strip()
                    if shop_type.lower() == "shop" and price == "-1":
                        price_detail = "default buy price"
                    elif shop_type.lower() in ("shop", "marketshop"):
                        price_detail = f"{price} Zeny"
                    elif shop_type.lower() == "cashshop":
                        price_detail = f"{price} special points"
                    elif shop_type.lower() == "itemshop":
                        price_detail = f"{price} of currency item {currency}"
                    else:
                        price_detail = f"{price} points ({currency})"
                    detail += f"; price {price_detail}"
                    if shop_type.lower() == "marketshop" and len(price_parts) > 1:
                        detail += f"; stock {price_parts[1].strip()}"
                detail += ")"
                obtainable.setdefault(iid, set()).add(detail)

        # 2. Quest / Instance / Craft getitem rewards
        for m in getitem_re.finditer(content):
            command, token = m.groups()
            token = token.strip()
            line_number = content.count("\n", 0, m.start()) + 1
            detail = f"NPC script {command} reference ({rel_path}:{line_number})"
            if token.isdigit():
                obtainable.setdefault(int(token), set()).add(detail)
            elif token in aegis_to_id:
                obtainable.setdefault(aegis_to_id[token], set()).add(detail)


def scan_barter_yamls(barter_globs, aegis_to_id, aegis_to_name, obtainable):
    """Find barter-shop entries and describe the NPC and listed costs."""
    files = []
    for pattern in barter_globs:
        files.extend(glob.glob(pattern, recursive=True))

    for filepath in set(files):
        rel_path = os.path.relpath(filepath)
        with open(filepath, "r", encoding="utf-8", errors="ignore") as f:
            try:
                data = yaml.safe_load(f) or {}
            except yaml.YAMLError:
                continue
        if not isinstance(data, dict):
            continue
        if data.get("Header", {}).get("Type") != "BARTER_DB":
            continue
        for npc in data.get("Body") or []:
            npc_name = npc.get("Name", rel_path)
            for entry in npc.get("Items") or []:
                aegis = entry.get("Item")
                iid = aegis_to_id.get(aegis)
                if iid:
                    costs = []
                    if entry.get("Zeny"):
                        costs.append(f"{entry['Zeny']} Zeny")
                    for required in entry.get("RequiredItems") or []:
                        required_aegis = required.get("Item")
                        required_name = aegis_to_name.get(required_aegis, required_aegis)
                        if required_name:
                            amount = required.get("Amount", 1)
                            costs.append(f"{amount}x {required_name}")
                    location = npc.get("Map")
                    if location:
                        location = f"; {location} ({npc.get('X', 0)}, {npc.get('Y', 0)})"
                    else:
                        location = ""
                    cost_text = "; costs: " + ", ".join(costs) if costs else ""
                    detail = f"Barter NPC '{npc_name}'{location}{cost_text} ({rel_path})"
                    obtainable.setdefault(iid, set()).add(detail)


def scan_item_group_boxes(item_db_paths, aegis_to_name):
    """Map item-group IDs to usable items whose scripts open those groups."""
    group_call_re = re.compile(
        r"\b(?:getgroupitem|groupranditem|getrandgroupitem)\s*"
        r"\(\s*(?:IG_)?([A-Za-z0-9_]+)",
        re.IGNORECASE,
    )
    group_to_boxes = {}
    for path in item_db_paths:
        if not os.path.exists(path):
            continue
        with open(path, "r", encoding="utf-8") as f:
            data = yaml.safe_load(f) or {}
        for item in data.get("Body") or []:
            item_id = item.get("Id")
            aegis = item.get("AegisName")
            name = aegis_to_name.get(aegis)
            if not item_id or not name:
                continue
            for group_name in set(group_call_re.findall(item.get("Script") or "")):
                group_to_boxes.setdefault(group_name.casefold(), {})[item_id] = name
    return group_to_boxes


def scan_item_groups(
    group_paths,
    aegis_to_id,
    group_to_boxes,
    item_group_sources,
    item_group_box_ids,
    box_catalog,
):
    """Collect item-group references without counting them as obtainable sources."""
    for path in group_paths:
        if not os.path.exists(path):
            continue
        with open(path, "r", encoding="utf-8") as f:
            data = yaml.safe_load(f) or {}
        for grp in data.get("Body") or []:
            gname = grp.get("Group", "Group")
            boxes = group_to_boxes.get(gname.casefold(), {})
            for box_id, box_name in boxes.items():
                box_catalog.setdefault(
                    box_id, {"Name": box_name, "Groups": set()}
                )["Groups"].add(gname)
            box_names = sorted(
                f"{name} (ID {box_id})" for box_id, name in boxes.items()
            )
            for sub in grp.get("SubGroups") or []:
                for entry in sub.get("List") or []:
                    aegis = entry.get("Item")
                    iid = aegis_to_id.get(aegis)
                    if iid:
                        for box_id, box_name in boxes.items():
                            item_group_box_ids.setdefault(iid, {})[box_id] = box_name
                        detail = f"Item group {gname}"
                        if box_names:
                            detail = f"Open box {', '.join(box_names)} (group {gname})"
                        detail += (
                            f"; subgroup {sub.get('SubGroup', 0)}, "
                            f"algorithm {sub.get('Algorithm', 'SharedPool')}"
                        )
                        if entry.get("Rate") not in (None, 0):
                            detail += f", configured rate {entry['Rate']}"
                        if entry.get("Amount") not in (None, 1):
                            detail += f", amount {entry['Amount']}"
                        item_group_sources.setdefault(iid, set()).add(detail)


def describe_item_group_box_sources(boxes, obtainable):
    """Describe how the boxes containing a locked item can be obtained."""
    details = []
    for box_id, box_name in sorted(boxes.items(), key=lambda box: box[1].casefold()):
        sources = sorted(obtainable.get(box_id, set()))
        if sources:
            source_detail = " | ".join(sources)
        else:
            source_detail = "no source found in scanned monster, NPC, or barter data"
        details.append(f"{box_name} (ID {box_id}): {source_detail}")
    return " || ".join(details)


def split_obtainable_sources(sources):
    """Return source details grouped into their own CSV columns."""
    grouped = {column: set() for column in OBTAINABLE_SOURCE_COLUMNS}
    for source in sources:
        if source.startswith(("monster drop:", "MVP reward:")):
            column = "Monster_Drops"
        elif source.startswith("NPC script "):
            column = "NPC_Script_References"
        elif source.startswith("NPC "):
            column = "NPC_Shops"
        elif source.startswith("Barter NPC "):
            column = "Barter_Sources"
        else:
            column = "Other_Sources"
        grouped[column].add(source)
    return {
        column: " | ".join(sorted(details))
        for column, details in grouped.items()
    }


def write_box_sources_csv(output_path, box_catalog, obtainable):
    """Write one row per item-group box with its detected acquisition sources."""
    fieldnames = [
        "Box_ID",
        "Box_Name",
        "Item_Groups",
        *OBTAINABLE_SOURCE_COLUMNS,
        "Source_Status",
    ]
    with open(output_path, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        for box_id, box in sorted(
            box_catalog.items(), key=lambda entry: entry[1]["Name"].casefold()
        ):
            sources = split_obtainable_sources(obtainable.get(box_id, set()))
            has_sources = any(sources.values())
            writer.writerow(
                {
                    "Box_ID": box_id,
                    "Box_Name": box["Name"],
                    "Item_Groups": " | ".join(sorted(box["Groups"])),
                    **sources,
                    "Source_Status": (
                        "Sources found"
                        if has_sources
                        else "No source found in scanned monster, NPC, or barter data"
                    ),
                }
            )


def main():
    aegis_to_id, aegis_to_name = build_aegis_maps(ITEM_DB_FILES)
    obtainable = scan_mob_drops(MOB_DB_FILES, aegis_to_id)
    scan_npc_scripts_and_shops(NPC_SCRIPT_GLOBS, aegis_to_id, obtainable)
    scan_barter_yamls(BARTER_YAML_GLOBS, aegis_to_id, aegis_to_name, obtainable)

    item_group_sources = {}
    item_group_box_ids = {}
    box_catalog = {}
    group_to_boxes = scan_item_group_boxes(ITEM_DB_FILES, aegis_to_name)
    scan_item_groups(
        ITEM_GROUP_FILES,
        aegis_to_id,
        group_to_boxes,
        item_group_sources,
        item_group_box_ids,
        box_catalog,
    )

    with open(INPUT_CSV, "r", encoding="utf-8") as infile:
        reader = csv.DictReader(infile)
        base_headers = list(reader.fieldnames)
        rows = list(reader)

    locked_rows = []
    obtainable_rows = []

    for row in rows:
        iid = int(row["Item_ID"])
        row["Item_Group_References"] = " | ".join(
            sorted(item_group_sources.get(iid, set()))
        )
        row["Item_Group_Box_Sources"] = describe_item_group_box_sources(
            item_group_box_ids.get(iid, {}), obtainable
        )
        sources = obtainable.get(iid, set()) | item_group_sources.get(iid, set())
        if sources:
            row.update(split_obtainable_sources(sources))
            obtainable_rows.append(row)
        else:
            locked_rows.append(row)

    with open(LOCKED_OUT_CSV, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(
            f,
            fieldnames=base_headers
            + ["Item_Group_References", "Item_Group_Box_Sources"],
        )
        writer.writeheader()
        writer.writerows(locked_rows)

    with open(OBTAINABLE_OUT_CSV, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(
            f,
            fieldnames=base_headers
            + OBTAINABLE_SOURCE_COLUMNS
            + ["Item_Group_References", "Item_Group_Box_Sources"],
        )
        writer.writeheader()
        writer.writerows(obtainable_rows)

    write_box_sources_csv(BOX_SOURCES_OUT_CSV, box_catalog, obtainable)

    print(f"Total extracted from Shining Moon Wiki : {len(rows)}")
    print(f"Filtered OUT (already in your server) : {len(obtainable_rows)} -> {OBTAINABLE_OUT_CSV}")
    print(f"Remaining LOCKED gear for Ollama      : {len(locked_rows)} -> {LOCKED_OUT_CSV}")
    print(f"Box acquisition sources               : {BOX_SOURCES_OUT_CSV}")


if __name__ == "__main__":
    main()
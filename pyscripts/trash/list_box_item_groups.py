import argparse
import csv
import re
import sys
from pathlib import Path
from typing import Dict, List

import yaml


ROOT_DIR = Path(__file__).resolve().parents[1]
ITEM_DB_FILES = [
    ROOT_DIR / "db/re/item_db_equip.yml",
    ROOT_DIR / "db/re/item_db_etc.yml",
    ROOT_DIR / "db/re/item_db_usable.yml",
    ROOT_DIR / "db/import/item_db.yml",
]
ITEM_GROUP_FILES = [
    ROOT_DIR / "db/re/item_group_db.yml",
    ROOT_DIR / "db/import/item_group_db.yml",
]
GROUP_CALL_RE = re.compile(
    r"\b(?:getgroupitem|groupranditem|getrandgroupitem)\s*"
    r"\(\s*(?:IG_)?([A-Za-z0-9_]+)",
    re.IGNORECASE,
)
OUTPUT_FIELDS = ["item_id", "item_aegis", "group_name"]


def read_item_ids(path: Path) -> List[int]:
    """Read IDs from a text list or a CSV with an Item_ID or Box_ID column."""
    with path.open("r", encoding="utf-8-sig", newline="") as input_file:
        rows = list(csv.reader(input_file))

    if not rows:
        raise ValueError(f"No item IDs found in {path}")

    header = [cell.strip().casefold() for cell in rows[0]]
    id_column = next(
        (header.index(name) for name in ("item_id", "box_id") if name in header),
        None,
    )
    if id_column is not None:
        source_rows = (
            (row[id_column], line_number)
            for line_number, row in enumerate(rows[1:], 2)
        )
        ids = []
        for value, line_number in source_rows:
            if not value.strip():
                continue
            try:
                ids.append(int(value.strip()))
            except ValueError as error:
                raise ValueError(
                    f"Invalid item ID on line {line_number} of {path}: {value!r}"
                ) from error
    else:
        ids = []
        for line_number, row in enumerate(rows, 1):
            if not row:
                continue
            value = row[0].partition("#")[0].strip()
            if not value:
                continue
            token = value.split()[0]
            if not token.isdecimal():
                raise ValueError(
                    f"Expected an item ID on line {line_number} of {path}: {value!r}"
                )
            ids.append(int(token))

    return list(dict.fromkeys(ids))


def load_yaml_body(path: Path) -> List[dict]:
    if not path.exists():
        return []
    with path.open("r", encoding="utf-8") as input_file:
        data = yaml.safe_load(input_file) or {}
    return data.get("Body") or []


def load_items() -> Dict[int, dict]:
    items = {}
    for path in ITEM_DB_FILES:
        for item in load_yaml_body(path):
            item_id = item.get("Id")
            if item_id is not None:
                items[int(item_id)] = item
    return items


def load_group_names() -> Dict[str, str]:
    groups = {}
    for path in ITEM_GROUP_FILES:
        for group in load_yaml_body(path):
            name = group.get("Group")
            if name:
                groups[name.casefold()] = name
    return groups


def get_item_groups(item: dict, group_names: Dict[str, str]) -> List[str]:
    script = item.get("Script") or ""
    script = re.sub(r"/\*.*?\*/|//[^\r\n]*", "", script, flags=re.DOTALL)
    names = {
        group_names.get(name.casefold(), name)
        for name in GROUP_CALL_RE.findall(script)
    }
    return sorted(names, key=str.casefold)


def write_rows(
    item_ids: List[int], items: Dict[int, dict], groups: Dict[str, str]
) -> None:
    writer = csv.DictWriter(
        sys.stdout, fieldnames=OUTPUT_FIELDS, lineterminator="\n"
    )
    writer.writeheader()
    for item_id in item_ids:
        item = items.get(item_id, {})
        item_groups = get_item_groups(item, groups)
        writer.writerow(
            {
                "item_id": item_id,
                "item_aegis": item.get("AegisName", ""),
                "group_name": " | ".join(item_groups),
            }
        )


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Show rAthena item IDs, AegisNames, and item groups."
    )
    parser.add_argument(
        "input",
        nargs="?",
        type=Path,
        default=ROOT_DIR / "pyscripts" / "box_ids.txt",
        help="text file of IDs or CSV with an Item_ID/Box_ID column "
        "(default: box_ids.txt in the repository root)",
    )
    args = parser.parse_args()

    item_ids = read_item_ids(args.input)
    write_rows(item_ids, load_items(), load_group_names())


if __name__ == "__main__":
    main()

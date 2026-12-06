#!/usr/bin/env python3
"""Export box contents and optional vendor-price-based tier suggestions."""

import argparse
import csv
import json
import re
import sys
from collections import Counter
from pathlib import Path

import yaml

try:
    from yaml import CSafeLoader as Loader
except ImportError:
    from yaml import SafeLoader as Loader


GROUP_CALL_RE = re.compile(
    r"\b(getgroupitem|getrandgroupitem|groupranditem)\s*"
    r"\(\s*(?:IG_)?([A-Za-z0-9_]+)",
    re.IGNORECASE,
)

OUTPUT_COLUMNS = [
    "ItemId",
    "AegisName",
    "BoxName",
    "ItemType",
    "Group",
    "GroupCalls",
    "Contents",
    "EstimatedVendorBuyValue",
    "UnpricedRewards",
    "SuggestedTier",
    "TierReason",
    "SuggestedSource",
    "SourceHint",
    "TierAssignment",
    "TradeRestrictions",
    "SourceAssignment",
]


def load_database(path: Path) -> dict:
    with path.open("r", encoding="utf-8-sig") as source:
        return yaml.load(source, Loader=Loader) or {}


def as_number(value) -> float | None:
    if isinstance(value, bool):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def load_items(db_dir: Path) -> dict[str, dict]:
    items = {}
    for path in sorted(db_dir.glob("item_db*.yml")):
        body = load_database(path).get("Body") or []
        for item in body:
            aegis_name = item.get("AegisName")
            if aegis_name:
                items[aegis_name] = item
    return items


def load_groups(path: Path) -> dict[str, dict]:
    body = load_database(path).get("Body") or []
    return {
        group["Group"]: group
        for group in body
        if group.get("Group")
    }


def find_box_references(items: dict[str, dict]) -> dict[str, Counter]:
    references = {}
    for aegis_name, item in items.items():
        script = item.get("Script") or ""
        calls = Counter()
        for command, group in GROUP_CALL_RE.findall(script):
            if group.upper().startswith("IG_"):
                group = group[3:]
            calls[(command.lower(), group)] += 1
        if calls:
            references[aegis_name] = calls
    return references


def group_contents(group: dict, items: dict[str, dict]) -> tuple[list, float | None, list[str]]:
    content = []
    group_value = 0.0
    unknown_prices = set()

    for subgroup in group.get("SubGroups") or []:
        algorithm = subgroup.get("Algorithm", "SharedPool")
        entries = subgroup.get("List") or []
        subgroup_entries = []
        subgroup_value = 0.0
        subgroup_unknown = False

        for entry in entries:
            aegis_name = entry.get("Item", "")
            item = items.get(aegis_name, {})
            amount = as_number(entry.get("Amount", 1))
            if amount is None:
                amount = 1
            price = as_number(item.get("Buy"))
            if price is None:
                sell_price = as_number(item.get("Sell"))
                price = sell_price * 2 if sell_price is not None else 0
            rate = as_number(entry.get("Rate"))

            subgroup_entries.append(
                {
                    "Item": aegis_name,
                    "Name": item.get("Name", ""),
                    "Amount": entry.get("Amount", 1),
                    "Rate": entry.get("Rate"),
                }
            )

            if price is None or price <= 0:
                unknown_prices.add(aegis_name or "(missing item name)")
                subgroup_unknown = True
            elif algorithm == "All":
                subgroup_value += price * amount
            elif rate is not None and rate > 0:
                subgroup_value += price * amount * rate
            else:
                subgroup_unknown = True

        content.append(
            {
                "SubGroup": subgroup.get("SubGroup"),
                "Algorithm": algorithm,
                "Items": subgroup_entries,
            }
        )

        if algorithm == "All":
            if subgroup_unknown:
                group_value = None
            elif group_value is not None:
                group_value += subgroup_value
        elif algorithm in ("Random", "SharedPool"):
            total_rate = sum(
                rate
                for rate in (
                    as_number(entry.get("Rate"))
                    for entry in entries
                )
                if rate is not None and rate > 0
            )
            if subgroup_unknown or total_rate <= 0:
                group_value = None
            elif group_value is not None:
                group_value += subgroup_value / total_rate
        else:
            unknown_prices.add(f"(unsupported algorithm: {algorithm})")
            group_value = None

    return content, group_value, sorted(unknown_prices)


def trade_restrictions(item: dict) -> list[str]:
    trade = item.get("Trade") or {}
    return sorted(
        key
        for key in (
            "NoDrop",
            "NoTrade",
            "TradePartner",
            "NoSell",
            "NoCart",
            "NoStorage",
            "NoGuildStorage",
            "NoMail",
            "NoAuction",
        )
        if trade.get(key)
    )


def suggest_tier(
    group_call_commands: set[str],
    value: float | None,
    unpriced_rewards: list[str],
    tier1_max: float | None,
    tier2_max: float | None,
) -> tuple[str, str]:
    if tier1_max is None or tier2_max is None:
        return "Review", "Set both vendor-price thresholds to generate a suggestion"
    if group_call_commands != {"getgroupitem"}:
        return "Review", "Script call may select only part of the configured group"
    if value is None or unpriced_rewards:
        return "Review", "At least one reward has no positive vendor Buy price"
    if value <= tier1_max:
        return "T1", f"Estimated vendor Buy value: {value:.2f}"
    if value <= tier2_max:
        return "T2", f"Estimated vendor Buy value: {value:.2f}"
    return "T3", f"Estimated vendor Buy value: {value:.2f}"


def create_rows(
    items: dict[str, dict],
    groups: dict[str, dict],
    tier1_max: float | None,
    tier2_max: float | None,
) -> list[dict]:
    rows = []
    references = find_box_references(items)

    for aegis_name, calls in references.items():
        item = items[aegis_name]
        restrictions = trade_restrictions(item)
        group_names = sorted({group for _, group in calls})

        for group_name in group_names:
            group = groups.get(group_name)
            commands = {
                command
                for command, referenced_group in calls
                if referenced_group == group_name
            }
            call_count = sum(
                count
                for (_, referenced_group), count in calls.items()
                if referenced_group == group_name
            )

            if group:
                contents, value, unpriced = group_contents(group, items)
                contents_json = json.dumps(contents, ensure_ascii=False)
                value_text = "" if value is None else f"{value:.2f}"
            else:
                contents = []
                contents_json = "[]"
                value_text = ""
                unpriced = ["(group not found in item_group_db)"]

            tier, reason = suggest_tier(
                commands,
                value,
                unpriced,
                tier1_max,
                tier2_max,
            ) if group else (
                "Review",
                "Group not found in item_group_db",
            )

            source_hint = ""
            if str(item.get("Type", "")).casefold() == "cash" or restrictions:
                source_hint = "Cash or trade-restricted: review controlled sources"

            suggested_source = {
                "T1": "Starter quest or low-level content",
                "T2": "Mid-game quest or instance",
                "T3": "Late-game instance or rare reward",
            }.get(tier, "Manual review")
            if source_hint:
                suggested_source = "Controlled event/shop/reward; confirm eligibility"

            rows.append(
                {
                    "ItemId": item.get("Id", ""),
                    "AegisName": aegis_name,
                    "BoxName": item.get("Name", ""),
                    "ItemType": item.get("Type", ""),
                    "Group": group_name,
                    "GroupCalls": f"{','.join(sorted(commands))} ({call_count})",
                    "Contents": contents_json,
                    "EstimatedVendorBuyValue": value_text,
                    "UnpricedRewards": "; ".join(unpriced),
                    "SuggestedTier": tier,
                    "TierReason": reason,
                    "SuggestedSource": suggested_source,
                    "SourceHint": source_hint,
                    "TierAssignment": "",
                    "TradeRestrictions": "; ".join(restrictions),
                    "SourceAssignment": "",
                }
            )

    return sorted(
        rows,
        key=lambda row: (
            int(row["ItemId"]) if str(row["ItemId"]).isdigit() else 0,
            row["Group"],
        ),
    )


def main() -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Catalog item boxes and optionally suggest tiers from item-group "
            "vendor Buy prices. This does not add in-game sources."
        )
    )
    parser.add_argument(
        "--mode",
        choices=("re", "pre-re"),
        default="re",
        help="Database mode to read (default: re)",
    )
    parser.add_argument(
        "--output",
        default="pyscripts/box_tier_review.csv",
        help="Output CSV path, relative to the repository root",
    )
    parser.add_argument(
        "--tier1-max",
        type=float,
        help="Maximum estimated vendor Buy value for T1",
    )
    parser.add_argument(
        "--tier2-max",
        type=float,
        help="Maximum estimated vendor Buy value for T2; higher values are T3",
    )
    parser.add_argument(
        "--root",
        type=Path,
        help="Repository root (default: parent of this script's directory)",
    )
    args = parser.parse_args()

    if (args.tier1_max is None) != (args.tier2_max is None):
        parser.error("pass both --tier1-max and --tier2-max, or neither")
    if args.tier1_max is not None and (
        args.tier1_max < 0 or args.tier2_max <= args.tier1_max
    ):
        parser.error("--tier2-max must be greater than --tier1-max >= 0")

    root = args.root.resolve() if args.root else Path(__file__).resolve().parents[1]
    db_dir = root / "db" / args.mode
    item_group_path = db_dir / "item_group_db.yml"
    if not db_dir.is_dir():
        parser.error(f"database directory does not exist: {db_dir}")
    if not item_group_path.is_file():
        parser.error(f"item group database does not exist: {item_group_path}")

    items = load_items(db_dir)
    groups = load_groups(item_group_path)
    rows = create_rows(items, groups, args.tier1_max, args.tier2_max)

    output_path = Path(args.output)
    if not output_path.is_absolute():
        output_path = root / output_path
    output_path.parent.mkdir(parents=True, exist_ok=True)

    with output_path.open("w", newline="", encoding="utf-8-sig") as output:
        writer = csv.DictWriter(output, fieldnames=OUTPUT_COLUMNS)
        writer.writeheader()
        writer.writerows(rows)

    print(f"Cataloged {len(rows)} box/group combinations.")
    print(f"Saved review CSV: {output_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

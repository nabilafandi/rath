import csv
import os
import re
import requests
import yaml
from bs4 import BeautifulSoup

# --- CONFIGURATION ---
RATHENA_DB_PATH = r"c:\Users\nabil\3D Objects\Rathena\Server\db\re"
ITEMINFO_LUA_PATH = r"C:\Users\nabil\3D Objects\roandroid\client25\SystemEN\LuaFiles514\itemInfo.lua"
OUTPUT_CSV = r"C:\Users\nabil\3D Objects\Rathena\Server\pyscripts\webscrap\ocp_items_master.csv"
WIKI_API = "https://irowiki.org/w/api.php"

WIKI_PAGES = [
    "Overseas_Care_Package",
    "Overseas_Care_Package_1-29_and_Remix",
    "Yggdrasil_Ascension_(OCP)",
    "Overseas_Care_Package_30-39",
    "Overseas_Care_Package_40-49",
    "Overseas_Care_Package_50-59",
    "Overseas_Care_Package_60-69",
    "Overseas_Care_Package_70-79",
]


def load_rathena_item_db(db_path):
    """Loads Id, AegisName, Name, Type, SubType, Slots, and Script from rAthena YAML files."""
    item_db = {}
    files = ["item_db_equip.yml", "item_db_usable.yml", "item_db_etc.yml"]

    for fname in files:
        full_path = os.path.join(db_path, fname)
        if not os.path.exists(full_path):
            print(f"[!] Warning: {full_path} not found. Skipping.")
            continue
        with open(full_path, "r", encoding="utf-8") as f:
            data = yaml.safe_load(f)
            if not data or "Body" not in data:
                continue
            for item in data["Body"]:
                item_id = item.get("Id")
                if item_id:
                    item_db[int(item_id)] = {
                        "aegis": item.get("AegisName", ""),
                        "name": item.get("Name", ""),
                        "type": item.get("Type", ""),
                        "subtype": item.get("SubType", ""),
                        "slots": item.get("Slots", 0),
                        "script": (item.get("Script") or "").strip(),
                    }
    return item_db


def extract_lua_string_array(text, key):
    """Finds `key = { ... }` using brace-counting so `{}` inside item text never breaks parsing."""
    m = re.search(rf"\b{key}\s*=\s*\{{", text)
    if not m:
        return []

    start = m.end()
    depth = 1
    in_string = False
    escape = False
    i = start

    while i < len(text) and depth > 0:
        ch = text[i]
        if escape:
            escape = False
        elif ch == "\\":
            escape = True
        elif ch == '"':
            in_string = not in_string
        elif not in_string:
            if ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
        i += 1

    array_body = text[start : i - 1]
    raw_lines = re.findall(r'"((?:\\.|[^"\\])*)"', array_body)
    return [re.sub(r"\^[0-9A-Fa-f]{6}", "", line).strip() for line in raw_lines]


def load_iteminfo_descriptions(lua_path):
    """Extracts full raw identifiedDescriptionName (lore + stats) from a single itemInfo.lua file."""
    descriptions = {}
    if not lua_path or not os.path.exists(lua_path):
        print(f"[!] Missing Lua file: {lua_path}")
        return descriptions

    content = ""
    for enc in ("utf-8", "cp1252", "latin-1"):
        try:
            with open(lua_path, "r", encoding=enc) as f:
                content = f.read()
            break
        except UnicodeDecodeError:
            continue

    chunks = re.split(r"(?=\[\d+\]\s*=\s*\{)", content)
    for chunk in chunks:
        id_match = re.match(r"\[(\d+)\]\s*=\s*\{", chunk)
        if not id_match:
            continue
        item_id = int(id_match.group(1))

        lines = extract_lua_string_array(chunk, "identifiedDescriptionName")
        if lines and any(lines):
            descriptions[item_id] = "\n".join(lines)

    print(f"Loaded {len(descriptions)} identified descriptions from {os.path.basename(lua_path)}")
    return descriptions


def fetch_wiki_html(page_title):
    """Fetches rendered HTML of an iRO Wiki page via MediaWiki API."""
    params = {
        "action": "parse",
        "page": page_title,
        "format": "json",
        "redirects": 1,
        "prop": "text",
    }
    headers = {"User-Agent": "rAthena-OCP-Parser/1.0"}
    resp = requests.get(WIKI_API, params=params, headers=headers, timeout=15)
    data = resp.json()
    if "error" in data:
        print(f"[!] API Error for {page_title}: {data['error'].get('info')}")
        return ""
    return data.get("parse", {}).get("text", {}).get("*", "")


def extract_dp_id(element):
    """Extracts item ID from Divine Pride href or iRO Wiki item image src."""
    for a in element.find_all("a", href=True):
        m = re.search(r"divine-pride\.net/database/item/(\d+)", a["href"])
        if m and int(m.group(1)) > 0:
            return int(m.group(1))
    for img in element.find_all("img", src=True):
        m = re.search(r"/db/item/(\d+)\.png", img["src"])
        if m and int(m.group(1)) > 0:
            return int(m.group(1))
    return None


def parse_ocp_tables(rathena_db, client_descs):
    extracted_rows = []
    seen_entries = set()
    skipped_count = 0

    for page in WIKI_PAGES:
        print(f"Fetching {page}...")
        html = fetch_wiki_html(page)
        if not html:
            continue

        soup = BeautifulSoup(html, "html.parser")

        for table in soup.find_all("table", class_="wikitable"):
            rows = table.find_all("tr")
            if len(rows) < 4:
                continue

            first_th = rows[0].find("th")
            if not first_th:
                continue
            for btn in first_th.find_all("button"):
                btn.decompose()
            package_name = first_th.get_text(" ", strip=True)
            package_box_id = extract_dp_id(first_th)

            release_date = ""
            package_price = ""
            current_category = ""
            in_items_section = False

            for tr in rows[1:]:
                cells = tr.find_all(["th", "td"])
                row_text = " ".join(c.get_text(" ", strip=True) for c in cells)

                headers_lower = [c.get_text(strip=True).lower() for c in cells]
                if "category" in headers_lower and "drop rate" in headers_lower:
                    in_items_section = True
                    continue

                if not in_items_section:
                    if "release date" in row_text.lower():
                        release_date = re.sub(
                            r"^Release Date\s*:\s*", "", row_text, flags=re.IGNORECASE
                        ).strip()
                    elif "price" in row_text.lower():
                        price_match = re.search(r"(\d+\s*KP)", row_text, re.IGNORECASE)
                        package_price = (
                            price_match.group(1) if price_match else row_text
                        )
                    continue

                if len(cells) == 3:
                    current_category = cells[0].get_text(" ", strip=True)
                    item_cell = cells[1]
                    rate_cell = cells[2]
                elif len(cells) == 2:
                    item_cell = cells[0]
                    rate_cell = cells[1]
                else:
                    continue

                item_id = extract_dp_id(item_cell)
                droprate = rate_cell.get_text(strip=True)

                raw_item_text = item_cell.get_text(" ", strip=True)
                qty_match = re.match(r"^(\d+)\s+(.+)$", raw_item_text)
                if qty_match:
                    qty = int(qty_match.group(1))
                    wiki_item_name = qty_match.group(2)
                else:
                    qty = 1
                    wiki_item_name = raw_item_text

                # Match by ID first, then fallback by Name in rAthena DB
                db_entry = rathena_db.get(item_id) if item_id else None
                if not db_entry:
                    clean_lookup = (
                        re.sub(r"\s*\[\d+\]$", "", wiki_item_name).strip().lower()
                    )
                    for db_id, entry in rathena_db.items():
                        if entry["name"].lower() == clean_lookup:
                            item_id = db_id
                            db_entry = entry
                            break

                # Skip if item does not exist in rAthena database
                if not db_entry:
                    skipped_count += 1
                    continue

                dedup_key = (package_name, item_id, droprate)
                if dedup_key in seen_entries:
                    continue
                seen_entries.add(dedup_key)

                # Prefer identifiedDescriptionName from Lua; fallback to DB summary
                desc = client_descs.get(item_id, "")
                if not desc:
                    desc = f"Type: {db_entry['type']} | SubType: {db_entry['subtype']} | Slots: {db_entry['slots']}"

                extracted_rows.append({
                    "care_package": package_name,
                    "package_box_id": package_box_id or "",
                    "date_added": release_date,
                    "package_price": package_price,
                    "category": current_category,
                    "item_id": item_id,
                    "aegis_name": db_entry["aegis"],
                    "item_name": db_entry["name"],
                    "qty": qty,
                    "droprate_pct": droprate,
                    "description": desc,
                    "script": db_entry["script"],
                })

    print(f"Skipped {skipped_count} entries not present in rAthena DB.")
    return extracted_rows


def main():
    print("Loading rAthena item_db...")
    rathena_db = load_rathena_item_db(RATHENA_DB_PATH)
    print(f"Loaded {len(rathena_db)} items from rAthena.")

    client_descs = load_iteminfo_descriptions(ITEMINFO_LUA_PATH)

    items = parse_ocp_tables(rathena_db, client_descs)

    fieldnames = [
        "care_package",
        "package_box_id",
        "date_added",
        "package_price",
        "category",
        "item_id",
        "aegis_name",
        "item_name",
        "qty",
        "droprate_pct",
        "description",
        "script",
    ]

    with open(OUTPUT_CSV, "w", newline="", encoding="utf-8-sig") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(items)

    print(f"Done! Exported {len(items)} valid rAthena entries to {OUTPUT_CSV}.")


if __name__ == "__main__":
    main()
import re
import requests
import yaml
import pandas as pd
from bs4 import BeautifulSoup

# 1. Configuration
WIKI_API_URL = "https://irowiki.org/w/api.php"
PAGE_TITLE = "Overseas_Care_Package_1-29_and_Remix"
DB_PATH = "db/re/item_db_equip.yml"  # Update to your rAthena item_db path
OUTPUT_CSV = "pyscripts/ocp_equipments_matched.csv"

# Common non-equipment consumables/boxes found in OCPs to filter out
NON_EQUIP_KEYWORDS = [
    "Blacksmith Blessing", "Bloody Branch", "Miracle Elixir", 
    "Party Hard Pack", "HE Bubble Gum", "Battle Manual", 
    "Insurance", "Token of Siegfried", "Kafra Card", 
    "Gym Pass", "Neuralizer", "Enriched", "HD Oridecon", 
    "HD Elunium", "Shadowdecon", "Zelunium", "Box", "Scroll", "Egg"
]

def fetch_wiki_html(page_title):
    """Fetches parsed HTML via MediaWiki API to avoid 403 Forbidden errors."""
    params = {
        "action": "parse",
        "page": page_title,
        "format": "json",
        "prop": "text"
    }
    headers = {"User-Agent": "RO-DB-SyncTool/1.0"}
    response = requests.get(WIKI_API_URL, params=params, headers=headers)
    response.raise_for_status()
    return response.json()["parse"]["text"]["*"]

def clean_item_name(raw_name):
    """Strips slot brackets [1], drop rates (1.01%), and extra whitespace."""
    # Remove percentages and 'New' tags
    name = re.sub(r'\d+[.,]\d+%.*', '', raw_name)
    # Remove slot counts like [1], [2] for cleaner DB matching
    name = re.sub(r'\s*\[\d+\]', '', name)
    return name.strip()

def parse_ocp_items(html_content):
    """Extracts OCP package headers and equipment items from wiki tables."""
    soup = BeautifulSoup(html_content, "html.parser")
    extracted = []
    current_package = "Unknown OCP"

    # Iterate through headings and tables in document order
    for element in soup.find_all(["h2", "h3", "table"]):
        if element.name in ["h2", "h3"]:
            header_text = element.get_text(strip=True).replace("[edit]", "")
            if "Overseas Care Package" in header_text or "OCP" in header_text or "Remix" in header_text:
                current_package = header_text

        elif element.name == "table" and "wikitable" in element.get("class", []):
            for row in element.find_all("tr")[1:]:  # Skip header row
                cols = row.find_all(["td", "th"])
                if not cols:
                    continue
                
                # Usually item name is in the 1st or 2nd column (after icon)
                raw_text = cols[0].get_text(" ", strip=True)
                if len(raw_text) < 2 and len(cols) > 1:
                    raw_text = cols[1].get_text(" ", strip=True)

                clean_name = clean_item_name(raw_text)
                if not clean_name:
                    continue

                # Skip obvious consumables
                if any(kw.lower() in clean_name.lower() for kw in NON_EQUIP_KEYWORDS):
                    continue

                extracted.append({
                    "clean_name": clean_name,
                    "raw_wiki_name": raw_text,
                    "package": current_package
                })
    return extracted

def load_rathena_db(db_path):
    """Loads rAthena YAML item database and indexes equipment by lowercase name."""
    with open(db_path, "r", encoding="utf-8") as f:
        data = yaml.safe_load(f)

    equip_types = {"Weapon", "Armor", "ShadowGear"}
    db_lookup = {}

    for item in data.get("Body", []):
        item_type = item.get("Type", "")
        # Only keep equipment types
        if item_type in equip_types:
            name_key = item.get("Name", "").strip().lower()
            db_lookup[name_key] = {
                "Id": item.get("Id"),
                "AegisName": item.get("AegisName"),
                "Name": item.get("Name"),
                "Script": item.get("Script", "").strip()
            }
    return db_lookup

def main():
    print("Fetching wiki data...")
    html = fetch_wiki_html(PAGE_TITLE)
    wiki_items = parse_ocp_items(html)
    print(f"Found {len(wiki_items)} candidate items on the wiki.")

    print("Loading local item_db...")
    db_lookup = load_rathena_db(DB_PATH)

    results = []
    for entry in wiki_items:
        key = entry["clean_name"].lower()
        db_match = db_lookup.get(key)

        if db_match:
            results.append({
                "ID": db_match["Id"],
                "Name": db_match["Name"],
                "AegisName": db_match["AegisName"],
                "Script": db_match["Script"],
                "Overseas Care Package": entry["package"]
            })
        else:
            # Included with blank DB fields so you know which items are missing from your DB
            results.append({
                "ID": "NOT_IN_DB",
                "Name": entry["clean_name"],
                "AegisName": "",
                "Script": "",
                "Overseas Care Package": entry["package"]
            })

    df = pd.DataFrame(results).drop_duplicates(subset=["Name", "Overseas Care Package"])
    df.to_csv(OUTPUT_CSV, index=False)
    print(f"Done! Exported {len(df)} records to {OUTPUT_CSV}.")

if __name__ == "__main__":
    main()
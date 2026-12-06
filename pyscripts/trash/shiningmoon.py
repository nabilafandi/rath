import json
import time
import requests

API_URL = "https://wiki.shining-moon.com/api.php"
HEADERS = {"User-Agent": "rAthenaPersonalCataloger/1.0"}

def fetch_all_titles():
    titles = []
    params = {"action": "query", "list": "allpages", "aplimit": 500, "format": "json"}
    while True:
        res = requests.get(API_URL, params=params, headers=HEADERS, timeout=20).json()
        titles.extend(p["title"] for p in res["query"]["allpages"])
        if "continue" in res:
            params["apcontinue"] = res["continue"]["apcontinue"]
        else:
            break
    return titles

def dump_wiki(output_file="smro_wiki_dump.json"):
    titles = fetch_all_titles()
    print(f"Found {len(titles)} total wiki pages.")
    wiki_data = {}

    # Batch 50 pages per API request using prop=revisions
    for i in range(0, len(titles), 50):
        batch = titles[i:i+50]
        params = {
            "action": "query",
            "prop": "revisions",
            "titles": "|".join(batch),
            "rvprop": "content",
            "rvslots": "main",
            "format": "json"
        }
        res = requests.get(API_URL, params=params, headers=HEADERS, timeout=30).json()
        pages = res.get("query", {}).get("pages", {})
        for page in pages.values():
            title = page.get("title")
            revs = page.get("revisions", [])
            if revs:
                wiki_data[title] = revs[0]["slots"]["main"]["*"]
        print(f"Downloaded {min(i+50, len(titles))}/{len(titles)}...")
        time.sleep(0.5)

    with open(output_file, "w", encoding="utf-8") as f:
        json.dump(wiki_data, f, ensure_ascii=False, indent=2)
    print(f"Saved full dump to {output_file}")

if __name__ == "__main__":
    dump_wiki()
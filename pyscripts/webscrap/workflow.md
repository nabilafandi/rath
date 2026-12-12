This end-to-end reference workflow covers adding new Overseas Care Packages (OCP), Kachua boxes, or custom gear sets into your solo-progression `barter.yml` pipeline whenever you update your server.

### Directory & File Layout

Keep all scripts and intermediate CSVs inside `C:\Users\nabil\3D Objects\Rathena\Server\pyscripts\webscrap\`:

* **`.env`** — Stores `GEMINI_API_KEY=...`
* **`input/`** — Raw scraped CSVs (`ocp_raw.csv`), deduplicated equipment (`ocp_equip_deduped.csv`), and consumables/misc (`ocp_consumables_misc.csv`)
* **`gemini_batches/`** — Auto-generated DB audit sheet (`dungeon_mvp_db_reference.csv`)
* **`gemini_classified_results.csv`** — Checkpointed AI classification output (`item_id`, `tier`, `assigned_dungeon`, `reason`)
* **`ocp_equip_final_enriched.csv`** — Complete audit CSV with verified `AegisName`, Zeny, monster loot, and MVP drops
* **`db/import/barter.yml`** — Final `BARTER_DB` Version 2 file loaded by rAthena

---

### Step 1: Scrape & Enrich with Client Lua (`scrap_irowiki_package.py`)

1. Run your scraper script against the new iRO Wiki package page(s) using the MediaWiki API (`action=parse`).
2. Cross-reference every scraped `item_id` against:
* `db/re/item_db_equip.yml`, `item_db_usable.yml`, and `item_db_etc.yml` (skip any item missing from your server DB and grab exact `AegisName`, `Type`, and `Script`).
* `C:\Users\nabil\3D Objects\roandroid\client25\SystemEN\LuaFiles514\itemInfo.lua` via brace-depth parsing to extract `identifiedDescriptionName` (preserving lore + stats for better dungeon theme matching).


3. **Deduplicate & Split:**
* Deduplicate by `item_id` (keeping the earliest release date or lowest box drop rate when an item appears in multiple boxes).
* Split into two input CSVs:
* `input/ocp_equip_deduped.csv` (`Type` in `Weapon`, `Armor`)
* `input/ocp_consumables_misc.csv` (`Type` in `Usable`, `Etc`, `Delayconsume`)





---

### Step 2: Refresh the DB Dungeon & MVP Reference (`prepare_gemini_batches.py`)

*(You only need to re-run this if you modify `mob_db.yml`, `npc/pre-re/mobs/`, or your 26-dungeon list.)*

1. Run `prepare_gemini_batches.py` to scan `npc/pre-re/mobs/` (with `npc/re/mobs/` fallback) and `db/re/mob_db.yml`.
2. Verify `gemini_batches/dungeon_mvp_db_reference.csv` contains accurate:
* Entrance maps & average monster levels (sorted low to high, rank #1 to #26)
* Top farmable `Etc` materials (`Name [ID:1234 / Aegis_Name]`)
* Native or nearest-level Pre-Renewal MVPs (`Name [ID:1234 / AEGIS_NAME]`, excluding Bio3 MVPs) and verified drops.



---

### Step 3: Batch-Classify New Equipment with Gemini (`classify_with_gemini_api.py`)

1. Ensure your `.env` file has a valid `GEMINI_API_KEY`.
2. Run `classify_with_gemini_api.py` (with `BATCH_SIZE = 40` and `time.sleep(12)` between batches).
* **Incremental / Safe to Re-run:** The script reads existing `item_id` rows from `gemini_classified_results.csv` and only sends **new, unclassified items** to Gemini.
* **Enforced Pacing:** Items are automatically clamped to their tier's dungeon level band (`C`: #1–#8, `B`: #5–#14, `A`: #12–#21, `S`: #14–#26).


3. *(Optional)* Open `gemini_classified_results.csv` in a browser spreadsheet to spot-check any Tier S or Tier C outliers and edit the `tier` or `assigned_dungeon` cell directly before compiling.

---

### Step 4: Compile `barter.yml` Version 2 (`build_ocp_barter.py`)

1. Run `build_ocp_barter.py` to merge `gemini_classified_results.csv`, `dungeon_mvp_db_reference.csv`, `input/ocp_consumables_misc.csv`, and your local `db/re/item_db_*.yml` + `npc/*/warps/`.
2. The script automatically:
* Routes all non-equipment (`Usable`/`Etc`) to **OCP Supply Quartermaster** in `izlude` (`132, 148`).
* Assigns Tier pricing (`C`: 1M + 30x loot, `B`: 5M + 60x loot, `A`: 20M + 100x loot, `S`: 60M + 150x loot + **5x MVP drop**), scaling material quantities down if the chosen drop has `< 20%` rate.
* Splits any dungeon with **> 25 items** into two side-by-side NPCs (`Armory` vs. `Relics`) using verified arrival coordinates from your warp scripts and valid sprites from `e_job_types`.
* Writes `ocp_equip_final_enriched.csv` and `db/import/barter.yml` (`Header.Version: 2`).



---

### Step 5: Reload & Verify In-Game

1. In your rAthena `map-server` console (or in-game with a GM account), reload the barter database:
```text
@reloadbarterdb

```


*(If `@reloadbarterdb` is unavailable on your revision, restart `map-server.exe`.)*
2. Check the `map-server` console log for any `[Warning]` or `[Error]` lines on `db/import/barter.yml` (such as invalid coordinates on an indoor map or unknown `AegisName`).
3. `@warp` to `izlude` and 2–3 dungeon entrances (e.g., `prt_sewb1`, `gl_chyard`, `thor_v01`) to confirm the NPC sprites, coordinates, Zeny costs, and required materials render cleanly in the client barter window.
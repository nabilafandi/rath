import csv
import os
import re
import time
from typing import Literal
from google import genai
from google.genai import types
from pydantic import BaseModel, Field

# --- CONFIGURATION ---
ENV_PATH = r"C:\Users\nabil\3D Objects\Rathena\Server\pyscripts\webscrap\.env"

RATHENA_ROOT = r"C:\Users\nabil\3D Objects\Rathena\Server"
WEB_SCRAP_DIR = os.path.join(RATHENA_ROOT, "pyscripts", "webscrap")

INPUT_CSV = os.path.join(WEB_SCRAP_DIR, "input", "ocp_equip_deduped.csv")
REF_CSV = os.path.join(WEB_SCRAP_DIR, "gemini_batches", "dungeon_mvp_db_reference.csv")
OUTPUT_CSV = os.path.join(WEB_SCRAP_DIR, "gemini_classified_results.csv")

BATCH_SIZE = 40

DUNGEONS = [
    "Prontera Culvert",          # 1
    "Payon Cave",                # 2
    "Ant Hell",                  # 3
    "Orc Dungeon",               # 4
    "Byalan Island",             # 5
    "Sunken Ship",               # 6
    "Pyramid",                   # 7
    "Sphinx",                    # 8
    "Toy Factory",               # 9
    "Mjolnir Dead Pit",          # 10
    "Einbroch Mine Dungeon",     # 11
    "Clock Tower",               # 12
    "Geffen Dungeon",            # 13
    "Glast Heim",                # 14
    "Magma Dungeon",             # 15
    "Juperos Ruins",             # 16
    "Kiel Robot Factory",        # 17
    "Rachel Sanctuary",          # 18
    "Odin Temple",               # 19
    "Abyss Lake Dungeon",        # 20
    "Thanatos Tower",            # 21
    "Nidhoggur's Dungeon",       # 22
    "Scaraba Hall",              # 23
    "Nameless Island Abbey",     # 24
    "Thor Volcano",              # 25
    "Bio Laboratory",            # 26
]

TIER_DUNGEON_BANDS = {
    "C": DUNGEONS[0:8],     # Prontera Culvert -> Sphinx
    "B": DUNGEONS[4:14],    # Byalan Island -> Glast Heim
    "A": DUNGEONS[11:21],   # Clock Tower -> Thanatos Tower
    "S": DUNGEONS[13:26],   # Glast Heim -> Bio Laboratory
}


class ClassifiedItem(BaseModel):
    item_id: int = Field(description="Exact numeric item_id from input.")
    tier: Literal["C", "B", "A", "S"] = Field(
        description="Power tier: C (starter), B (mid-game), A (strong build-enabler), S (endgame chase gear)."
    )
    assigned_dungeon: str = Field(
        description="Exact dungeon name from the 26-dungeon reference table."
    )
    reason: str = Field(
        description="Brief 1-sentence reason for tier and dungeon theme match."
    )


class BatchClassificationResult(BaseModel):
    items: list[ClassifiedItem]


def load_env_file(env_path: str):
    if not os.path.exists(env_path):
        raise FileNotFoundError(f".env file not found at: {env_path}")
    with open(env_path, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, val = line.split("=", 1)
            os.environ[key.strip()] = val.strip().strip('"').strip("'")


def get_available_models(client) -> list[str]:
    """Queries the API for active text-generation Gemini models on this key."""
    preferred_order = [
        "gemini-3.5-flash-lite",
        "gemini-3.5-flash",
        "gemini-3-flash-preview",
        "gemini-2.5-flash-lite",
        "gemini-2.0-flash",
    ]
    available = []
    for m in client.models.list():
        name = m.name.replace("models/", "")
        if "gemini" in name and "embedding" not in name and "image" not in name and "veo" not in name:
            available.append(name)

    ordered = [m for m in preferred_order if m in available]
    ordered += [m for m in available if m not in ordered]
    print(f"Available models on key: {ordered}")
    return ordered or ["gemini-3.5-flash-lite"]


def generate_with_retry(client, models, system_instruction, prompt_text, max_retries=5):
    """Retries on 429/503 spikes with 65s cooldown for free-tier RPM/TPM window resets."""
    for model_name in models:
        for attempt in range(1, max_retries + 1):
            try:
                return client.models.generate_content(
                    model=model_name,
                    contents=prompt_text,
                    config=types.GenerateContentConfig(
                        system_instruction=system_instruction,
                        temperature=0.1,
                        response_mime_type="application/json",
                        response_schema=BatchClassificationResult,
                    ),
                )
            except Exception as e:
                err_str = str(e)
                if "404" in err_str or "NOT_FOUND" in err_str:
                    print(f"  [!] {model_name} not supported for generateContent, trying next model...")
                    break
                if "429" in err_str or "503" in err_str or "UNAVAILABLE" in err_str or "RESOURCE_EXHAUSTED" in err_str:
                    wait_sec = 65 if "429" in err_str or "RESOURCE_EXHAUSTED" in err_str else 15 * attempt
                    print(f"  [!] {model_name} rate-limited/busy ({attempt}/{max_retries}), waiting {wait_sec}s...")
                    time.sleep(wait_sec)
                else:
                    raise
    raise RuntimeError("All models exhausted retries. Re-run script to resume from checkpoint.")


def clean_text(text: str, max_len: int = 450) -> str:
    if not text:
        return ""
    text = re.sub(r"_{5,}", " // ", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text[:max_len]


def build_system_instruction(ref_csv_path: str) -> str:
    dungeon_lines = []
    with open(ref_csv_path, "r", encoding="utf-8-sig") as f:
        for row in csv.DictReader(f):
            dungeon_lines.append(
                f"{row['rank']}. {row['dungeon_name']} (Entrance: {row['db_entrance_map']}, AvgLv: {row['avg_mob_level']}) | "
                f"Mats: [{row['top_etc_materials_with_id_aegis']}] | "
                f"MVP ({row['mvp_match_type']}): {row['mvp_details_with_id_aegis']}"
            )

    return f"""You are a Ragnarok Online Renewal game balance designer classifying Overseas Care Package (OCP) equipment for a solo-progression barter system.

### TIER RULES (Max Tier is S):
- C: Starter/early gear, minor flat stats, niche effects (>5% box drop rate).
- B: Solid mid-game gear, moderate single-skill or elemental boosts (2.73% - 5% drop rate).
- A: Strong build-enabler, multi-refine scaling, good ACD/VCT/damage modifiers (1.01% - 2.73% drop rate).
- S: Endgame chase gear (0.34% and top 1.01% items with massive skill multipliers, ignore DEF/MDEF, all-stat scaling, or transcendent power). Tier S items require 5x MVP drops from the paired MVP.

### ALLOWED DUNGEONS (Ordered Low to High Level — use exact dungeon_name):
{chr(10).join(dungeon_lines)}

### MATCHING & PACING RULES:
1. Match each item's lore, element, race bonus, or class flavor to the most fitting dungeon above.
2. Enforce level progression pacing:
   - Tier C items MUST go to dungeons #1–#8 (Prontera Culvert through Sphinx).
   - Tier B items MUST go to dungeons #5–#14 (Byalan Island through Glast Heim).
   - Tier A items MUST go to dungeons #12–#21 (Clock Tower through Thanatos Tower).
   - Tier S items MUST go to dungeons #14–#26 (Glast Heim through Bio Laboratory).
3. Return EVERY item_id provided in the user batch."""


def clamp_dungeon_to_tier(tier: str, dungeon: str) -> str:
    allowed = TIER_DUNGEON_BANDS[tier]
    if dungeon in allowed:
        return dungeon
    if dungeon in DUNGEONS:
        idx = DUNGEONS.index(dungeon)
        min_idx = DUNGEONS.index(allowed[0])
        max_idx = DUNGEONS.index(allowed[-1])
        return DUNGEONS[max(min_idx, min(idx, max_idx))]
    return allowed[len(allowed) // 2]


def main():
    load_env_file(ENV_PATH)
    client = genai.Client(api_key=os.environ["GEMINI_API_KEY"])
    models = get_available_models(client)
    system_instruction = build_system_instruction(REF_CSV)

    with open(INPUT_CSV, "r", encoding="utf-8-sig") as f:
        all_rows = list(csv.DictReader(f))

    done_ids = set()
    file_exists = os.path.exists(OUTPUT_CSV)
    if file_exists:
        with open(OUTPUT_CSV, "r", encoding="utf-8-sig") as f:
            for r in csv.DictReader(f):
                if r.get("item_id"):
                    done_ids.add(int(r["item_id"]))

    pending_rows = [r for r in all_rows if int(r["item_id"]) not in done_ids]
    if not pending_rows:
        print("All items are already classified!")
        return

    total_batches = (len(pending_rows) + BATCH_SIZE - 1) // BATCH_SIZE
    print(f"Classifying {len(pending_rows)} remaining items across {total_batches} batches...")

    fieldnames = ["item_id", "tier", "assigned_dungeon", "reason"]
    with open(OUTPUT_CSV, "a", newline="", encoding="utf-8-sig") as out_f:
        writer = csv.DictWriter(out_f, fieldnames=fieldnames)
        if not file_exists:
            writer.writeheader()

        for b_idx in range(total_batches):
            chunk = pending_rows[b_idx * BATCH_SIZE : (b_idx + 1) * BATCH_SIZE]
            prompt_lines = ["Classify these OCP equipment items:\n"]
            for r in chunk:
                desc = clean_text(r.get("description", ""), max_len=450)
                script = clean_text(r.get("script", ""), max_len=350)
                prompt_lines.append(
                    f"- ID: {r['item_id']} | Name: {r['item_name']} [{r['aegis_name']}] | "
                    f"Slot: {r['category']} | Rate: {r['droprate_pct']} | Date: {r['date_added']}\n"
                    f"  Desc: {desc}\n"
                    f"  Script: {script}"
                )

            print(f"[Batch {b_idx + 1}/{total_batches}] Sending {len(chunk)} items...")
            response = generate_with_retry(client, models, system_instruction, "\n".join(prompt_lines))

            parsed = BatchClassificationResult.model_validate_json(response.text)
            for item in parsed.items:
                valid_dungeon = clamp_dungeon_to_tier(item.tier, item.assigned_dungeon)
                writer.writerow({
                    "item_id": item.item_id,
                    "tier": item.tier,
                    "assigned_dungeon": valid_dungeon,
                    "reason": item.reason,
                })
            out_f.flush()
            print(f"  -> Saved {len(parsed.items)} classified items.")

            if b_idx < total_batches - 1:
                time.sleep(12)

    print(f"\nDone! Classifications saved to {OUTPUT_CSV}.")


if __name__ == "__main__":
    main()
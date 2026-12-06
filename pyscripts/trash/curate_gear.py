import os
import time
import pandas as pd
from typing import Literal, List
from pydantic import BaseModel
import ollama

INPUT_CSV = "master_locked_gear.csv"
OUTPUT_CSV = "curated_locked_gear.csv"
MODEL = "qwen2.5-coder:7b"  # Or "qwen2.5:7b" if you already pulled that one
BATCH_SIZE = 5              # Smaller batches prevent sustained 100% GPU power spikes
BATCH_DELAY = 1.0           # Seconds to rest between batches so GPU/PSU rails cool down

# Strict schema so Ollama only outputs valid tags
class ItemTag(BaseModel):
    item_id: int
    power_tier: Literal["Cosmetic", "Tier1_Early", "Tier2_Mid", "Tier3_Endgame", "OP_Quarantine"]
    archetype: Literal[
        "Pure_Visual",
        "Leveling_Utility",
        "AutoSpell",
        "Crit_Melee",
        "Cast_Magic",
        "Ranged_Skill",
        "Tank_Support",
        "Class_Specific",
    ]
    theme: Literal[
        "Rune_Midgarts_Royal",
        "Schwarzwald_Steampunk",
        "Arunafeltz_Valkyrie",
        "Payon_Eastern_Myth",
        "Morroc_Desert_Demon",
        "Glast_Heim_Cursed",
        "Jotunheim_Fae_Nature",
        "Comodo_Beach_Festival",
        "Geffen_Arcane_Magic",
        "Norse_Mythic_MVP",
    ]

class BatchResult(BaseModel):
    items: List[ItemTag]

SYSTEM_PROMPT = """You are a Ragnarok Online (rAthena Renewal) game balance and lore designer.
Classify each item based on its Name, Category, ATK/MATK/DEF, and Script/EquipScript:

Power Tiers:
- Cosmetic: No combat stats or pure visual costume.
- Tier1_Early: Minor stats (AllStats +1~3, low ATK/MATK, basic EXP/drop utility).
- Tier2_Mid: Solid mid-game build enablers (specific skill damage +10~25%, decent auto-casts, standard Shadow gear).
- Tier3_Endgame: Strong late-game gear (high refine scaling via getrefine(), ignore DEF/MDEF, high skill/variable cast bonuses).
- OP_Quarantine: Broken power-creep items (+40% or more skill damage, massive AllStats, absurd flat/fixed cast reduction).

Ragnarok Themes (pick the closest cultural, geographic, or lore match):
- Rune_Midgarts_Royal: Prontera royalty, knights, crusaders, Poring/Baphomet mascots, classic Midgard heraldry.
- Schwarzwald_Steampunk: Einbroch/Lighthalzen tech, goggles, gears, alchemists, mechanics, Bio-Lab/rebellion themes.
- Arunafeltz_Valkyrie: Rachel religion, pope/priest vestments, angel wings, halos, Freya/Odin holy motifs.
- Payon_Eastern_Myth: Payon, Amatsu, Kunlun, Louyang, Ayothaya; foxes, ninjas, samurai, eastern spirits.
- Morroc_Desert_Demon: Morroc assassins, desert wear, Egyptian/pharaoh motifs, Satan Morroc, Thanatos demonic gear.
- Glast_Heim_Cursed: Undead, ghosts, necromancers, dark knights, Niffleheim/Glast Heim cursed relics.
- Jotunheim_Fae_Nature: Eclage/Splendide fairies, elf ears, flowers, cute animals, Mora/Moscovia woodland spirits.
- Comodo_Beach_Festival: Comodo/Brasilis/Alberta leisure, food/drink hats, sunglasses, musical/bard/dancer festival wear.
- Geffen_Arcane_Magic: Geffen wizards/sages, pointed hats, spellbooks, Clock Tower/arcane rune aesthetics.
- Norse_Mythic_MVP: End-game Norse mythology (Loki, Fenrir, Valkyrie, Surt) and iconic MVP boss replicas."""

def is_pure_cosmetic(row) -> bool:
    script = str(row.get("Script", "")).strip()
    eq_script = str(row.get("EquipScript", "")).strip()
    cat = str(row.get("Category", "")).strip()
    stats_zero = (
        float(row.get("ATK", 0) or 0) == 0
        and float(row.get("MATK", 0) or 0) == 0
        and float(row.get("DEF", 0) or 0) == 0
    )
    return cat == "Costume" or (script in ("", "nan", "None") and eq_script in ("", "nan", "None") and stats_zero)

def main():
    df = pd.read_csv(INPUT_CSV)

    # Resume from existing output if available
    if os.path.exists(OUTPUT_CSV):
        done_df = pd.read_csv(OUTPUT_CSV)
        done_ids = set(done_df["Id"].tolist())
        results = done_df.to_dict("records")
        print(f"Resuming: {len(done_ids)} items already processed.")
    else:
        done_ids = set()
        results = []

    pending = df[~df["Id"].isin(done_ids)].to_dict("records")
    ai_queue = []

    # Pass 1: Fast deterministic filter for empty-script cosmetics
    for row in pending:
        if is_pure_cosmetic(row):
            row["PowerTier"] = "Cosmetic"
            row["Archetype"] = "Pure_Visual"
            row["Theme"] = "Rune_Midgarts_Royal"
            results.append(row)
        else:
            ai_queue.append(row)

    pd.DataFrame(results).to_csv(OUTPUT_CSV, index=False)
    print(f"Fast-tagged {len(pending) - len(ai_queue)} pure cosmetics. Sending {len(ai_queue)} items to Ollama...")

    # Pass 2: Small-batch AI classification with GPU cooldown pauses
    for i in range(0, len(ai_queue), BATCH_SIZE):
        batch = ai_queue[i : i + BATCH_SIZE]
        prompt_lines = []
        for r in batch:
            prompt_lines.append(
                f"ID: {r['Id']} | Name: {r.get('Name')} | Cat: {r.get('Category')} | "
                f"ATK:{r.get('ATK',0)} MATK:{r.get('MATK',0)} DEF:{r.get('DEF',0)} | "
                f"Script: {r.get('Script','')} | EquipScript: {r.get('EquipScript','')}"
            )

        try:
            response = ollama.chat(
                model=MODEL,
                messages=[
                    {"role": "system", "content": SYSTEM_PROMPT},
                    {"role": "user", "content": "\n".join(prompt_lines)},
                ],
                format=BatchResult.model_json_schema(),
                options={
                    "temperature": 0,
                    "num_ctx": 2048,  # Caps VRAM/compute burst per batch
                },
            )

            parsed = BatchResult.model_validate_json(response.message.content)
            tag_map = {item.item_id: item for item in parsed.items}
        except Exception as e:
            print(f"Batch at index {i} failed ({e}), marking as Unclassified and continuing...")
            tag_map = {}

        for r in batch:
            tag = tag_map.get(int(r["Id"]))
            if tag:
                r["PowerTier"] = tag.power_tier
                r["Archetype"] = tag.archetype
                r["Theme"] = tag.theme
            else:
                r["PowerTier"] = "Unclassified"
                r["Archetype"] = "Leveling_Utility"
                r["Theme"] = "Rune_Midgarts_Royal"
            results.append(r)

        pd.DataFrame(results).to_csv(OUTPUT_CSV, index=False)
        print(f"Saved {len(results)}/{len(df)} total rows...")

        # Brief pause so GPU boost clocks and PSU rails don't stay pinned at 100%
        time.sleep(BATCH_DELAY)

if __name__ == "__main__":
    main()
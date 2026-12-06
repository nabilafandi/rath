import csv
import re
from pathlib import Path

INPUT_FILE = "pyscripts/box.csv"
OUTPUT_FILE = "pyscripts/rated_boxes.csv"

# 1. Explicit ID overrides (for legacy/ambiguous names)
EXPLICIT_IDS = {
    603: ("Combat", "Classic / 2nd Class", 45, 75),      # Old_Blue_Box
    617: ("Combat", "Classic / 2nd Class", 55, 85),      # Old_Violet_Box
    12023: ("Combat", "Classic / 2nd Class", 45, 75),    # Giftbox_China
    12106: ("Combat", "Classic / 2nd Class", 45, 75),    # Accessory_Box
    12107: ("Costume", "Cosmetic / Mask", 0, 0),         # Wrapped_Mask
    14735: ("Costume", "Costama Egg", 0, 0),             # Costama_Egg22
    17481: ("Costume", "Costama Egg", 0, 0),             # Costama_Egg21
    9515: ("Combat", "Late 3rd Job / Ep 16-17.2", 155, 185), # Ein_1HITEMbox
    9932: ("Combat", "Mid 3rd Job", 120, 150),           # Royal_Secret_Box
    23772: ("Combat", "Late 3rd Job / Ep 16-17.2", 160, 185), # EP17_1_SPC01
    23986: ("Combat", "Late 3rd Job / Ep 16-17.2", 155, 185), # Odin_itembox
    23992: ("Combat", "Late 3rd Job / Ep 16-17.2", 165, 185), # Bio_W_Box
    100152: ("Combat", "Novice / Starter", 1, 40),       # GoldPCBang_ShieldBox
    100347: ("Combat", "Late 3rd Job / Ep 16-17.2", 160, 185), # 2020_Goal_Gift_Box
    100585: ("Combat", "Endgame / 4th Job", 190, 250),   # Thanatos_Pendant_Box
    101166: ("Combat", "Late 3rd Job / Ep 16-17.2", 160, 185), # Kr_B_Special05
    101925: ("Combat", "Endgame / 4th Job", 190, 250),   # Cvt_Wing_Box
    102016: ("Combat", "Late 3rd Job / Ep 16-17.2", 155, 185), # F_Ein_1HDAGGER_Box
}

# 2. Non-Combat Pattern Rules (Evaluated before combat tiers)
NON_COMBAT_RULES = [
    # Costumes & Hairstyles
    (r"(costume|costama|cowlick|straight_pony|loose_wave|invisible_box|hat_box|hat_fes|marcher_hat|sunglasses|balloon_box|cheer_scarf|lolli_pop)",
     "Costume", "Cosmetic / Costume", 0, 0),
    # Pets
    (r"(pet_egg|pet_scroll|angeling_package|deviling_package)",
     "Pet", "Pet Egg / Taming", 0, 0),
    # Consumables / Buffs / Coupons
    (r"(clover_box|bgum|mouth_box|candy_box|boost_atk|boost_ele|scroll_of_(life|thews|darkness|holiness)|ticket_gift|pcbang_coupon|mileagebox|kafra_box|travel_sack)",
     "Consumable", "Buff / Utility / Coupon", 0, 0),
]

# 3. Combat Progression Rules (Top-to-bottom priority: Endgame -> Starter)
COMBAT_RULES = [
    # Lv 190 - 250: Endgame / 4th Job / Ep 18-20
    (r"(antiquit|poenetentia|thanatos_pendant|cvt_wing)",
     "Combat", "Endgame / 4th Job", 190, 250),

    # Lv 155 - 185: Late 3rd Job / Ep 16-17.2
    (r"(hero_weapon|bio_|bioweapon|ein_|os_helm|shadow_cube|shadow_box|mammoth|exp_shield|exp_weapon|infinity_shield|viva_adul|booster230|tree_of_sprout|main_lucky_box|m_(armor|shoes|earring|pendant)_box)",
     "Combat", "Late 3rd Job / Ep 16-17.2", 155, 185),

    # Lv 120 - 150: Mid 3rd Job (OGH / Temporal / 2015-2018 Chase)
    (r"(cachua_|time_guardian|temporal_|time_overload|bundle_a|sealed_|mad_bunny|bloodyknight|magical_booster|overwhelm_armor|powerful_helm|gunslinger_box|amistr_box|ribel_jumping|angelporing|mini_fan|cat_head_dress|201[5-8]_|midgard|chronosian|epic_heroes|majestic_lucky|lastangel|ganymede|sanctuary_lucky|valkyrie_lucky|sograt_lucky|undine_lucky|cyborg_lucky|bloody_scroll|ice_scroll|asgard_scroll|infinity_scroll|shadow_scroll2|starsoul|season_evt|sentimental_scroll|general_scroll|green_scroll|happy_box|august_lucky|agust_lucky|poring_scroll|may_rainbow|july_lucky|piamette|happy_balloon|spring_festival|requiem_scroll|thanks_giving|buddah_scroll|sweet_midgard|sapphire_egg|lunar_new_year|prizeofhero|blueboxofquestions)",
     "Combat", "Mid 3rd Job", 120, 150),

    # Lv 80 - 115: Transcendent / Early 3rd Job (2011-2014 / RWC / Zodiac / Upgraded)
    (r"(upg_|hairtail|spearfish|malang_crab|rwc_|half_(asprika|megin|brysing|brynhild)|zodiac_|_diadem_|_crown_|aries_scroll|ms_(leo|virgo|scorpio|cancer)|_type_scroll|dragon_egg|gryphon_egg|angel_scroll|devil_scroll|bacsojin|boitata|sakura|indigo_scroll|violet_scroll|blue_scroll|garuda_scroll|vocation_scroll|heaven_scroll|pope_scroll|patron_scroll|goldentreasure|lucky_egg|easter_scroll|gold_box|idn_|tw_|splash_scroll|mercury_scroll|flame_light|bi_hwang|je_un|yong_kwang|my_scroll|2011_rwc|summer_scroll)",
     "Combat", "Transcendent / Early 3rd Job", 80, 115),

    # Lv 1 - 40: Novice / Starter (Basic rental weapons, shields, beginner packs)
    (r"(novice_set|stater_a|booster_pack|high_weapon|weapon_box_(sword|dagger|axe|spear)|claymore_c|jamadhar_c|orcish_axe_c|two_handed_axe_c|pike_c|lance_c|encyclopedia_c|fist_c|guitar_c|rante_c|damascus_c|flamberge_c|stunner_c|muffler_c|valkyrja.*shield|anti_demon_shield|a_demon_shield|(ring|necklace|rosary)_box)",
     "Combat", "Novice / Starter", 1, 40),

    # Lv 45 - 75: Classic / 2nd Class (High-tier Pre-Renewal rental gear)
    (r"(executioner|infiltrator|bloody_roar|unholy_touch|right_epsilon|brood_axe|tomahawk|great_axe|doom_slayer|skewer|mighty_staff|survival_rod|healing_staff|s_healing|staff_healing|kaiser_knuckle|combat_knife|wasteland_outlaw|lever_act|huuma_giant|shelter_resist|spiritual_tunic|spritual_tunic|recuperative|refresh_shoes|cloak_of_survival|clack_of_servival|sylphid_manteau|all_in_one_ring|lucky_clip|skul_ring|ring_of_reson|caracas_ring|freyja_overcoat|umbala_spirit|splendid_box|mother_love|closedmind|aegis_)",
     "Combat", "Classic / 2nd Class", 45, 75),
]


def classify_box(item_id: int, aegis_name: str, group_name: str):
    if item_id in EXPLICIT_IDS:
        return EXPLICIT_IDS[item_id]

    target = f"{aegis_name} {group_name}".lower()

    # Check non-combat first
    for pattern, cat, tier, min_lv, max_lv in NON_COMBAT_RULES:
        if re.search(pattern, target):
            return cat, tier, min_lv, max_lv

    # Check combat tiers
    for pattern, cat, tier, min_lv, max_lv in COMBAT_RULES:
        if re.search(pattern, target):
            return cat, tier, min_lv, max_lv

    # Fallback by ID range if name didn't match any pattern
    if item_id >= 102000:
        return "Combat", "Endgame / 4th Job", 190, 250
    elif item_id >= 100000:
        return "Combat", "Late 3rd Job / Ep 16-17.2", 155, 185
    elif item_id >= 22500:
        return "Combat", "Mid 3rd Job", 120, 150
    elif item_id >= 14300:
        return "Combat", "Transcendent / Early 3rd Job", 80, 115
    else:
        return "Combat", "Classic / 2nd Class", 45, 75


def main():
    input_path = Path(INPUT_FILE)
    if not input_path.exists():
        print(f"Error: {INPUT_FILE} not found.")
        return

    raw_text = input_path.read_text(encoding="utf-8-sig").strip()
    lines = [line for line in raw_text.splitlines() if line.strip()]

    # Auto-detect delimiter (tab vs comma)
    delimiter = "\t" if "\t" in lines[0] else ","
    reader = csv.reader(lines, delimiter=delimiter)

    rows_out = []
    for row in reader:
        if len(row) < 2:
            continue
        # Skip header row if present
        if not row[0].strip().isdigit():
            continue

        item_id = int(row[0].strip())
        aegis_name = row[1].strip()
        group_name = row[2].strip() if len(row) > 2 else ""

        category, tier, min_lv, max_lv = classify_box(item_id, aegis_name, group_name)
        suggested_lv = (min_lv + max_lv) // 2 if category == "Combat" else 0

        rows_out.append({
            "ID": item_id,
            "AegisName": aegis_name,
            "GroupName": group_name,
            "Category": category,
            "Tier": tier,
            "Min_Mob_Lv": min_lv,
            "Max_Mob_Lv": max_lv,
            "Suggested_Mob_Lv": suggested_lv,
        })

    with open(OUTPUT_FILE, "w", newline="", encoding="utf-8") as f:
        fieldnames = [
            "ID", "AegisName", "GroupName", "Category",
            "Tier", "Min_Mob_Lv", "Max_Mob_Lv", "Suggested_Mob_Lv"
        ]
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows_out)

    # Summary printout
    summary = {}
    for r in rows_out:
        key = f"{r['Category']} | {r['Tier']} (Lv {r['Min_Mob_Lv']}-{r['Max_Mob_Lv']})"
        summary[key] = summary.get(key, 0) + 1

    print(f"Processed {len(rows_out)} boxes -> {OUTPUT_FILE}\n")
    for k, count in sorted(summary.items()):
        print(f"  {count:3d}x  {k}")


if __name__ == "__main__":
    main()
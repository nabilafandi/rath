import re
import pandas as pd

INPUT_CSV = "master_locked_gear.csv"
OUTPUT_CSV = "categorized_locked_gear.csv"

# Regex rules for high-impact rAthena script bonuses
OP_PATTERNS = [
    (r"bskillatk\b[^;]*,\s*([3-9]\d|\d{3,})", "Skill damage >= 30%"),
    (r"bdelayrate\b\s*,\s*-([1-9]\d|\d{2,})", "After-cast delay reduction >= 10%"),
    (r"bfixedcast\b\s*,\s*-([5-9]\d{2}|\d{4,})", "Fixed cast reduction >= 0.5s"),
    (r"bfixedcastrate\b\s*,\s*-([5-9]\d|100)", "Fixed cast rate reduction >= 50%"),
    (r"bignoredefracerate\b[^;]*,\s*([5-9]\d|100)", "Ignore DEF rate >= 50%"),
    (r"bignoremdefracerate\b[^;]*,\s*([5-9]\d|100)", "Ignore MDEF rate >= 50%"),
    (r"bnosizefix\b", "Nullifies weapon size penalty"),
    (r"badd(?:race|ele|size)\b[^;]*,\s*([3-9]\d|\d{3,})", "Damage modifier >= 30%"),
]

TIER3_KEYWORDS = [
    (r"getrefine\s*\(", "Refine-scaling script"),
    (r"bskillatk\b", "Skill damage modifier"),
    (r"bskillcooldown\b", "Skill cooldown reduction"),
    (r"bignoredef(?:race|racerate|class)\b", "Ignore DEF"),
    (r"bignoremdef(?:race|racerate|class)\b", "Ignore MDEF"),
    (r"bdelayrate\b", "After-cast delay modifier"),
    (r"bfixedcast(?:rate)?\b", "Fixed cast modifier"),
    (r"bvariablecastrate\b", "Variable cast rate modifier"),
    (r"b(?:atk|matk)rate\b\s*,\s*([1-9]\d)", "ATK/MATK % >= 10%"),
    (r"baspdrate\b\s*,\s*([1-9]\d)", "ASPD % >= 10%"),
]

TIER2_KEYWORDS = [
    (r"badd(?:race|ele|size)\b", "Racial/Element/Size damage"),
    (r"bsub(?:race|ele|size)\b", "Racial/Element/Size resistance"),
    (r"bmagicadd(?:race|ele|size)\b", "Magic racial/element/size damage"),
    (r"bautospell(?:whenhit)?\b", "Autocast proc"),
    (r"bcritatkrate\b", "Critical damage modifier"),
    (r"b(?:atk|matk)rate\b", "ATK/MATK % modifier"),
    (r"bhealpower\b", "Heal power modifier"),
    (r"busesprate\b", "SP consumption modifier"),
    (r"bmax(?:hp|sp)rate\b", "Max HP/SP % modifier"),
]

TIER1_KEYWORDS = [
    (r"b(?:str|agi|vit|int|dex|luk|allstats)\b", "Flat primary stats"),
    (r"bmax(?:hp|sp)\b", "Flat HP/SP"),
    (r"b(?:baseatk|matk|hit|flee|crit|aspd)\b", "Flat secondary stats"),
    (r"b(?:exp|drop)addrace\b", "EXP/Drop rate boost"),
    (r"skill\s+\"?(?:al_teleport|al_heal|al_incagi|al_blessing)\"?", "Utility active skill"),
]


def classify_row(row: pd.Series) -> tuple[str, str]:
    category = str(row.get("Category", "")).strip()
    equip_lv = pd.to_numeric(row.get("EquipLevelMin", 0), errors="coerce")
    equip_lv = 0 if pd.isna(equip_lv) else int(equip_lv)

    atk = pd.to_numeric(row.get("ATK", 0), errors="coerce") or 0
    matk = pd.to_numeric(row.get("MATK", 0), errors="coerce") or 0
    defense = pd.to_numeric(row.get("DEF", 0), errors="coerce") or 0

    # Combine all script columns into one normalized string
    full_script = " ".join(
        str(row.get(col, ""))
        for col in ("Script", "EquipScript", "UnEquipScript")
        if pd.notna(row.get(col))
    ).lower()

    has_script = bool(full_script.strip())
    has_base_stats = (atk > 0) or (matk > 0) or (defense > 0)

    # 1. Pure Cosmetics (no scripts and no combat stats)
    if category.lower() == "costume" and not has_script and not has_base_stats:
        return "Cosmetic", "Pure visual costume"
    if not has_script and not has_base_stats:
        return "Cosmetic", "Empty script and zero stats"

    # 2. OP Quarantine (jRO/kRO power creep)
    op_hits = [reason for pattern, reason in OP_PATTERNS if re.search(pattern, full_script)]
    if op_hits:
        return "OP_Quarantine", "; ".join(op_hits)

    # 3. Tier 3: Endgame / Meta-defining
    t3_hits = [reason for pattern, reason in TIER3_KEYWORDS if re.search(pattern, full_script)]
    if t3_hits or equip_lv >= 130:
        if equip_lv >= 130 and not t3_hits:
            t3_hits.append(f"High EquipLevelMin ({equip_lv})")
        return "Tier3_Endgame", "; ".join(t3_hits)

    # 4. Tier 2: Mid-game / Build-enabling / Shadow Gear
    t2_hits = [reason for pattern, reason in TIER2_KEYWORDS if re.search(pattern, full_script)]
    if t2_hits or category.lower() == "shadow" or (70 <= equip_lv < 130):
        if category.lower() == "shadow" and not t2_hits:
            t2_hits.append("Shadow equipment")
        elif 70 <= equip_lv < 130 and not t2_hits:
            t2_hits.append(f"Mid EquipLevelMin ({equip_lv})")
        return "Tier2_Mid", "; ".join(t2_hits)

    # 5. Tier 1: Early / Leveling Utility
    t1_hits = [reason for pattern, reason in TIER1_KEYWORDS if re.search(pattern, full_script)]
    if t1_hits or has_base_stats or has_script:
        if not t1_hits:
            t1_hits.append("Basic stats or minor custom script")
        return "Tier1_Early", "; ".join(t1_hits)

    return "Cosmetic", "Fallback unscripted item"


def main():
    df = pd.read_csv(INPUT_CSV)

    results = df.apply(classify_row, axis=1)
    df["PowerTier"] = [r[0] for r in results]
    df["TierReason"] = [r[1] for r in results]

    df.to_csv(OUTPUT_CSV, index=False)

    print("=== PowerTier Distribution ===")
    print(df["PowerTier"].value_counts().to_string())
    print(f"\nSaved categorized list to: {OUTPUT_CSV}")


if __name__ == "__main__":
    main()
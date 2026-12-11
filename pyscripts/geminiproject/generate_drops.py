import csv
import os
from collections import defaultdict

# ================= CONFIGURATION =================
INPUT_CSV = r"C:\Users\nabil\3D Objects\Rathena\Server\pyscripts\geminiproject\input_csv\mob_spread_result.csv"
OUTPUT_NPC_SCRIPT = "npc/custom/custom_mob_drops.txt"

# False = exact CSV rate (e.g., 511 = flat 5.11%).
# True  = multiplies by server's item_rate_equip (100 = 1x).
SCALE_WITH_SERVER_RATE = False
# =================================================


def parse_csv(csv_path):
    mob_rows = defaultdict(list)
    total_rows = 0

    with open(csv_path, "r", encoding="utf-8-sig") as f:
        sample = f.read(4096)
        f.seek(0)
        dialect = csv.Sniffer().sniff(sample, delimiters="\t,")
        for row in csv.DictReader(f, dialect=dialect):
            if not row.get("Item_ID") or not row.get("Mob_ID"):
                continue
            total_rows += 1
            mob_rows[int(row["Mob_ID"])].append({
                "item_id": int(row["Item_ID"]),
                "item_name": row["Name"].strip(),
                "mob_name": row["Mob_Name"].strip(),
                "category": row["Mob_Category"].strip().upper(),
                "rate": int(row["Drop_Rate_10000"]),
            })

    print(f"[INFO] Parsed {total_rows} rows across {len(mob_rows)} unique mobs.")
    return mob_rows


def build_npc_script(mob_rows):
    os.makedirs(os.path.dirname(OUTPUT_NPC_SCRIPT) or ".", exist_ok=True)
    total_script_drops = 0

    lines = [
        "//===== rAthena Script =======================================",
        "//= Custom Mob Drop Table (All Categories: MVP, Boss, Normal)",
        "//============================================================",
        "",
        "-	script	CustomMobDropHandler	-1,{",
        "OnInit:",
    ]

    for mob_id in sorted(mob_rows.keys()):
        entries = mob_rows[mob_id]
        seen = set()
        ids, rates, notes = [], [], []
        for e in entries:
            if e["item_id"] in seen:
                continue
            seen.add(e["item_id"])
            ids.append(str(e["item_id"]))
            rates.append(str(e["rate"]))
            notes.append(f"{e['item_name']} ({e['rate']/100:.2f}%)")
            total_script_drops += 1

        mob_name = entries[0]["mob_name"].replace('"', "'")
        cat = entries[0]["category"]
        lines.append(f"	// [{cat}] {mob_name}: {', '.join(notes)}")
        lines.append(f"	setarray .id_{mob_id}[0], {', '.join(ids)};")
        lines.append(f"	setarray .rt_{mob_id}[0], {', '.join(rates)};")

    lines.extend([
        "	end;",
        "",
        "OnNPCKillEvent:",
        "	if (!killedrid) end;",
        '	.@size = getarraysize(getd(".id_" + killedrid));',
        "	if (!.@size) end;",
        "",
        '	copyarray .@ids[0], getd(".id_" + killedrid + "[0]"), .@size;',
        '	copyarray .@rts[0], getd(".rt_" + killedrid + "[0]"), .@size;',
        "	getmapxy(.@map$, .@x, .@y, BL_PC);",
        "",
        "	for (.@i = 0; .@i < .@size; .@i++) {",
        "		.@rate = .@rts[.@i];",
    ])

    if SCALE_WITH_SERVER_RATE:
        lines.append('		.@rate = .@rate * getbattleflag("item_rate_equip") / 100;')

    lines.extend([
        "		if (rand(10000) < .@rate) {",
        "			makeitem .@ids[.@i], 1, .@map$, .@x + rand(-1, 1), .@y + rand(-1, 1);",
        "		}",
        "	}",
        "	end;",
        "}",
    ])

    with open(OUTPUT_NPC_SCRIPT, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")

    print(f"[SUCCESS] Wrote {total_script_drops} unique drops across {len(mob_rows)} mobs to '{OUTPUT_NPC_SCRIPT}'.")


if __name__ == "__main__":
    if not os.path.exists(INPUT_CSV):
        print(f"[ERROR] Could not find '{INPUT_CSV}'.")
        exit(1)

    build_npc_script(parse_csv(INPUT_CSV))
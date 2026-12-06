import csv
import glob
import os
import re
import yaml

try:
    from yaml import CSafeLoader as Loader
except ImportError:
    from yaml import SafeLoader as Loader

OUTPUT_DIR = os.path.dirname(os.path.abspath(__file__))

def clean_script(text):
    if not text:
        return ''
    cleaned = ' '.join(str(text).split())
    if cleaned.lower() in ('nan', 'none', 'null'):
        return ''
    return cleaned

# 1. Collect all monster drops
mob_drops = set()
for path in glob.glob('db/re/mob_db*.yml') + glob.glob('db/import/mob_db*.yml'):
    with open(path, 'r', encoding='utf-8') as f:
        data = yaml.load(f, Loader=Loader) or {}
        for mob in (data.get('Body') or []):
            for d in (mob.get('Drops') or []) + (mob.get('MvpDrops') or []):
                mob_drops.add(d['Item'])

# 2. Collect all standard NPC shop items (by numeric ID)
shop_ids = set()
shop_pattern = re.compile(r'\bshop\b.*?\t([\d:,]+)', re.IGNORECASE)
for root_dir in ['npc/re/merchants', 'npc/merchants']:
    if not os.path.exists(root_dir):
        continue
    for root, _, files in os.walk(root_dir):
        for fn in files:
            if fn.endswith('.txt'):
                with open(os.path.join(root, fn), 'r', encoding='utf-8', errors='ignore') as f:
                    for line in f:
                        if line.strip().startswith('//'):
                            continue
                        m = shop_pattern.search(line)
                        if m:
                            for entry in m.group(1).split(','):
                                item_id = entry.split(':')[0].strip()
                                if item_id.isdigit():
                                    shop_ids.add(int(item_id))

# 3. Scan usable/cash/etc items to map IG_* group constants -> actual Box Items
group_to_boxes = {}  # { 'IG_Kachua_Key': [{'Id': 123, 'AegisName': '...', 'Name': '...'}] }
ig_pattern = re.compile(r'(?:getgroupitem|groupranditem|getrandgroupitem)\s*\(\s*([A-Za-z0-9_]+)', re.IGNORECASE)

usable_globs = [
    'db/re/item_db_usable*.yml',
    'db/re/item_db_etc*.yml',
    'db/import/item_db*.yml'
]
for pattern in usable_globs:
    for path in glob.glob(pattern):
        with open(path, 'r', encoding='utf-8') as f:
            data = yaml.load(f, Loader=Loader) or {}
            for item in (data.get('Body') or []):
                script = item.get('Script') or ''
                matches = ig_pattern.findall(script)
                if matches:
                    box_info = {
                        'Id': item.get('Id'),
                        'AegisName': item.get('AegisName', ''),
                        'Name': item.get('Name', '')
                    }
                    for ig_name in set(matches):
                        group_to_boxes.setdefault(ig_name, []).append(box_info)

# 4. Parse item_group_db to map every reward item -> (IG_Group, SubGroup, Rate, Box Info)
standard_box_groups = {
    'IG_BlueBox', 'IG_VioletBox', 'IG_GiftBox', 'IG_GiftBox_1', 'IG_GiftBox_2',
    'IG_GiftBox_3', 'IG_GiftBox_4', 'IG_OldPurpleBox', 'IG_JewelryBox', 'IG_WrappedMask'
}
standard_box_items = set()
item_group_details = {}  # { aegis_name: [ {Group, SubGroup, Rate, BoxIds, BoxNames}, ... ] }

for path in glob.glob('db/re/item_group_db*.yml') + glob.glob('db/import/item_group_db*.yml'):
    with open(path, 'r', encoding='utf-8') as f:
        data = yaml.load(f, Loader=Loader) or {}
        for grp in (data.get('Body') or []):
            gname = grp.get('Group', '')
            boxes = group_to_boxes.get(gname, [])
            box_ids_str = '/'.join(str(b['Id']) for b in boxes) if boxes else 'Script/NPC_Only'
            box_names_str = '/'.join(f"{b['Name']} ({b['AegisName']})" for b in boxes) if boxes else gname

            for entry in (grp.get('List') or []):
                aegis = entry.get('Item')
                if not aegis:
                    continue
                if gname in standard_box_groups:
                    standard_box_items.add(aegis)

                item_group_details.setdefault(aegis, []).append({
                    'Group': gname,
                    'SubGroup': entry.get('SubGroup', 0),
                    'Rate': entry.get('Rate', 0),
                    'BoxIds': box_ids_str,
                    'BoxNames': box_names_str
                })

# 5. Parse all equipment and build both CSV exports
master_list = []
box_breakdown_list = []
equip_types = {'Weapon', 'Armor', 'ShadowGear'}

for path in glob.glob('db/re/item_db_equip*.yml') + glob.glob('db/import/item_db*.yml'):
    with open(path, 'r', encoding='utf-8') as f:
        data = yaml.load(f, Loader=Loader) or {}
        for item in (data.get('Body') or []):
            iid = item.get('Id')
            aegis = item.get('AegisName')
            itype = item.get('Type', '')
            if not iid or not aegis or itype not in equip_types:
                continue

            # Skip items already obtainable via mobs, NPC shops, or standard boxes
            if aegis in mob_drops or iid in shop_ids or aegis in standard_box_items:
                continue

            if iid < 5100:
                continue

            script_clean = clean_script(item.get('Script'))
            equip_script_clean = clean_script(item.get('EquipScript'))
            unequip_script_clean = clean_script(item.get('UnEquipScript'))

            if not script_clean:
                continue

            locs = list((item.get('Locations') or {}).keys())
            if any(l.startswith('Costume_') for l in locs):
                category = 'Costume'
            elif any(l.startswith('Shadow_') for l in locs):
                category = 'Shadow'
            else:
                category = 'Combat_Gear'

            groups = item_group_details.get(aegis, [])
            unique_groups = sorted(set(g['Group'] for g in groups))
            unique_box_ids = sorted(set(g['BoxIds'] for g in groups))
            unique_box_names = sorted(set(g['BoxNames'] for g in groups))

            master_list.append({
                'Id': iid,
                'AegisName': aegis,
                'Name': item.get('Name', ''),
                'Category': category,
                'Type': itype,
                'Locations': '/'.join(locs),
                'Slots': item.get('Slots', 0),
                'ATK': item.get('Attack', 0),
                'MATK': item.get('MagicAttack', 0),
                'DEF': item.get('Defense', 0),
                'EquipLevelMin': item.get('EquipLevelMin', 0),
                'Refineable': item.get('Refineable', False),
                'SourceBoxIds': '; '.join(unique_box_ids),
                'SourceBoxNames': '; '.join(unique_box_names),
                'ItemGroups': '; '.join(unique_groups),
                'Script': script_clean,
                'EquipScript': equip_script_clean,
                'UnEquipScript': unequip_script_clean
            })

            # Populate the Box-by-Box breakdown table
            if groups:
                for g in groups:
                    box_breakdown_list.append({
                        'BoxIds': g['BoxIds'],
                        'BoxNames': g['BoxNames'],
                        'Group': g['Group'],
                        'SubGroup': g['SubGroup'],
                        'Rate': g['Rate'],
                        'Category': category,
                        'ItemId': iid,
                        'AegisName': aegis,
                        'ItemName': item.get('Name', ''),
                        'Locations': '/'.join(locs),
                        'Slots': item.get('Slots', 0),
                        'Script': script_clean
                    })
            else:
                box_breakdown_list.append({
                    'BoxIds': 'None',
                    'BoxNames': 'Not_In_Any_Box (Quest/Event/Direct_Cash)',
                    'Group': 'None',
                    'SubGroup': 0,
                    'Rate': 0,
                    'Category': category,
                    'ItemId': iid,
                    'AegisName': aegis,
                    'ItemName': item.get('Name', ''),
                    'Locations': '/'.join(locs),
                    'Slots': item.get('Slots', 0),
                    'Script': script_clean
                })

master_list.sort(key=lambda x: (x['Category'], x['Id']))
box_breakdown_list.sort(key=lambda x: (x['BoxNames'], x['Group'], x['SubGroup'], -x['Rate'], x['ItemId']))

master_csv = os.path.join(OUTPUT_DIR, 'master_locked_gear.csv')
with open(master_csv, 'w', newline='', encoding='utf-8') as f:
    writer = csv.DictWriter(f, fieldnames=[
        'Id', 'AegisName', 'Name', 'Category', 'Type', 'Locations',
        'Slots', 'ATK', 'MATK', 'DEF', 'EquipLevelMin', 'Refineable',
        'SourceBoxIds', 'SourceBoxNames', 'ItemGroups',
        'Script', 'EquipScript', 'UnEquipScript'
    ])
    writer.writeheader()
    writer.writerows(master_list)

box_csv = os.path.join(OUTPUT_DIR, 'box_to_gear_mapping.csv')
with open(box_csv, 'w', newline='', encoding='utf-8') as f:
    writer = csv.DictWriter(f, fieldnames=[
        'BoxIds', 'BoxNames', 'Group', 'SubGroup', 'Rate',
        'Category', 'ItemId', 'AegisName', 'ItemName', 'Locations', 'Slots', 'Script'
    ])
    writer.writeheader()
    writer.writerows(box_breakdown_list)

print(f"Exported {len(master_list)} items to {master_csv}")
print(f"Exported {len(box_breakdown_list)} box-to-item mappings to {box_csv}")
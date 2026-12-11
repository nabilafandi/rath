import csv
import pymysql

# --- CONFIGURATION ---
CSV_FILE = "pyscripts/mobdropspread/mob_spread_result.csv"  # Update path if needed
DB_CONFIG = {
    "host": "127.0.0.1",
    "port": 3307,
    "user": "rathena",
    "password": "root",
    "database": "rathena",
    "charset": "utf8mb4",
    "autocommit": False,
}

CREATE_TABLE_SQL = """
CREATE TABLE IF NOT EXISTS `custom_mob_drops` (
    `id` INT UNSIGNED NOT NULL AUTO_INCREMENT,
    `item_id` INT UNSIGNED NOT NULL,
    `aegis_name` VARCHAR(64) NOT NULL,
    `item_name` VARCHAR(100) NOT NULL,
    `category` VARCHAR(50) NOT NULL,
    `tier` VARCHAR(8) NOT NULL,
    `item_level` INT NOT NULL DEFAULT 0,
    `mob_id` INT UNSIGNED NOT NULL,
    `mob_aegis` VARCHAR(64) NOT NULL,
    `mob_name` VARCHAR(100) NOT NULL,
    `mob_type` VARCHAR(20) NOT NULL,
    `maps` VARCHAR(255) NOT NULL,
    `rate` INT UNSIGNED NOT NULL,
    `rate_pct` VARCHAR(16) NOT NULL,
    PRIMARY KEY (`id`),
    KEY `idx_mob_id` (`mob_id`),
    KEY `idx_item_id` (`item_id`),
    KEY `idx_tier` (`tier`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
"""

def import_drops():
    conn = pymysql.connect(**DB_CONFIG)
    try:
        with conn.cursor() as cursor:
            cursor.execute(CREATE_TABLE_SQL)
            cursor.execute("TRUNCATE TABLE `custom_mob_drops`;")

            with open(CSV_FILE, mode="r", encoding="utf-8-sig") as f:
                sample = f.read(2048)
                f.seek(0)
                dialect = csv.Sniffer().sniff(sample, delimiters="\t,")
                reader = csv.reader(f, dialect)

                rows = []
                for row in reader:
                    if not row or not row[0].strip().isdigit():
                        continue  # Skip header or blank lines

                    rows.append((
                        int(row[0].strip()),
                        row[1].strip(),
                        row[2].strip(),
                        row[3].strip(),
                        row[4].strip(),
                        int(row[5].strip()),
                        int(row[8].strip()),
                        row[9].strip(),
                        row[10].strip(),
                        row[12].strip(),
                        row[14].strip(),
                        int(row[15].strip()),
                        row[16].strip(),
                    ))

            insert_sql = """
                INSERT INTO `custom_mob_drops`
                (`item_id`, `aegis_name`, `item_name`, `category`, `tier`, `item_level`,
                 `mob_id`, `mob_aegis`, `mob_name`, `mob_type`, `maps`, `rate`, `rate_pct`)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            """
            cursor.executemany(insert_sql, rows)
        conn.commit()
        print(f"Imported {len(rows)} custom drop entries into MariaDB (`custom_mob_drops`).")
    finally:
        conn.close()

if __name__ == "__main__":
    import_drops()
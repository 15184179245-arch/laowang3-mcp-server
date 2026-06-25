"""Migrate golden assets from old/receptionist/ TS files into wujin.db.
Creates tables and loads data for: synonyms, knowledge, corrections, rules, scenarios, entities.
"""
import sqlite3, json, re, os, sys

DB = os.environ.get("DB_PATH", "/root/.openclaw/workspace/laowang3/data/wujin.db")
TS_DIR = "/root/老王3.0/old/receptionist"

def db():
    conn = sqlite3.connect(DB)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    return conn

# ── Table creation ──────────────────────────────────────────────

SCHEMA_SQL = """
-- 1. Synonyms
CREATE TABLE IF NOT EXISTS synonym_groups (
    canonical TEXT PRIMARY KEY,
    synonyms_json TEXT NOT NULL,
    category TEXT DEFAULT ''
);

-- 2. Knowledge base
CREATE TABLE IF NOT EXISTS knowledge_base (
    id TEXT PRIMARY KEY,
    category TEXT DEFAULT '',
    keyword TEXT DEFAULT '',
    question TEXT NOT NULL,
    answer TEXT NOT NULL,
    related_products_json TEXT DEFAULT '[]'
);
CREATE VIRTUAL TABLE IF NOT EXISTS knowledge_base_fts USING fts5(
    question, answer, keyword, category,
    content='knowledge_base', content_rowid='rowid'
);

-- 3. Search corrections (3 tables)
CREATE TABLE IF NOT EXISTS typo_mappings (
    wrong TEXT PRIMARY KEY,
    correct TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS homophone_mappings (
    char TEXT NOT NULL,
    replacement TEXT NOT NULL,
    context TEXT DEFAULT '',
    PRIMARY KEY (char, context)
);
CREATE TABLE IF NOT EXISTS pinyin_mappings (
    pinyin TEXT PRIMARY KEY,
    chinese TEXT NOT NULL
);

-- 4. Recommendation rules
CREATE TABLE IF NOT EXISTS recommendation_rules (
    id TEXT PRIMARY KEY,
    type TEXT NOT NULL CHECK(type IN ('cross_sell','alternative','scenario')),
    trigger_product TEXT NOT NULL,
    recommended_products_json TEXT NOT NULL,
    priority INTEGER DEFAULT 5,
    keywords_json TEXT DEFAULT '[]',
    reason TEXT DEFAULT '',
    alternative_type TEXT,
    trigger_brand TEXT,
    scenario_category TEXT
);

-- 5. Scenarios
CREATE TABLE IF NOT EXISTS intent_scenarios (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    keywords_json TEXT NOT NULL,
    products_json TEXT NOT NULL,
    category TEXT DEFAULT '',
    priority INTEGER DEFAULT 5,
    hint TEXT DEFAULT ''
);

-- 6. Entities (product names + brands)
CREATE TABLE IF NOT EXISTS product_names (
    name TEXT PRIMARY KEY,
    category TEXT DEFAULT ''
);
CREATE TABLE IF NOT EXISTS brands (
    name TEXT PRIMARY KEY
);
"""

def create_tables():
    conn = db()
    conn.executescript(SCHEMA_SQL)
    conn.commit()
    conn.close()
    print("✅ Tables created/verified")

# ── TS file parsing ─────────────────────────────────────────────

def read_ts(path):
    with open(path, "r", encoding="utf-8") as f:
        return f.read()

def extract_ts_array(text: str, var_name: str):
    """Extract a TypeScript array literal (export const X = [...] or [...]) as raw text.
    Handles formats like:
      export const X: Type[] = [...]
      export const X = [...] as const
      const X = [...]
    """
    # Build pattern: match the variable assignment, then find matching brackets
    patterns = [
        # export const VAR: Type = [ ... ] or export const VAR = [ ... ] as const
        re.compile(
            r'export\s+(?:const|let|var)\s+' + re.escape(var_name) +
            r'(?:\s*:\s*[^=]+?)?\s*=\s*',
            re.DOTALL
        ),
        # const VAR: Type = [ ... ]
        re.compile(
            r'(?:const|let|var)\s+' + re.escape(var_name) +
            r'(?:\s*:\s*[^=]+?)?\s*=\s*',
            re.DOTALL
        ),
    ]
    for pat in patterns:
        m = pat.search(text)
        if m:
            start = m.end()
            # find matching bracket
            if start < len(text) and text[start] == '[':
                depth = 0
                i = start
                in_str = False
                str_char = None
                while i < len(text):
                    c = text[i]
                    if in_str:
                        if c == '\\':
                            i += 2
                            continue
                        if c == str_char:
                            in_str = False
                        i += 1
                        continue
                    if c in '"\'':
                        in_str = True
                        str_char = c
                        i += 1
                        continue
                    if c == '[':
                        depth += 1
                    elif c == ']':
                        depth -= 1
                        if depth == 0:
                            return text[start:i+1]
                    i += 1
    return ""

def ts_value_to_py(ts_val: str):
    """Convert a TypeScript literal value to Python."""
    v = ts_val.strip()
    if v.startswith('"') or v.startswith("'"):
        return v[1:-1].replace('\\"', '"').replace("\\'", "'")
    if v.startswith('/') and '/' in v[1:]:
        # regex literal, return as string pattern
        parts = v.split('/')
        return parts[1]  # just the pattern part
    if v == 'true': return True
    if v == 'false': return False
    if v == 'null' or v == 'undefined': return None
    try: return int(v)
    except: pass
    try: return float(v)
    except: pass
    return v

def parse_ts_object(text: str):
    """Parse a TS object literal { key: value, ... } into a Python dict.
    Handles: strings, numbers, booleans, arrays, nested objects.
    """
    text = text.strip()
    if not text.startswith('{') or not text.endswith('}'):
        return text
    inner = text[1:-1].strip()
    result = {}
    depth = 0
    in_str = False
    str_char = None
    key_start = None
    i = 0
    while i < len(inner):
        c = inner[i]
        if in_str:
            if c == '\\':
                i += 2
                continue
            if c == str_char:
                in_str = False
            i += 1
            continue
        if c in '"\'':
            in_str = True
            str_char = c
            if key_start is None:
                key_start = i
            i += 1
            continue
        if c in '{[':
            depth += 1
            i += 1
            continue
        if c in '}]':
            depth -= 1
            i += 1
            continue
        if c == ':' and depth == 0 and key_start is not None:
            key = inner[key_start:i].strip()
            key = ts_value_to_py(key)
            # find value (start after :)
            val_start = i + 1
            # find end of value (next comma at depth 0 or end)
            j = val_start
            vdepth = 0
            while j < len(inner):
                vc = inner[j]
                if vc in '"\'':
                    vc_end = inner.index(vc, j+1) if vc in inner[j+1:] else j
                    j = vc_end + 1
                    continue
                if vc in '{[': vdepth += 1
                if vc in '}]': vdepth -= 1
                if vc == ',' and vdepth == 0:
                    break
                j += 1
            raw_val = inner[val_start:j].strip()
            if raw_val.startswith('{'):
                result[key] = parse_ts_object(raw_val)
            elif raw_val.startswith('['):
                result[key] = parse_ts_array(raw_val)
            else:
                result[key] = ts_value_to_py(raw_val)
            key_start = None
            i = j + 1
            continue
        if c == ',' and depth == 0:
            key_start = None
        if key_start is None and c not in ' ,\n\r\t':
            key_start = i
        i += 1
    return result

def _skip_comment(text, i):
    """Skip // and /* */ comments, return new index."""
    if i >= len(text):
        return i
    if text[i:i+2] == '//':
        end = text.find('\n', i)
        return end if end >= 0 else len(text)
    if text[i:i+2] == '/*':
        end = text.find('*/', i+2)
        return end + 2 if end >= 0 else len(text)
    return i

def parse_ts_array(text: str):
    """Parse a TS array literal [ ... ] into a Python list."""
    text = text.strip()
    if not text.startswith('[') or not text.endswith(']'):
        return []
    inner = text[1:-1].strip()
    if not inner:
        return []
    result = []
    i = 0
    depth = 0
    in_str = False
    str_char = None
    item_start = 0
    while i < len(inner):
        # Skip comments
        ni = _skip_comment(inner, i)
        if ni != i:
            i = ni
            continue
        c = inner[i]
        if in_str:
            if c == '\\':
                i += 2
                continue
            if c == str_char:
                in_str = False
            i += 1
            continue
        if c in '"\'':
            in_str = True
            str_char = c
            i += 1
            continue
        if c in '{[':
            depth += 1
            i += 1
            continue
        if c in '}]':
            depth -= 1
            i += 1
            continue
        if c == ',' and depth == 0:
            raw = inner[item_start:i].strip()
            if raw:
                if raw.startswith('{'):
                    result.append(parse_ts_object(raw))
                elif raw.startswith('['):
                    result.append(parse_ts_array(raw))
                else:
                    result.append(ts_value_to_py(raw))
            item_start = i + 1
        i += 1
    # last item
    raw = inner[item_start:].strip()
    if raw:
        if raw.startswith('{'):
            result.append(parse_ts_object(raw))
        elif raw.startswith('['):
            result.append(parse_ts_array(raw))
        else:
            result.append(ts_value_to_py(raw))
    return result

# ── Data migration functions ─────────────────────────────────────

def migrate_synonyms():
    text = read_ts(os.path.join(TS_DIR, "synonyms.ts"))
    raw = extract_ts_array(text, "SYNONYM_GROUPS")
    if not raw:
        print("⚠️  synonyms.ts: SYNONYM_GROUPS not found")
        return 0
    groups = parse_ts_array(raw)
    conn = db()
    count = 0
    for g in groups:
        if not isinstance(g, dict):
            continue
        canonical = g.get("canonical", "")
        syns = g.get("synonyms", [])
        category = g.get("category", "")
        if not canonical or not syns:
            continue
        conn.execute(
            "INSERT OR REPLACE INTO synonym_groups VALUES (?, ?, ?)",
            (canonical, json.dumps(syns, ensure_ascii=False), category)
        )
        count += 1
    conn.commit()
    conn.close()
    print(f"✅ Migrated {count} synonym groups")
    return count

def migrate_knowledge():
    text = read_ts(os.path.join(TS_DIR, "knowledge-data.ts"))
    raw = extract_ts_array(text, "KNOWLEDGE_BASE")
    if not raw:
        print("⚠️  knowledge-data.ts: KNOWLEDGE_BASE not found")
        return 0
    entries = parse_ts_array(raw)
    conn = db()
    count = 0
    for e in entries:
        if not isinstance(e, dict):
            continue
        eid = e.get("id", "")
        if not eid:
            continue
        related = e.get("relatedProducts", [])
        conn.execute(
            "INSERT OR REPLACE INTO knowledge_base (id, category, keyword, question, answer, related_products_json) VALUES (?, ?, ?, ?, ?, ?)",
            (eid, e.get("category", ""), e.get("keyword", ""), e.get("question", ""), e.get("answer", ""), json.dumps(related, ensure_ascii=False))
        )
        count += 1
    conn.commit()
    # Rebuild FTS
    try:
        conn.execute("INSERT INTO knowledge_base_fts(knowledge_base) VALUES('rebuild')")
    except Exception as ex:
        print(f"⚠️  FTS rebuild: {ex}")
    conn.commit()
    conn.close()
    print(f"✅ Migrated {count} knowledge entries")
    return count

def migrate_corrections():
    text = read_ts(os.path.join(TS_DIR, "search-correction.ts"))
    conn = db()
    counts = {"typo": 0, "homophone": 0, "pinyin": 0}

    # TYPO_MAPPINGS
    raw = extract_ts_array(text, "TYPO_MAPPINGS")
    if raw:
        items = parse_ts_array(raw)
        for item in items:
            if not isinstance(item, dict):
                continue
            wrong = item.get("wrong", "")
            correct = item.get("correct", "")
            if wrong and correct:
                conn.execute("INSERT OR REPLACE INTO typo_mappings VALUES (?, ?)", (wrong, correct))
                counts["typo"] += 1

    # HOMOPHONE_MAPPINGS
    raw = extract_ts_array(text, "HOMOPHONE_MAPPINGS")
    if raw:
        items = parse_ts_array(raw)
        for item in items:
            if not isinstance(item, dict):
                continue
            ch = item.get("char", "")
            repl = item.get("replacement", "")
            ctx = item.get("context", "")
            if ch and repl:
                conn.execute("INSERT OR REPLACE INTO homophone_mappings VALUES (?, ?, ?)", (ch, repl, ctx))
                counts["homophone"] += 1

    # PINYIN_MAPPINGS
    raw = extract_ts_array(text, "PINYIN_MAPPINGS")
    if raw:
        items = parse_ts_array(raw)
        for item in items:
            if not isinstance(item, dict):
                continue
            py = item.get("pinyin", "")
            ch = item.get("chinese", "")
            if py and ch:
                conn.execute("INSERT OR REPLACE INTO pinyin_mappings VALUES (?, ?)", (py, ch))
                counts["pinyin"] += 1

    conn.commit()
    conn.close()
    print(f"✅ Migrated corrections: {counts['typo']} typo, {counts['homophone']} homophone, {counts['pinyin']} pinyin")
    return counts

def migrate_rules():
    text = read_ts(os.path.join(TS_DIR, "rules-data.ts"))
    conn = db()
    count = 0
    for var_name in ["CROSS_SELL_RULES", "ALTERNATIVE_RULES", "SCENARIO_RULES"]:
        raw = extract_ts_array(text, var_name)
        if not raw:
            continue
        items = parse_ts_array(raw)
        for item in items:
            if not isinstance(item, dict):
                continue
            rid = item.get("id", "")
            if not rid:
                continue
            rtype = item.get("type", "").replace('"', '')
            conn.execute("""
                INSERT OR REPLACE INTO recommendation_rules
                (id, type, trigger_product, recommended_products_json, priority, keywords_json, reason, alternative_type, trigger_brand, scenario_category)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                rid,
                rtype,
                item.get("triggerProduct", ""),
                json.dumps(item.get("recommendedProducts", []), ensure_ascii=False),
                item.get("priority", 5),
                json.dumps(item.get("keywords", []), ensure_ascii=False),
                item.get("reason", ""),
                item.get("alternativeType", ""),
                item.get("triggerBrand", ""),
                item.get("scenarioCategory", "")
            ))
            count += 1
    conn.commit()
    conn.close()
    print(f"✅ Migrated {count} recommendation rules")
    return count

def migrate_scenarios():
    text = read_ts(os.path.join(TS_DIR, "scenario-data.ts"))
    raw = extract_ts_array(text, "INTENT_SCENARIOS")
    if not raw:
        print("⚠️  scenario-data.ts: INTENT_SCENARIOS not found")
        return 0
    items = parse_ts_array(raw)
    conn = db()
    count = 0
    for item in items:
        if not isinstance(item, dict):
            continue
        sid = item.get("id", "")
        if not sid:
            continue
        conn.execute("""
            INSERT OR REPLACE INTO intent_scenarios
            (id, name, keywords_json, products_json, category, priority, hint)
            VALUES (?, ?, ?, ?, ?, ?, ?)
        """, (
            sid,
            item.get("name", ""),
            json.dumps(item.get("keywords", []), ensure_ascii=False),
            json.dumps(item.get("products", []), ensure_ascii=False),
            item.get("category", ""),
            item.get("priority", 5),
            item.get("hint", "")
        ))
        count += 1
    conn.commit()
    conn.close()
    print(f"✅ Migrated {count} intent scenarios")
    return count

def migrate_entities():
    text = read_ts(os.path.join(TS_DIR, "entities.ts"))
    conn = db()

    # Product names
    raw = extract_ts_array(text, "HARDWARE_PRODUCT_NAMES")
    names = parse_ts_array(raw) if raw else []
    pcount = 0
    for name in names:
        if isinstance(name, str) and name.strip() and len(name) > 1:
            conn.execute("INSERT OR IGNORE INTO product_names (name, category) VALUES (?, '')", (name.strip(),))
            pcount += 1

    # Brands
    raw = extract_ts_array(text, "HARDWARE_BRANDS")
    brands = parse_ts_array(raw) if raw else []
    bcount = 0
    for b in brands:
        if isinstance(b, str) and b.strip():
            conn.execute("INSERT OR IGNORE INTO brands (name) VALUES (?)", (b.strip(),))
            bcount += 1

    conn.commit()
    conn.close()
    print(f"✅ Migrated {pcount} product names, {bcount} brands")
    return pcount, bcount

# ── DB cleanup ───────────────────────────────────────────────────

def cleanup_database():
    conn = db()
    # Drop backup tables
    backup_tables = [t for t in [
        r[0] for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name LIKE 'products_backup%'"
        ).fetchall()
    ]]
    for t in backup_tables:
        conn.execute(f"DROP TABLE IF EXISTS [{t}]")
        print(f"  🗑️  Dropped {t}")
    
    # Fix ridiculous prices
    fixed = conn.execute(
        "UPDATE products SET sell_price = 0 WHERE sell_price > 1000000"
    ).rowcount
    if fixed:
        print(f"  💰 Fixed {fixed} price anomalies (>1M)")
    
    conn.commit()
    conn.close()
    # VACUUM needs to be outside transaction
    conn2 = sqlite3.connect(DB)
    conn2.execute("VACUUM")
    conn2.close()
    print(f"✅ Database cleaned: {len(backup_tables)} backup tables dropped, {fixed} prices fixed")

# ── Main ─────────────────────────────────────────────────────────

def main():
    print("=" * 50)
    print("  老王3.0 黄金资产迁移")
    print("=" * 50)
    print(f"  DB: {DB}")
    print(f"  TS: {TS_DIR}")
    print()
    
    create_tables()
    print()
    
    s = migrate_synonyms()
    print()
    k = migrate_knowledge()
    print()
    c = migrate_corrections()
    print()
    r = migrate_rules()
    print()
    sc = migrate_scenarios()
    print()
    e = migrate_entities()
    print()
    cleanup_database()
    print()
    
    print("=" * 50)
    print(f"  迁移完成!")
    print(f"  同义词: {s}")
    print(f"  知识库: {k}")
    print(f"  纠错: {c}")
    print(f"  推荐规则: {r}")
    print(f"  场景: {sc}")
    print(f"  实体: {e}")
    print("=" * 50)

if __name__ == "__main__":
    main()

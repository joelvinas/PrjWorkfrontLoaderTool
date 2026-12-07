"""Every module imports only the standard library or this project's own modules, and the DDL in server.py equals sql/DatabaseSchemaLibrary.sql."""
import ast
import glob
import os
import sqlite3
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
import testkit as t

import server

files = sorted(glob.glob(os.path.join(t.ROOT, "src", "*.py")) + glob.glob(os.path.join(t.ROOT, "sql", "*.py")) + glob.glob(os.path.join(t.ROOT, "test", "**", "*.py"), recursive=True))
local = {os.path.basename(f)[:-3] for f in files}
for path in files:
    with open(path, encoding="utf-8") as f:
        tree = ast.parse(f.read())
    used = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            used.update(a.name.split(".")[0] for a in node.names)
        elif isinstance(node, ast.ImportFrom) and node.level == 0:
            used.add(node.module.split(".")[0])
    allowed = set(sys.stdlib_module_names) | local
    if path.endswith("_ui_test.py"):
        allowed.add("playwright")
    bad = sorted(used - allowed)
    t.check("standard library only: %s" % os.path.relpath(path, t.ROOT), not bad, bad)

src = sorted(glob.glob(os.path.join(t.ROOT, "src", "*.py")))
for path in src:
    text = open(path, encoding="utf-8").read()
    t.check("no random or model call in %s" % os.path.basename(path), "import random" not in text and "from random" not in text and "import locale" not in text)

with open(os.path.join(t.ROOT, "sql", "DatabaseSchemaLibrary.sql"), encoding="utf-8") as f:
    t.check("the DDL in server.py equals sql/DatabaseSchemaLibrary.sql", f.read() == server.DDL)

with tempfile.TemporaryDirectory(prefix="mig_") as folder:
    sys.path.insert(0, os.path.join(t.ROOT, "sql"))
    import apply_migrations
    path = os.path.join(folder, "m.db")
    server.create_db(path)
    with open(os.path.join(folder, "migration_001_test_column.sql"), "w", encoding="utf-8") as f:
        f.write("ALTER TABLE app_meta ADD COLUMN extra TEXT;\n")
    first = apply_migrations.apply(path, folder)
    second = apply_migrations.apply(path, folder)
    t.check("a migration applies once and is repeatable", len(first) == 1 and second == [], (first, second))
    t.check("the shipped migrations apply cleanly to a new database", apply_migrations.apply(path) == [])
    conn = sqlite3.connect(path)
    t.check("a new database has no staging table", not conn.execute("SELECT 1 FROM sqlite_master WHERE name LIKE '%staging%'").fetchone())
    conn.close()

with open(os.path.join(t.ROOT, ".gitignore"), encoding="utf-8") as f:
    ignored = f.read().split()
for item in ("config.json", "db/", "data_input/", "manifest/", "exports/", "/tmp/", "out/", "*.db"):
    t.check(".gitignore covers %s" % item, item in ignored)
t.finish()

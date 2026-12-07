#!/usr/bin/env python3
"""Bring an existing loader database up to date by running every sql/migration_NNN_*.sql in number order. Standard library only.

    python sql/apply_migrations.py path/to/loader.db

Every migration is additive and may be run more than once: a table, index or column that already exists is skipped. Nothing is ever dropped or renamed and no data is
changed. Back up the file first if it matters to you. (The first release has no migrations yet: a new database is created from the DDL in src/server.py.)"""
import glob
import os
import re
import sqlite3
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
NAME_RE = re.compile(r"migration_(\d{3})_[a-z0-9_]+\.sql$")


def statements(text):
    out, buf = [], ""
    for line in text.splitlines(keepends=True):
        buf += line
        if sqlite3.complete_statement(buf):
            out.append(buf.strip())
            buf = ""
    return out


def migrations(folder=HERE):
    return sorted(p for p in glob.glob(os.path.join(folder, "migration_*.sql")) if NAME_RE.search(os.path.basename(p)))


def apply(path, folder=HERE):
    """Returns the list of 'file: statement summary' lines that changed something."""
    done = []
    conn = sqlite3.connect(path)
    try:
        for name in migrations(folder):
            with open(name, encoding="utf-8") as f:
                for sql in statements(f.read()):
                    try:
                        conn.execute(sql)
                        done.append("%s: %s" % (os.path.basename(name), " ".join(sql.split())[:70]))
                    except sqlite3.OperationalError as e:
                        if "already exists" not in str(e) and "duplicate column name" not in str(e):
                            raise
        conn.commit()
    finally:
        conn.close()
    return done


def main():
    if len(sys.argv) != 2 or not os.path.isfile(sys.argv[1]):
        sys.exit(__doc__)
    done = apply(sys.argv[1])
    print("\n".join(done) if done else "Already up to date.")


if __name__ == "__main__":
    main()

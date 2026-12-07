"""Nightly consistent copy of the database, run as `python -m app.backup <db> <backup dir>` before the house backup.

The house backup copies these files, never the live database.
"""

import sqlite3
import sys
from contextlib import closing
from datetime import date
from pathlib import Path

KEEP = 14


def backup(db_path: Path, backup_dir: Path, today: date) -> Path:
    backup_dir.mkdir(parents=True, exist_ok=True)
    target = backup_dir / f"chores-{today.isoformat()}.db"
    target.unlink(missing_ok=True)  # VACUUM INTO refuses to overwrite, and a re-run the same day should succeed
    with closing(sqlite3.connect(db_path)) as conn:
        conn.execute("VACUUM INTO ?", (str(target),))
    for old in sorted(backup_dir.glob("chores-*.db"))[:-KEEP]:
        old.unlink()
    return target


if __name__ == "__main__":
    backup(Path(sys.argv[1]), Path(sys.argv[2]), date.today())

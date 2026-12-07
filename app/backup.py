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
    partial = target.with_suffix(".partial")
    partial.unlink(missing_ok=True)  # VACUUM INTO refuses to overwrite; left over only by a failed run
    # Read-only, so a wrong path fails instead of creating an empty database that rotation would keep
    with closing(sqlite3.connect(f"{db_path.resolve().as_uri()}?mode=ro", uri=True)) as conn:
        conn.execute("VACUUM INTO ?", (str(partial),))
    partial.replace(target)
    for old in sorted(backup_dir.glob("chores-*.db"))[:-KEEP]:
        old.unlink()
    return target


if __name__ == "__main__":
    backup(Path(sys.argv[1]), Path(sys.argv[2]), date.today())

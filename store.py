"""Persistent hearts.

Hearts live in one SQLite database, not next to the photos, so they work on
read-only drives and never clutter folders. Each heart remembers the file's
path plus a content fingerprint, so renaming or moving a file keeps its heart.
"""

import hashlib
import os
import sqlite3
import time
from pathlib import Path

DATA_DIR = Path(
    os.environ.get("HEARTVIEW_DATA")
    or Path(os.environ.get("XDG_DATA_HOME", "~/.local/share")).expanduser() / "heartview"
)
CHUNK = 64 * 1024


def fingerprint(path):
    """Cheap content identity: size plus the first and last 64 KB."""
    size = os.path.getsize(path)
    digest = hashlib.sha1(str(size).encode())
    with open(path, "rb") as f:
        digest.update(f.read(CHUNK))
        if size > CHUNK:
            f.seek(max(CHUNK, size - CHUNK))
            digest.update(f.read(CHUNK))
    return digest.hexdigest()


class HeartStore:
    def __init__(self, db_path=None):
        db_path = Path(db_path or DATA_DIR / "hearts.db")
        db_path.parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(db_path, timeout=10)
        with self.db:
            self.db.execute(
                "CREATE TABLE IF NOT EXISTS hearts ("
                "path BLOB PRIMARY KEY, size INTEGER, fingerprint TEXT, added REAL)"
            )
            self.db.execute("CREATE INDEX IF NOT EXISTS by_size ON hearts(size)")

    # Paths are stored as bytes so oddly encoded filenames can't break anything.

    def hearted_among(self, paths):
        """Return the subset of paths that are hearted, relinking moved files."""
        found = set()
        for path in paths:
            try:
                size = os.path.getsize(path)
                row = self.db.execute(
                    "SELECT size FROM hearts WHERE path=?", (os.fsencode(path),)
                ).fetchone()
                if row:
                    found.add(path)
                    if row[0] != size:  # edited in place
                        self.set(path, True)
                elif self._relink(path, size):
                    found.add(path)
            except OSError:
                continue
        return found

    def _relink(self, path, size):
        rows = self.db.execute(
            "SELECT path, fingerprint, added FROM hearts WHERE size=?", (size,)
        ).fetchall()
        missing = [r for r in rows if not os.path.exists(r[0])]
        if not missing:
            return False
        mine = fingerprint(path)
        for old, theirs, added in missing:
            if theirs != mine:
                continue
            with self.db:
                self.db.execute(
                    "INSERT OR REPLACE INTO hearts VALUES (?,?,?,?)",
                    (os.fsencode(path), size, mine, added),
                )
                # If the old folder is gone the drive may just be unplugged,
                # so keep that record for when it comes back.
                if os.path.isdir(os.path.dirname(old)):
                    self.db.execute("DELETE FROM hearts WHERE path=?", (old,))
            return True
        return False

    def set(self, path, hearted):
        key = os.fsencode(path)
        with self.db:
            if hearted:
                self.db.execute(
                    "INSERT OR REPLACE INTO hearts VALUES (?,?,?,?)",
                    (key, os.path.getsize(path), fingerprint(path), time.time()),
                )
                return
            row = self.db.execute(
                "SELECT fingerprint FROM hearts WHERE path=?", (key,)
            ).fetchone()
            self.db.execute("DELETE FROM hearts WHERE path=?", (key,))
            if row:  # drop stale records that would otherwise relink the heart
                for (other,) in self.db.execute(
                    "SELECT path FROM hearts WHERE fingerprint=?", row
                ).fetchall():
                    if not os.path.exists(other):
                        self.db.execute("DELETE FROM hearts WHERE path=?", (other,))

    def forget(self, path):
        with self.db:
            self.db.execute("DELETE FROM hearts WHERE path=?", (os.fsencode(path),))

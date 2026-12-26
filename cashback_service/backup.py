"""Create or restore a SQLite-consistent snapshot to a NEW private path only."""

import argparse
import os
import sqlite3
from contextlib import closing
from pathlib import Path


def copy_new(source: Path, destination: Path):
    source, destination = source.resolve(), destination.resolve()
    if not source.is_file() or source == destination:
        raise ValueError("A readable, distinct source database is required")
    # Exclusive creation prevents overwriting an existing live DB or backup.
    fd = os.open(destination, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    os.close(fd)
    try:
        with (
            closing(sqlite3.connect(source.as_uri() + "?mode=ro", uri=True)) as origin,
            closing(sqlite3.connect(destination)) as dest,
        ):
            origin.backup(dest)
            if (
                dest.execute("PRAGMA integrity_check").fetchone()[0] != "ok"
                or dest.execute("PRAGMA foreign_key_check").fetchone()
            ):
                raise ValueError("Copied database failed integrity checks")
    except BaseException:
        destination.unlink(missing_ok=True)
        raise


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("source", type=Path)
    cli.add_argument("new_destination", type=Path)
    args = cli.parse_args()
    copy_new(args.source, args.new_destination)

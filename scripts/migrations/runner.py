"""Versioned MongoDB database migration framework for Combined WS."""

from __future__ import annotations

import argparse
import hashlib
import importlib
import inspect
import os
import pkgutil
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from types import ModuleType
from typing import Protocol

from pymongo import ASCENDING, MongoClient
from pymongo.database import Database

# MongoDB rejects the original 0002 partial-index predicate. Recognize only the
# specific original and corrected revisions so existing migration records remain valid.
_COMPATIBLE_CHECKSUMS = {("0002", "b6bf0e889256b152", "7a6a857bf966c415")}


class MigrationModule(Protocol):
    VERSION: str
    NAME: str

    def upgrade(self, db: Database) -> None: ...


@dataclass(frozen=True)
class LoadedMigration:
    version: str
    name: str
    checksum: str
    module: MigrationModule


def _compute_checksum(module: ModuleType) -> str:
    source = inspect.getsource(module)
    return hashlib.sha256(source.encode("utf-8")).hexdigest()[:16]


def discover_migrations(package_name: str = "versions") -> list[LoadedMigration]:
    """Discover ordered migration modules from scripts/migrations/versions."""
    versions_dir = Path(__file__).resolve().parent / package_name
    loaded: list[LoadedMigration] = []
    for mod_info in sorted(pkgutil.iter_modules([str(versions_dir)]), key=lambda m: m.name):
        if mod_info.name.startswith("_"):
            continue
        mod = importlib.import_module(f"versions.{mod_info.name}")
        version = getattr(mod, "VERSION", None)
        name = getattr(mod, "NAME", mod_info.name)
        if not version or not hasattr(mod, "upgrade"):
            raise ValueError(f"Invalid migration module {mod_info.name}: missing VERSION or upgrade()")
        loaded.append(
            LoadedMigration(
                version=str(version),
                name=str(name),
                checksum=_compute_checksum(mod),
                module=mod,
            )
        )
    return sorted(loaded, key=lambda m: m.version)


class MongoMigrationRunner:
    """Applies and verifies idempotent versioned MongoDB migrations."""

    COLLECTION_NAME = "schema_migrations"

    def __init__(self, db: Database) -> None:
        self._db = db

    def ensure_tracking_index(self) -> None:
        self._db[self.COLLECTION_NAME].create_index(
            [("version", ASCENDING)],
            unique=True,
            name="uniq_schema_migrations_version",
        )

    def applied_records(self) -> dict[str, dict]:
        rows = self._db[self.COLLECTION_NAME].find({}, {"_id": 0})
        return {row["version"]: row for row in rows}

    def verify_integrity(self, migrations: list[LoadedMigration]) -> list[str]:
        applied = self.applied_records()
        mismatches: list[str] = []
        for mig in migrations:
            if mig.version not in applied:
                continue
            recorded = applied[mig.version].get("checksum")
            compatible = (mig.version, mig.checksum, recorded) in _COMPATIBLE_CHECKSUMS
            if recorded != mig.checksum and not compatible:
                mismatches.append(f"Checksum mismatch for applied migration {mig.version} ({mig.name})")
        return mismatches

    def apply_pending(self, migrations: list[LoadedMigration] | None = None) -> list[str]:
        self.ensure_tracking_index()
        items = migrations if migrations is not None else discover_migrations()
        mismatches = self.verify_integrity(items)
        if mismatches:
            raise RuntimeError("; ".join(mismatches))

        applied = self.applied_records()
        newly_applied: list[str] = []
        for mig in items:
            if mig.version in applied:
                continue
            mig.module.upgrade(self._db)
            self._db[self.COLLECTION_NAME].insert_one(
                {
                    "version": mig.version,
                    "name": mig.name,
                    "checksum": mig.checksum,
                    "applied_at": datetime.now(UTC),
                }
            )
            newly_applied.append(mig.version)
        return newly_applied

    def status(self, migrations: list[LoadedMigration] | None = None) -> list[dict[str, str]]:
        items = migrations if migrations is not None else discover_migrations()
        applied = self.applied_records()
        rows: list[dict[str, str]] = []
        for mig in items:
            state = "applied" if mig.version in applied else "pending"
            rows.append({"version": mig.version, "name": mig.name, "status": state})
        return rows


def main() -> None:
    parser = argparse.ArgumentParser(description="Combined WS MongoDB migration CLI")
    parser.add_argument("command", choices=["up", "status", "verify"])
    parser.add_argument(
        "--uri", default=os.getenv("MONGODB_URI", "mongodb://localhost:27017/?directConnection=true")
    )
    parser.add_argument("--db", default=os.getenv("MONGODB_DB_NAME", "combined_ws"))
    args = parser.parse_args()

    client: MongoClient = MongoClient(args.uri, serverSelectionTimeoutMS=5000)
    try:
        db = client[args.db]
        runner = MongoMigrationRunner(db)
        if args.command == "up":
            applied = runner.apply_pending()
            print(f"Applied migrations: {applied or 'none (up to date)'}")
        elif args.command == "status":
            for row in runner.status():
                print(f"{row['version']}  {row['status']:8s}  {row['name']}")
        elif args.command == "verify":
            mismatches = runner.verify_integrity(discover_migrations())
            if mismatches:
                raise SystemExit("\n".join(mismatches))
            print("All applied migrations verified cleanly.")
    finally:
        client.close()


if __name__ == "__main__":
    main()

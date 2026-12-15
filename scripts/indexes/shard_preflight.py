"""Analyze a proposed ranged MongoDB shard key from offline index and frequency exports."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any


def assess(spec: dict[str, Any]) -> dict[str, Any]:
    key = spec["key"]
    indexes = spec["indexes"]
    counts = spec["value_counts"]
    shards = spec["shards"]
    if not isinstance(key, dict) or not key or any(
        type(direction) is not int or direction != 1 for direction in key.values()
    ):
        raise ValueError("Provide a nonempty ascending ranged key.")
    if type(shards) is not int or shards < 2:
        raise ValueError("Provide a shard count of at least two.")
    if not isinstance(counts, list) or any(type(count) is not int or count <= 0 for count in counts):
        raise ValueError("Provide positive integer counts, one per distinct candidate key value.")
    if not isinstance(indexes, list) or any(
        not isinstance(index, dict) or not isinstance(index.get("name"), str)
        or not isinstance(index.get("key"), dict) or not index["key"]
        for index in indexes
    ):
        raise ValueError("Provide an array of index documents with name and key fields.")

    prefix = list(key.items())
    supporting = []
    blockers = []
    warnings = []
    for index in indexes:
        name = index["name"]
        matches = list(index["key"].items())[: len(prefix)] == prefix
        collation = index.get("collation", {"locale": "simple"})
        if not isinstance(collation, dict):
            raise ValueError(f"Index {name} has an invalid collation.")
        simple = collation.get("locale") == "simple"
        complete = not any(index.get(option) for option in ("hidden", "sparse", "partialFilterExpression"))
        if matches and simple and complete:
            supporting.append(name)
        if index.get("unique") and name != "_id_" and (not matches or not simple):
            blockers.append(f"Unique index {name} requires the shard key prefix and simple collation.")
    if not supporting and counts:
        blockers.append("Create a visible, complete index with the shard key prefix and simple collation.")
    if "_id" not in key or len(key) != 1:
        warnings.append("Audit application-wide ID generation and include the shard key when resolving IDs.")

    largest_share = max(counts) / sum(counts) if counts else None
    if largest_share is None:
        warnings.append("No candidate frequency data was provided.")
    else:
        if len(counts) < shards:
            warnings.append("Fewer distinct key values than intended shards.")
        if largest_share > 1 / shards:
            warnings.append("The most frequent value exceeds an even share and cannot split across shards.")

    return {
        "key": key,
        "supporting_indexes": supporting,
        "blockers": blockers,
        "warnings": warnings,
        "largest_value_share": largest_share,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", type=Path, help="JSON file containing key, indexes, value_counts and shards")
    args = parser.parse_args()
    try:
        result = assess(json.loads(args.input.read_text(encoding="utf-8-sig")))
    except (OSError, KeyError, TypeError, ValueError) as exc:
        parser.error(str(exc))
    print(json.dumps(result, indent=2))
    return int(bool(result["blockers"]))


if __name__ == "__main__":
    raise SystemExit(main())

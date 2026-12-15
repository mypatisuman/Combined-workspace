from scripts.indexes.shard_preflight import assess


def test_detects_global_unique_index_conflict_and_hot_tenant() -> None:
    report = assess(
        {
            "key": {"workspace_id": 1},
            "indexes": [
                {"name": "_id_", "key": {"_id": 1}, "unique": True},
                {"name": "global_key", "key": {"project_id": 1}, "unique": True},
                {"name": "scoped_key", "key": {"workspace_id": 1, "project_id": 1}, "unique": True},
            ],
            "shards": 3,
            "value_counts": [9, 1],
        }
    )
    assert report["supporting_indexes"] == ["scoped_key"]
    assert len(report["blockers"]) == 1
    assert "global_key" in report["blockers"][0]
    assert report["largest_value_share"] == 0.9
    assert any("cannot split" in warning for warning in report["warnings"])


def test_partial_index_cannot_support_the_shard_key() -> None:
    report = assess(
        {
            "key": {"workspace_id": 1},
            "indexes": [
                {"name": "partial", "key": {"workspace_id": 1}, "partialFilterExpression": {"active": True}},
            ],
            "shards": 2,
            "value_counts": [1, 1],
        }
    )
    assert not report["supporting_indexes"]
    assert report["blockers"]

# MongoDB Search & Vector Search Index Scripts

Apply the MongoDB collection migrations first. Set `MONGODB_URI`, `MONGODB_DB_NAME`, and `EMBEDDING_DIMENSIONS` for the target deployment and embedding model. Then run:

```bash
python scripts/indexes/search_indexes.py --wait-seconds 90
```

The script creates absent indexes and waits for the current definitions to become ready and queryable. `--wait-seconds 0` submits index creation and returns without waiting. Failed, stale, and deleting indexes report a clear error. If an existing vector definition uses different dimensions, provision a versioned replacement and re-embed before switching retrieval to that index. The script preserves the existing index.

The development seed includes synthetic four-dimensional vectors. Use `EMBEDDING_DIMENSIONS=4` for a dedicated synthetic database. Keep the configured production dimensions on application databases. [MongoDB index readiness fields](https://www.mongodb.com/docs/manual/reference/operator/aggregation/listsearchindexes/)

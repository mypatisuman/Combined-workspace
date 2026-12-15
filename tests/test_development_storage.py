"""Development storage initialization preserves existing buckets and access errors."""

from unittest.mock import Mock

import pytest
from botocore.exceptions import ClientError

from scripts.storage.init_bucket import ensure_bucket


def test_development_bucket_is_created_only_when_missing() -> None:
    client = Mock()
    ensure_bucket(client, "artifacts", "us-east-1")
    client.create_bucket.assert_not_called()

    client.head_bucket.side_effect = ClientError({"ResponseMetadata": {"HTTPStatusCode": 404}}, "HeadBucket")
    ensure_bucket(client, "artifacts", "us-east-1")
    client.create_bucket.assert_called_once_with(Bucket="artifacts")


def test_development_bucket_reports_access_errors() -> None:
    client = Mock()
    client.head_bucket.side_effect = ClientError({"ResponseMetadata": {"HTTPStatusCode": 403}}, "HeadBucket")
    with pytest.raises(ClientError):
        ensure_bucket(client, "artifacts", "us-east-1")
    client.create_bucket.assert_not_called()

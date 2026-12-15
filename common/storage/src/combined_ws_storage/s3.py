"""S3-compatible artifact storage client (SeaweedFS local dev / S3 production)."""

from __future__ import annotations

import asyncio
import time
from typing import Any

import boto3
from botocore.client import Config
from botocore.exceptions import (
    BotoCoreError,
    ClientError,
    ConnectionClosedError,
    ConnectTimeoutError,
    EndpointConnectionError,
    ReadTimeoutError,
)
from combined_ws_contracts import DependencyCheck, DependencyStatus
from combined_ws_core.circuit_breaker import CircuitBreaker


def _transient_s3_error(error: Exception) -> bool:
    if isinstance(
        error, (ConnectionClosedError, ConnectTimeoutError, EndpointConnectionError, ReadTimeoutError)
    ):
        return True
    if isinstance(error, ClientError):
        status = error.response.get("ResponseMetadata", {}).get("HTTPStatusCode", 0)
        return status in {408, 429} or status >= 500
    return False


class S3ArtifactStore:
    """Thin S3-compatible client with readiness probing."""

    def __init__(
        self,
        *,
        endpoint_url: str,
        region: str,
        bucket: str,
        access_key_id: str,
        secret_access_key: str,
        breaker: CircuitBreaker | None = None,
    ) -> None:
        self._endpoint_url = endpoint_url
        self._region = region
        self._bucket = bucket
        self._access_key_id = access_key_id
        self._secret_access_key = secret_access_key
        self._client: Any | None = None
        self._breaker = breaker

    def _get_client(self) -> Any:
        if self._client is None:
            self._client = boto3.client(
                "s3",
                endpoint_url=self._endpoint_url,
                region_name=self._region,
                aws_access_key_id=self._access_key_id,
                aws_secret_access_key=self._secret_access_key,
                config=Config(
                    signature_version="s3v4",
                    connect_timeout=2,
                    read_timeout=3,
                    retries={"max_attempts": 1},
                ),
            )
        return self._client

    def _probe_sync(self) -> str:
        client = self._get_client()
        try:
            client.head_bucket(Bucket=self._bucket)
            return "bucket reachable"
        except ClientError as exc:
            code = exc.response.get("Error", {}).get("Code", "")
            if code in {"404", "NoSuchBucket"}:
                return "s3 endpoint reachable (bucket not yet created)"
            raise

    async def put(self, key: str, content: bytes) -> None:
        async def write() -> None:
            await asyncio.to_thread(
                self._get_client().put_object,
                Bucket=self._bucket,
                Key=key,
                Body=content,
                ContentType="application/octet-stream",
            )

        if self._breaker:
            await self._breaker.call(write, _transient_s3_error)
        else:
            await write()

    async def get(self, key: str, limit: int) -> bytes:
        def read() -> bytes:
            result = self._get_client().get_object(Bucket=self._bucket, Key=key)
            body = result["Body"]
            try:
                data: bytes = body.read(limit + 1)
                if len(data) > limit:
                    raise ValueError("Artifact exceeds the download limit.")
                return data
            finally:
                body.close()

        async def offload() -> bytes:
            return await asyncio.to_thread(read)

        return await self._breaker.call(offload, _transient_s3_error) if self._breaker else await offload()

    async def check_readiness(self) -> DependencyCheck:
        start = time.perf_counter()
        try:
            detail = await asyncio.to_thread(self._probe_sync)
            latency_ms = round((time.perf_counter() - start) * 1000, 2)
            return DependencyCheck(
                name="s3_storage",
                status=DependencyStatus.HEALTHY,
                latency_ms=latency_ms,
                detail=detail,
            )
        except (BotoCoreError, ClientError, OSError) as exc:
            latency_ms = round((time.perf_counter() - start) * 1000, 2)
            return DependencyCheck(
                name="s3_storage",
                status=DependencyStatus.UNAVAILABLE,
                latency_ms=latency_ms,
                detail=str(exc),
            )

"""Environment configuration and secret validation for Combined WS."""

from __future__ import annotations

import re
from functools import lru_cache
from typing import Literal

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

_PLACEHOLDER_PREFIX = "replace-with-"


class Settings(BaseSettings):
    """Validated runtime settings loaded from environment variables / .env."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    app_name: str = "combined-ws"
    app_version: str = "0.1.0"
    app_env: Literal["development", "test", "staging", "production"] = "development"
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"] = "INFO"

    api_host: str = "0.0.0.0"
    api_port: int = Field(default=8000, ge=1, le=65535)
    cors_origins: str = "http://localhost:3000"

    # Secret management: SecretStr prevents accidental serialization in logs/repr
    app_secret_key: SecretStr = Field(default=SecretStr("replace-with-64-char-random-hex-secret"))
    oauth_issuer_url: str = "http://localhost:8000"
    oauth_account_user_id: str = ""
    oauth_account_password_hash: SecretStr | None = None
    mcp_public_domain: str = ""
    mcp_allowed_hosts: str = ""
    mcp_allowed_extension_origins: str = ""
    envelope_master_key_b64: SecretStr = Field(default=SecretStr("replace-with-base64-32-byte-aes256-key"))

    # Primary MongoDB Persistence (PyMongo AsyncMongoClient)
    mongodb_uri: SecretStr = Field(default=SecretStr("mongodb://localhost:27017/?directConnection=true"))
    mongodb_db_name: str = Field(default="combined_ws", min_length=1)
    mongodb_connect_timeout_ms: int = Field(default=5000, ge=500, le=60000)
    mongodb_require_replica_set: bool = False
    mongodb_replica_keyword_reads: bool = False
    mongodb_replica_max_staleness_seconds: int = Field(default=120, ge=90, le=3600)
    circuit_failure_threshold: int = Field(default=5, ge=1, le=100)
    circuit_cooldown_seconds: int = Field(default=30, ge=1, le=600)

    # Redis & Celery
    redis_url: SecretStr = Field(default=SecretStr("redis://localhost:6379/0"))
    distributed_rate_limit_enabled: bool = False
    rate_limit_namespace: str = "combined-ws"
    celery_broker_url: SecretStr = Field(default=SecretStr("redis://localhost:6379/1"))
    celery_result_backend: SecretStr = Field(default=SecretStr("redis://localhost:6379/2"))

    # S3-Compatible Artifact Storage (SeaweedFS local dev or AWS S3)
    s3_endpoint_url: str = "http://localhost:8333"
    s3_region: str = "us-east-1"
    s3_bucket_artifacts: str = Field(default="combined-ws-artifacts", min_length=3)
    s3_access_key_id: SecretStr = Field(default=SecretStr("replace-with-local-s3-access-key"))
    s3_secret_access_key: SecretStr = Field(default=SecretStr("replace-with-local-s3-secret-key"))

    # Optional external model API keys (never required for core startup)
    openai_api_key: SecretStr | None = None
    anthropic_api_key: SecretStr | None = None
    gemini_api_key: SecretStr | None = None
    rag_mongodb_search_enabled: bool = False
    rag_openai_embedding_version: str | None = Field(default=None, min_length=1)
    rag_cache_enabled: bool = False
    rag_cache_embedding_ttl: int = Field(default=900, ge=1, le=86400)
    rag_cache_candidate_ttl: int = Field(default=30, ge=1, le=300)
    rag_cache_namespace: str = ""
    agent_openai_planner_model: str | None = Field(default=None, min_length=1)
    agent_openai_answer_model: str | None = Field(default=None, min_length=1)
    agent_answer_context_window: int = Field(default=8192, ge=4096, le=128000)
    knowledge_graph_sync_enabled: bool = False
    agent_workflow_background_enabled: bool = False
    workflow_pubsub_enabled: bool = False
    workflow_event_namespace: str = "combined-ws"
    workflow_relay_pool: str = ""
    knowledge_graph_sync_interval_seconds: int = Field(default=60, ge=10, le=3600)
    knowledge_graph_extraction_model: str | None = Field(default=None, min_length=1)
    memory_extraction_enabled: bool = False
    memory_extraction_model: str | None = Field(default=None, min_length=1)

    @field_validator("workflow_relay_pool")
    @classmethod
    def validate_workflow_relay_pool(cls, value: str) -> str:
        members = [item.strip() for item in value.split(",")] if value.strip() else []
        if len(members) > 16 or len(set(members)) != len(members) or any(
            not re.fullmatch(r"[a-zA-Z0-9_-]{1,32}", member) for member in members
        ):
            raise ValueError("Use up to 16 unique relay names with letters, digits, underscores or hyphens.")
        return ",".join(members)

    @property
    def workflow_relay_members(self) -> tuple[str, ...]:
        return tuple(self.workflow_relay_pool.split(",")) if self.workflow_relay_pool else ()

    @property
    def cors_origin_list(self) -> list[str]:
        return [origin.strip() for origin in self.cors_origins.split(",") if origin.strip()]

    @field_validator("mcp_allowed_extension_origins")
    @classmethod
    def validate_mcp_extension_origins(cls, value: str) -> str:
        origins = [origin.strip() for origin in value.split(",") if origin.strip()]
        if len(origins) > 16 or any(
            not re.fullmatch(r"chrome-extension://[a-p]{32}", origin) for origin in origins
        ):
            raise ValueError("Use exact chrome-extension origins with their 32-character IDs.")
        return ",".join(dict.fromkeys(origins))

    @property
    def mcp_extension_origin_list(self) -> list[str]:
        return self.mcp_allowed_extension_origins.split(",") if self.mcp_allowed_extension_origins else []

    @property
    def mcp_allowed_host_list(self) -> list[str]:
        hosts = ["127.0.0.1:*", "localhost:*", "[::1]:*", "testserver"]
        for raw in [self.mcp_public_domain, *self.mcp_allowed_hosts.split(",")]:
            cleaned = raw.strip()
            if cleaned and cleaned not in hosts:
                hosts.append(cleaned)
        return hosts

    @model_validator(mode="after")
    def validate_production_secrets(self) -> Settings:
        """Reject placeholder secrets and insecure defaults in staging/production."""
        if self.rag_cache_enabled:
            secret = self.app_secret_key.get_secret_value()
            if len(secret) < 32 or secret.startswith(_PLACEHOLDER_PREFIX):
                raise ValueError(
                    "RAG caching requires a non-placeholder APP_SECRET_KEY of at least 32 characters."
                )
        if (self.mongodb_require_replica_set or self.mongodb_replica_keyword_reads) and (
            "directconnection=true" in self.mongodb_uri.get_secret_value().lower()
        ):
            raise ValueError(
                "Replica mode requires MongoDB topology discovery. Remove directConnection=true."
            )
        if self.memory_extraction_enabled:
            if not self.mongodb_require_replica_set:
                raise ValueError("Memory extraction requires a transaction-capable MongoDB replica set.")
            key = self.openai_api_key.get_secret_value() if self.openai_api_key else ""
            if not self.memory_extraction_model or not self.rag_openai_embedding_version or not key.strip():
                raise ValueError(
                    "Memory extraction requires MEMORY_EXTRACTION_MODEL, OPENAI_API_KEY and "
                    "RAG_OPENAI_EMBEDDING_VERSION."
                )
        if self.app_env in {"staging", "production"}:
            secret_fields = {
                "APP_SECRET_KEY": self.app_secret_key.get_secret_value(),
                "ENVELOPE_MASTER_KEY_B64": self.envelope_master_key_b64.get_secret_value(),
                "S3_ACCESS_KEY_ID": self.s3_access_key_id.get_secret_value(),
                "S3_SECRET_ACCESS_KEY": self.s3_secret_access_key.get_secret_value(),
            }
            for env_name, val in secret_fields.items():
                if not val or val.startswith(_PLACEHOLDER_PREFIX):
                    raise ValueError(
                        f"{env_name} must be configured with a non-placeholder secret in {self.app_env}."
                    )
            if len(self.app_secret_key.get_secret_value()) < 32:
                raise ValueError("APP_SECRET_KEY must be at least 32 characters in staging/production.")
        return self


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()

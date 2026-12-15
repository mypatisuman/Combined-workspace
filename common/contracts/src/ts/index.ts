export type ProviderType = "chatgpt" | "claude" | "gemini" | "other";

export type WorkspaceRole = "owner" | "admin" | "editor" | "viewer";

export type MemoryCategory =
  | "episodic"
  | "semantic"
  | "procedural"
  | "project"
  | "branch"
  | "decision"
  | "working"
  | "artifact"
  | "preference"
  | "relationship";

export type MemoryScope = "workspace" | "project" | "branch" | "conversation";

export type MemoryStatus =
  | "proposed"
  | "pending_review"
  | "active"
  | "conflicted"
  | "superseded"
  | "rejected"
  | "archived"
  | "deleted"
  | "revoked";

export type IngestionOrigin =
  | "native_observed"
  | "explicit_import"
  | "api_controlled"
  | "manual_submission";

export type DependencyStatus = "healthy" | "degraded" | "unavailable";

export interface DependencyCheck {
  name: string;
  status: DependencyStatus;
  latency_ms: number | null;
  detail: string | null;
}

export interface HealthResponse {
  status: "ok";
  service: string;
  environment: string;
  version: string;
  timestamp: string;
}

export interface ReadinessResponse {
  status: "ready" | "degraded";
  service: string;
  database_engine: "mongodb";
  checks: DependencyCheck[];
  timestamp: string;
}

export interface SystemInfoResponse {
  service: string;
  version: string;
  architecture_mode: "modular_monolith";
  primary_database: "mongodb";
  mcp_endpoint: string;
  contracts_version: string;
}

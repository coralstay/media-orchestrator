// ---
// title: frontend_document_api_types
// description: 백엔드 /v1/documents/* REST API 및 RFC 9457 Problem Details TypeScript 계약 타입
// authors: [coralstay]
// license: AGPL-3.0-only
// status: draft
// created_date: '2026-12-14'
// updated_date: '2026-12-14'
// ---
// [왜] 백엔드 Pydantic/OpenAPI v1 응답 계약과 프론트엔드 상태 타입을 일치시켜 런타임 필드 오타를 컴파일 단계에서 차단한다.
// [동작] 작업 상태·산출물 메타·HATEOAS 링크·목록·준비 상태·RFC 9457 오류 인터페이스를 정의한다.
// [확인] npm run typecheck 및 Vitest 테스트로 검증한다.
// [한계] 백엔드 계약이 변경되면 contracts/openapi/document-v1.openapi.json과 함께 동기화한다.

export type ExtractorBackend = "pymupdf" | "pypdf";

export type DocumentJobState =
  | "accepted"
  | "preflight"
  | "queued"
  | "extracting"
  | "vlm_stage1"
  | "vlm_stage2"
  | "structuring"
  | "succeeded"
  | "retrying"
  | "dead_letter"
  | "rejected";

export type OutputFormat = "portable_markdown" | "json" | "chunks" | "report";

export interface HypermediaLink {
  href: string;
  method: string;
  type?: string | null;
}

export interface ArtifactDownloadMeta {
  portable_markdown: boolean;
  json_document: boolean;
  chunks: boolean;
  report: boolean;
}

export interface DocumentJob {
  job_id: string;
  trace_id: string;
  state: DocumentJobState;
  etag: string;
  source_filename: string;
  source_sha256: string;
  source_size_bytes: number;
  extractor: string;
  vlm_backend: string;
  page_count: number | null;
  pages_passed: number | null;
  attempt_count: number;
  artifacts: ArtifactDownloadMeta;
  has_repro_bundle: boolean;
  repro_replay_command: string | null;
  error_category: string | null;
  error_code: string | null;
  error_message: string | null;
  queue_wait_ms: number | null;
  total_duration_ms: number | null;
  peak_rss_mb: number | null;
  created_at: string;
  started_at: string | null;
  finished_at: string | null;
  links: Record<string, HypermediaLink>;
}

export interface DocumentJobList {
  items: DocumentJob[];
  count: number;
  total_count: number;
  limit: number;
  offset: number;
  links?: Record<string, HypermediaLink>;
}

export interface ReadinessStatus {
  ready: boolean;
  database: boolean;
  storage: boolean;
}

export type FeatureKey =
  | "document_studio"
  | "job_history"
  | "admin_redrive"
  | "experimental_vlm_preview"
  | "dev_diagnostics_panel";

export interface CapabilitiesSnapshot {
  environment: string;
  principal: string;
  role: string;
  features: Record<string, boolean>;
  release_flags: string[];
}

export interface ProblemDetail {
  type?: string;
  title?: string;
  status: number;
  detail?: string;
  error_code?: string;
  trace_id?: string;
}

export const TERMINAL_STATES: ReadonlySet<DocumentJobState> = new Set([
  "succeeded",
  "rejected",
  "dead_letter",
]);

// ---
// title: frontend_document_api_client
// description: RFC 9457 Problem Details·Idempotency-Key·If-None-Match(304)·429 Retry-After를 준수하는 REST API 클라이언트
// authors: [coralstay]
// license: AGPL-3.0-only
// status: draft
// created_date: '2026-12-14'
// updated_date: '2026-12-14'
// ---
// [왜] 컴포넌트가 raw fetch와 HTTP 표준 헤더 처리를 직접 떠안지 않도록 타입 안전 REST 클라이언트로 분리한다.
// [동작] PDF 제출(202), 조건부 상태 조회(ETag/304), 정본 산출물/재현 번들 다운로드, 최근 작업 목록 및 준비 상태 조회를 제공한다.
// [확인] frontend/src/__tests__/App.test.tsx 슬라이스 테스트로 검증한다.
// [한계] 인증 키는 호출 시 헤더(X-API-Key)로만 전달하며 번들이나 영구 저장소에 기록하지 않는다.
import type {
  DocumentJob,
  DocumentJobList,
  ExtractorBackend,
  OutputFormat,
  ProblemDetail,
  ReadinessStatus,
} from "../types/documentApi";

export class ApiRequestError extends Error {
  readonly status: number;
  readonly errorCode: string;
  readonly traceId: string;
  readonly retryAfterSeconds: number | null;

  constructor(problem: ProblemDetail, retryAfterSeconds: number | null = null) {
    super(problem.detail || problem.title || `HTTP ${problem.status}`);
    this.name = "ApiRequestError";
    this.status = problem.status;
    this.errorCode = problem.error_code || `HTTP_${problem.status}`;
    this.traceId = problem.trace_id || "";
    this.retryAfterSeconds = retryAfterSeconds;
  }
}

function buildAuthHeaders(apiKey: string): Record<string, string> {
  const trimmed = apiKey.trim();
  return trimmed ? { "X-API-Key": trimmed } : {};
}

async function parseErrorResponse(response: Response): Promise<ApiRequestError> {
  const retryRaw = response.headers.get("Retry-After");
  const retryAfter = retryRaw ? Number.parseInt(retryRaw, 10) : null;
  try {
    const body = (await response.json()) as Partial<ProblemDetail>;
    return new ApiRequestError(
      {
        status: response.status,
        title: body.title,
        detail: body.detail,
        error_code: body.error_code,
        trace_id: body.trace_id,
      },
      Number.isFinite(retryAfter) ? retryAfter : null,
    );
  } catch {
    return new ApiRequestError(
      { status: response.status, detail: `요청 처리에 실패했습니다 (HTTP ${response.status}).` },
      Number.isFinite(retryAfter) ? retryAfter : null,
    );
  }
}

function generateIdempotencyKey(): string {
  if (typeof crypto !== "undefined" && typeof crypto.randomUUID === "function") {
    return `ui-${crypto.randomUUID()}`;
  }
  return `ui-${Date.now()}-${Math.random().toString(16).slice(2, 10)}`;
}

export async function fetchReadiness(): Promise<ReadinessStatus> {
  const response = await fetch("/readyz");
  return (await response.json()) as ReadinessStatus;
}

export interface SubmitPdfParams {
  file: File;
  apiKey: string;
  extractor: ExtractorBackend;
  rejectDangerousPdf: boolean;
}

export async function submitPdfJob(params: SubmitPdfParams): Promise<DocumentJob> {
  const formData = new FormData();
  formData.append("file", params.file, params.file.name);
  formData.append("extractor", params.extractor);
  formData.append("vlm_backend", "none");
  formData.append("reject_dangerous_pdf", String(params.rejectDangerousPdf));

  const response = await fetch("/v1/documents/jobs", {
    method: "POST",
    headers: {
      ...buildAuthHeaders(params.apiKey),
      "Idempotency-Key": generateIdempotencyKey(),
    },
    body: formData,
  });
  if (!response.ok) {
    throw await parseErrorResponse(response);
  }
  return (await response.json()) as DocumentJob;
}

export async function pollDocumentJob(
  jobId: string,
  apiKey: string,
  currentEtag?: string,
): Promise<DocumentJob | null> {
  const headers: Record<string, string> = buildAuthHeaders(apiKey);
  if (currentEtag) {
    headers["If-None-Match"] = currentEtag;
  }
  const response = await fetch(`/v1/documents/jobs/${encodeURIComponent(jobId)}`, { headers });
  if (response.status === 304) {
    return null; // RFC 9110 조건부 GET: 상태 변경 없음
  }
  if (!response.ok) {
    throw await parseErrorResponse(response);
  }
  return (await response.json()) as DocumentJob;
}

export async function listRecentJobs(apiKey: string, limit = 10): Promise<DocumentJobList> {
  const response = await fetch(`/v1/documents/jobs?limit=${limit}&offset=0`, {
    headers: buildAuthHeaders(apiKey),
  });
  if (!response.ok) {
    throw await parseErrorResponse(response);
  }
  return (await response.json()) as DocumentJobList;
}

export async function fetchArtifactText(
  jobId: string,
  format: OutputFormat,
  apiKey: string,
): Promise<string> {
  const response = await fetch(
    `/v1/documents/jobs/${encodeURIComponent(jobId)}/artifacts/${encodeURIComponent(format)}`,
    { headers: buildAuthHeaders(apiKey) },
  );
  if (!response.ok) {
    throw await parseErrorResponse(response);
  }
  return await response.text();
}

export async function downloadBinaryEndpoint(
  url: string,
  filename: string,
  apiKey: string,
): Promise<void> {
  const response = await fetch(url, { headers: buildAuthHeaders(apiKey) });
  if (!response.ok) {
    throw await parseErrorResponse(response);
  }
  const blob = await response.blob();
  const objectUrl = URL.createObjectURL(blob);
  const anchor = document.createElement("a");
  anchor.href = objectUrl;
  anchor.download = filename;
  document.body.appendChild(anchor);
  anchor.click();
  anchor.remove();
  URL.revokeObjectURL(objectUrl);
}

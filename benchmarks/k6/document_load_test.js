// ---
// title: document_load_test
// description: k6 기반 대량 PDF 업로드 처리량·상위 95백분위 지연·종단간 성공률 부하 벤치마크
// authors: [coralstay]
// license: AGPL-3.0-only
// status: draft
// created_date: '2026-12-14'
// updated_date: '2026-12-14'
// ---
// [왜] 대량 문서 유입 시 게이트웨이 접수 지연과 워커 비동기 완료 지연·오류율을 실측해 병목을 정량 파악한다.
// [동작] 가상 사용자(VUs)가 최소 유효 PDF를 POST /v1/documents/jobs로 제출하고 완료까지 폴링해 임계치(p95, 실패율)를 검증한다.
// [확인] docker compose up -d 후 k6 run benchmarks/k6/document_load_test.js 실행으로 검증한다.
// [한계] 최소 1페이지 텍스트 PDF 기준이며 대용량 다페이지·vLLM 추론 부하는 별도 시나리오 프로필로 확장한다.
import http from "k6/http";
import { check, sleep } from "k6";
import { Trend, Rate } from "k6/metrics";

const BASE_URL = __ENV.MEDIA_ORCH_E2E_URL || "http://127.0.0.1:8000";
const API_KEY = __ENV.MEDIA_ORCH_API_KEY || "";
const AUTH_HEADERS = API_KEY ? { "X-API-Key": API_KEY } : {};
const e2eLatency = new Trend("document_e2e_completion_ms", true);
const jobSuccessRate = new Rate("document_job_success_rate");

const SAMPLE_PDF =
  "%PDF-1.4\n" +
  "1 0 obj<< /Type /Catalog /Pages 2 0 R >>endobj\n" +
  "2 0 obj<< /Type /Pages /Kids [3 0 R] /Count 1 >>endobj\n" +
  "3 0 obj<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>endobj\n" +
  "4 0 obj<< /Length 68 >>stream\nBT /F1 12 Tf 72 720 Td (Chapter 1 Load Test Portable Markdown 99.5) Tj ET\nendstream endobj\n" +
  "5 0 obj<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>endobj\n" +
  "xref\n0 6\n0000000000 65535 f \n0000000009 00000 n \n0000000058 00000 n \n0000000115 00000 n \n0000000241 00000 n \n0000000359 00000 n \n" +
  "trailer<< /Size 6 /Root 1 0 R >>\nstartxref\n429\n%%EOF\n";

export const options = {
  scenarios: {
    steady_document_ingest: {
      executor: "constant-vus",
      vus: Number(__ENV.K6_VUS || 4),
      duration: __ENV.K6_DURATION || "15s",
    },
  },
  thresholds: {
    http_req_failed: ["rate<0.02"],
    http_req_duration: ["p(95)<2000"],
    document_job_success_rate: ["rate>=0.98"],
    document_e2e_completion_ms: ["p(95)<15000"],
  },
};

export default function () {
  const started = Date.now();
  const payload = {
    file: http.file(SAMPLE_PDF, `bench_${__VU}_${__ITER}.pdf`, "application/pdf"),
    extractor: "pymupdf",
    vlm_backend: "none",
  };
  const submitRes = http.post(`${BASE_URL}/v1/documents/jobs`, payload, { headers: AUTH_HEADERS });
  const accepted = check(submitRes, {
    "submit status 202": (r) => r.status === 202,
  });
  if (!accepted) {
    jobSuccessRate.add(false);
    return;
  }

  const jobId = submitRes.json("job_id");
  let finalState = "queued";
  for (let i = 0; i < 40; i++) {
    sleep(0.25);
    const poll = http.get(`${BASE_URL}/v1/documents/jobs/${jobId}`, { headers: AUTH_HEADERS });
    if (poll.status === 200) {
      finalState = poll.json("state");
      if (finalState === "succeeded" || finalState === "rejected" || finalState === "dead_letter") {
        break;
      }
    }
  }

  const ok = finalState === "succeeded";
  jobSuccessRate.add(ok);
  if (ok) {
    e2eLatency.add(Date.now() - started);
  }
}

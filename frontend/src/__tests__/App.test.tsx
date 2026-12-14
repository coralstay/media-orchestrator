// ---
// title: frontend_app_slice_test
// description: PDF 업로드 화면의 비-PDF 거부·정상 업로드→포터블 마크다운 표시·401 오류 표시 Vitest L3 슬라이스 테스트
// authors: [coralstay]
// license: AGPL-3.0-only
// status: draft
// created_date: '2026-12-14'
// updated_date: '2026-12-14'
// ---
// [왜] 실제 백엔드 기동 없이도 업로드 UI·오류 안내·포터블 마크다운 미리보기 연동을 빠르게 회귀 검증한다.
// [동작] globalThis.fetch를 모의해 /readyz, POST /v1/documents/jobs, 산출물 조회, 401 차단을 검증한다.
// [확인] cd frontend && npm run test로 검증한다.
// [한계] 실제 Cloud Run 종단간 검증은 배포 후 라이브 검수에서 확인한다.
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { App } from "../App";

afterEach(() => {
  window.sessionStorage.clear();
  vi.restoreAllMocks();
});

describe("App PDF 업로드 UI 슬라이스", () => {
  it("비-PDF 파일 선택 시 오류 알림을 띄우고 업로드 버튼을 비활성 유지한다", async () => {
    vi.spyOn(globalThis, "fetch").mockResolvedValue(
      new Response(JSON.stringify({ ready: true, database: true, storage: true }), { status: 200 }),
    );
    render(<App />);

    const input = screen.getByLabelText("PDF 파일 선택");
    const txtFile = new File(["hello"], "notes.txt", { type: "text/plain" });
    fireEvent.change(input, { target: { files: [txtFile] } });

    expect(await screen.findByRole("alert")).toHaveTextContent("PDF 파일(.pdf)만 업로드할 수 있습니다.");
    expect(screen.getByRole("button", { name: /포터블 마크다운/ })).toBeDisabled();
  });

  it("정상 PDF 업로드 후 완료 시 포터블 마크다운 본문을 표시한다", async () => {
    const jobPayload = {
      job_id: "doc_ui_01",
      trace_id: "trace_ui_01",
      state: "succeeded",
      etag: '"job-doc_ui_01-v4-succeeded"',
      source_filename: "report.pdf",
      source_sha256: "a".repeat(64),
      source_size_bytes: 512,
      extractor: "pymupdf",
      vlm_backend: "none",
      page_count: 1,
      pages_passed: 1,
      attempt_count: 1,
      artifacts: { portable_markdown: true, json_document: true, chunks: true, report: true },
      has_repro_bundle: false,
      repro_replay_command: null,
      error_category: null,
      error_code: null,
      error_message: null,
      queue_wait_ms: 10,
      total_duration_ms: 120,
      peak_rss_mb: 64.5,
      created_at: "2026-12-14T00:00:00Z",
      started_at: "2026-12-14T00:00:00Z",
      finished_at: "2026-12-14T00:00:01Z",
      links: {},
    };

    vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
      const url = typeof input === "string" ? input : input.toString();
      if (url === "/readyz") {
        return new Response(JSON.stringify({ ready: true, database: true, storage: true }), { status: 200 });
      }
      if (url === "/v1/documents/jobs") {
        return new Response(JSON.stringify(jobPayload), { status: 202 });
      }
      if (url.includes("/artifacts/portable_markdown")) {
        return new Response('---\npmd_version: "pmd.v1"\n---\n# 테스트 문서\n', { status: 200 });
      }
      if (url.startsWith("/v1/documents/jobs?limit=")) {
        return new Response(JSON.stringify({ items: [jobPayload], count: 1, total_count: 1, limit: 10, offset: 0 }), {
          status: 200,
        });
      }
      return new Response("not found", { status: 404 });
    });

    render(<App />);
    const input = screen.getByLabelText("PDF 파일 선택");
    const pdf = new File(["%PDF-1.7\n1 0 obj<<>>endobj\n%%EOF\n"], "report.pdf", { type: "application/pdf" });
    fireEvent.change(input, { target: { files: [pdf] } });

    const submitBtn = await screen.findByRole("button", { name: /포터블 마크다운/ });
    await waitFor(() => expect(submitBtn).not.toBeDisabled());
    fireEvent.click(submitBtn);

    expect(await screen.findByText(/pmd_version: "pmd\.v1"/)).toBeInTheDocument();
    expect(screen.getByText(/doc_ui_01/)).toBeInTheDocument();
  });

  it("드롭존 클릭 시 이벤트 버블링 무한 재귀 없이 파일 입력 click을 1회만 호출한다", async () => {
    vi.spyOn(globalThis, "fetch").mockResolvedValue(
      new Response(JSON.stringify({ ready: true, database: true, storage: true }), { status: 200 }),
    );
    render(<App />);

    const input = screen.getByLabelText("PDF 파일 선택") as HTMLInputElement;
    const clickSpy = vi.spyOn(input, "click");
    const dropzone = screen.getByText(/PDF 파일을 여기에 끌어다 놓거나/).closest("[role='button']");
    expect(dropzone).not.toBeNull();

    fireEvent.click(dropzone!);
    expect(clickSpy).toHaveBeenCalledTimes(1);
  });

  it("401 인증 실패 시 오류 배너를 표시하고 /readyz 장애 시 점검 필요 배지를 띄운다", async () => {
    vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
      const url = typeof input === "string" ? input : input.toString();
      if (url === "/readyz") {
        return new Response(JSON.stringify({ ready: false, database: true, storage: false }), { status: 503 });
      }
      return new Response(
        JSON.stringify({
          status: 401,
          title: "Authentication Required",
          detail: "X-API-Key 자격 증명이 필요합니다.",
          error_code: "AUTH_MISSING_CREDENTIALS",
        }),
        { status: 401, headers: { "Content-Type": "application/problem+json" } },
      );
    });

    render(<App />);
    expect(await screen.findByText(/시스템 점검 필요/)).toBeInTheDocument();

    const input = screen.getByLabelText("PDF 파일 선택");
    const pdf = new File(["%PDF-1.7\n1 0 obj<<>>endobj\n%%EOF\n"], "auth.pdf", { type: "application/pdf" });
    fireEvent.change(input, { target: { files: [pdf] } });

    const submitBtn = await screen.findByRole("button", { name: /포터블 마크다운/ });
    await waitFor(() => expect(submitBtn).not.toBeDisabled());
    fireEvent.click(submitBtn);

    expect(await screen.findByRole("alert")).toHaveTextContent("X-API-Key 자격 증명이 필요합니다.");
  });
});

// ---
// title: frontend_feature_gate_test
// description: 외부 운영 환경 숨김과 개발 프리뷰·권한 부여 사용자 화면 분기를 검증하는 Vitest 테스트
// authors: [coralstay]
// license: AGPL-3.0-only
// status: draft
// created_date: '2026-12-15'
// updated_date: '2026-12-15'
// ---
// [왜] 동일 프론트엔드 번들이 서버 /v1/capabilities 응답에 따라 외부 방문자에게는 실험 화면을 숨기고
//   개발 프리뷰·권한 부여 사용자에게만 개발 진단 배너 및 허용 화면을 노출하는지 자동 검증한다.
// [동작] /v1/capabilities 모의 응답(production 기본 vs development 프리뷰 vs job_history 비활성 사용자)으로
//   App 렌더링 결과를 단언한다.
// [확인] cd frontend && npm run test로 검증한다.
// [한계] 실제 백엔드 403 차단은 tests/unit/test_feature_capabilities.py에서 별도로 검증한다.
import { render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { App } from "../App";

afterEach(() => {
  window.sessionStorage.clear();
  vi.restoreAllMocks();
});

describe("FeatureGate 환경 및 주체별 화면 분기", () => {
  it("운영(production) 기본 응답에서는 개발 프리뷰 배지와 진단 패널을 숨긴다", async () => {
    vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
      const url = typeof input === "string" ? input : input.toString();
      if (url === "/readyz") {
        return new Response(JSON.stringify({ ready: true, database: true, storage: true }), { status: 200 });
      }
      if (url === "/v1/capabilities") {
        return new Response(
          JSON.stringify({
            environment: "production",
            principal: "anonymous",
            role: "anonymous",
            features: {
              document_studio: true,
              job_history: true,
              admin_redrive: false,
              experimental_vlm_preview: false,
              dev_diagnostics_panel: false,
            },
            release_flags: ["experimental_vlm_preview", "dev_diagnostics_panel"],
          }),
          { status: 200 },
        );
      }
      return new Response("not found", { status: 404 });
    });

    render(<App />);
    await waitFor(() => expect(screen.getByText(/시스템 정상/)).toBeInTheDocument());
    expect(screen.queryByTestId("dev-preview-badge")).not.toBeInTheDocument();
    expect(screen.queryByTestId("dev-diagnostics-panel")).not.toBeInTheDocument();
    expect(screen.getByText(/최근 작업 이력/)).toBeInTheDocument();
  });

  it("개발 프리뷰 및 맞춤형 권한 응답에서는 DEV PREVIEW 배지·진단 패널을 노출하고 비허용 섹션을 숨긴다", async () => {
    vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
      const url = typeof input === "string" ? input : input.toString();
      if (url === "/readyz") {
        return new Response(JSON.stringify({ ready: true, database: true, storage: true }), { status: 200 });
      }
      if (url === "/v1/capabilities") {
        return new Response(
          JSON.stringify({
            environment: "development",
            principal: "client:user_b",
            role: "client",
            features: {
              document_studio: true,
              job_history: false,
              admin_redrive: false,
              experimental_vlm_preview: true,
              dev_diagnostics_panel: true,
            },
            release_flags: ["experimental_vlm_preview", "dev_diagnostics_panel"],
          }),
          { status: 200 },
        );
      }
      return new Response("not found", { status: 404 });
    });

    render(<App />);
    expect(await screen.findByTestId("dev-preview-badge")).toHaveTextContent("DEV PREVIEW (development)");
    expect(await screen.findByTestId("dev-diagnostics-panel")).toHaveTextContent("client:user_b");
    expect(screen.queryByText(/최근 작업 이력/)).not.toBeInTheDocument();
  });
});

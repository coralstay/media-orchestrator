// ---
// title: frontend_vite_config
// description: Vite React 빌드, 로컬 개발 API 프록시(/v1·/readyz) 및 Vitest jsdom 테스트 설정
// authors: [coralstay]
// license: AGPL-3.0-only
// status: draft
// created_date: '2026-12-14'
// updated_date: '2026-12-14'
// ---
// [왜] 로컬 개발 시 FastAPI(8000)로 API 요청을 프록시하고, 운영 빌드 시 FastAPI가 /에서 정적 서빙할 dist를 산출한다.
// [동작] Vite React 플러그인, /v1·/readyz 프록시, Vitest jsdom 환경 설정을 내보낸다.
// [확인] npm run test 및 npm run build로 검증한다.
// [한계] 운영 배포 시에는 프록시 없이 FastAPI 동일 출처(Same-Origin)에서 직접 서빙한다.
import react from "@vitejs/plugin-react";
import { defineConfig } from "vitest/config";

export default defineConfig({
  plugins: [react()],
  server: {
    port: 5173,
    proxy: {
      "/v1": "http://127.0.0.1:8000",
      "/readyz": "http://127.0.0.1:8000",
      "/metrics": "http://127.0.0.1:8000",
    },
  },
  test: {
    environment: "jsdom",
    globals: true,
    setupFiles: "./src/__tests__/setup.ts",
  },
});

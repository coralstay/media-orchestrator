// ---
// title: frontend_main
// description: React 19 브라우저 DOM 마운트 엔트리포인트
// authors: [coralstay]
// license: AGPL-3.0-only
// status: draft
// created_date: '2026-12-14'
// updated_date: '2026-12-14'
// ---
// [왜] 애플리케이션 루트 마운트와 전역 스타일 로드를 단일 진입점으로 분리한다.
// [동작] #root 요소에 StrictMode로 App 컴포넌트를 렌더링한다.
// [확인] npm run build 및 브라우저 접속으로 검증한다.
// [한계] 서버 사이드 렌더링 없이 정적 단일 페이지 앱으로 동작한다.
import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { App } from "./App";
import "./styles.css";

const container = document.getElementById("root");
if (!container) {
  throw new Error("#root 마운트 요소를 찾을 수 없습니다.");
}

createRoot(container).render(
  <StrictMode>
    <App />
  </StrictMode>,
);

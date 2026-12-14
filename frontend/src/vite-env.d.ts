// ---
// title: vite-env.d.ts
// description: Vite 클라이언트·CSS 사이드이펙트 임포트 타입 선언(TypeScript strict/TS2882 호환)
// authors: [coralstay]
// license: AGPL-3.0-only
// status: draft
// created_date: '2026-12-14'
// updated_date: '2026-12-14'
// ---
// [왜] TypeScript 6/7 계열의 strict 사이드이펙트 임포트 검사(TS2882)에서 './styles.css' 임포트가 타입 오류로 실패하는 것을 방지한다.
// [동작] Vite 공식 클라이언트 앰비언트 타입 선언(vite/client)을 컴파일 단위 전역으로 포함한다.
// [확인] cd frontend && npm run build (tsc --noEmit && vite build)로 검증한다.
// [한계] 커스텀 비표준 파일 확장자를 추가할 경우 별도 declare module 선언이 필요하다.
/// <reference types="vite/client" />

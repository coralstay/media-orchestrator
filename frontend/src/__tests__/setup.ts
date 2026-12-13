// ---
// title: frontend_test_setup
// description: Vitest DOM 단언 매처(@testing-library/jest-dom) 초기화 파일
// authors: [coralstay]
// license: AGPL-3.0-only
// status: draft
// created_date: '2026-12-14'
// updated_date: '2026-12-14'
// ---
// [왜] Vitest 테스트에서 toBeInTheDocument·toBeDisabled 같은 DOM 단언 매처를 사용한다.
// [동작] @testing-library/jest-dom/vitest 매처를 전역 등록한다.
// [확인] frontend/npm run test로 검증한다.
// [한계] 테스트 전용 진입점이며 운영 번들에는 포함되지 않는다.
import "@testing-library/jest-dom/vitest";

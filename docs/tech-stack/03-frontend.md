---
title: media-orchestrator 기술 스택 추적 — 03. 프론트엔드 (Vite · React 19)
description: 'Vite, React 19, TypeScript 6, Vitest & Testing Library, Node.js 24'
authors: [coralstay]
license: AGPL-3.0-only
status: draft
created_date: '2026-12-19'
updated_date: '2026-12-19'
---

# 03. 프론트엔드 (Vite · React 19) (`media-orchestrator`)

> 상위 지도: [`docs/tech-stack/README.md`](README.md) · 단일 정본: [`catalog.json`](catalog.json)

Vite, React 19, TypeScript 6, Vitest & Testing Library, Node.js 24

## 목차

- [Vite (`6.4.6 (@vitejs/plugin-react 4.7.0)` — 프론트엔드 번들러 · 개발 서버)](#vite-646-vitejsplugin-react-470)
- [React (`19.3.1` — UI 컴포넌트 런타임)](#react-1931)
- [TypeScript (`6.0.3` — 정적 타입 시스템)](#typescript-603)
- [Vitest & Testing Library (`Vitest 5.1.2 · @testing-library/react 16.3.3` — 프론트엔드 단위 · 슬라이스 테스트)](#vitest--testing-library-vitest-512--testing-libraryreact-1633)
- [Node.js 24 & npm 11 (`24 (node:24-alpine · npm 11.19)` — 프론트엔드 빌드 · 공급망 감사 런타임)](#nodejs-24--npm-11-24-node24-alpine--npm-1119)

---

## Vite (`6.4.6 (@vitejs/plugin-react 4.7.0)`)

- **분류 · 역할**: `프론트엔드 번들러 · 개발 서버` — 개발 시 API 프록시(/v1, /readyz, /metrics) 제공 및 프로덕션 정적 번들(frontend/dist) 생성해 FastAPI가 0원 단일 컨테이너로 서빙
- **공식 문서 루트**: [https://vite.dev/guide/](https://vite.dev/guide/)
- **오픈소스 저장소 (고정 기준 `v8.4.4`)**: [https://github.com/vitejs/vite](https://github.com/vitejs/vite)

### 우리 저장소 사용 위치

| 파일 경로 | 적용 내용 |
| :--- | :--- |
| [`frontend/vite.config.ts`](../../frontend/vite.config.ts) | @vitejs/plugin-react, 개발 프록시(127.0.0.1:8000), 통합 Vitest 설정 |
| [`Dockerfile`](../../Dockerfile) | Stage 0(frontend-builder) npm run build 후 frontend/dist를 Python 런타임에 복사 |

### 공식 문서 세부 기술 절

| 세부 기술 · 개념 | 공식 문서 절 링크 | 동작 원리 및 적용 포인트 |
| :--- | :--- | :--- |
| **Vite 프로덕션 빌드 (Rollup 번들링)** | [바로가기](https://vite.dev/guide/build.html) | 개발 시 네이티브 ESM 서빙, 프로덕션 시 해시 지문 포함 정적 에셋 번들로 최적화 |

### 오픈소스 구현 원리 · 예시 추적

| 추적 대상 | 고정 퍼머링크 (태그 / 커밋 해시) | 원리 및 코드 포인트 |
| :--- | :--- | :--- |
| **Vite 프로덕션 빌드 진입점 (node/build.ts)** | [소스 코드 보기](https://github.com/vitejs/vite/blob/v8.4.4/packages/vite/src/node/build.ts#L575-L605) | 플러그인 파이프라인을 구성하고 Rollup 번들러를 호출해 정적 dist 산출물을 생성 |

---

## React (`19.3.1`)

- **분류 · 역할**: `UI 컴포넌트 런타임` — PDF 드래그앤드롭 업로드, 조건부 폴링 훅(If-None-Match 304 / 429 Retry-After), XSS 안전 .pmd.md 미리보기 UI
- **공식 문서 루트**: [https://react.dev/reference/react](https://react.dev/reference/react)
- **오픈소스 저장소 (고정 기준 `v19.0.0`)**: [https://github.com/facebook/react](https://github.com/facebook/react)

### 우리 저장소 사용 위치

| 파일 경로 | 적용 내용 |
| :--- | :--- |
| [`frontend/src/main.tsx`](../../frontend/src/main.tsx) | createRoot + StrictMode 루트 마운트 |
| [`frontend/src/App.tsx`](../../frontend/src/App.tsx) | AbortController 레이스 취소, sessionStorage 키 상태, /v1/capabilities 연동 |
| [`frontend/src/hooks/useDocumentJobPolling.ts`](../../frontend/src/hooks/useDocumentJobPolling.ts) | 1.5초 ETag 304 폴링 및 429 Retry-After 백오프 커스텀 훅 |
| [`frontend/src/components/FeatureGate.tsx`](../../frontend/src/components/FeatureGate.tsx) | 환경별 피처 플래그 선언적 렌더링 가드 |

### 공식 문서 세부 기술 절

| 세부 기술 · 개념 | 공식 문서 절 링크 | 동작 원리 및 적용 포인트 |
| :--- | :--- | :--- |
| **React 커스텀 훅과 이펙트 정리(AbortController)** | [바로가기](https://react.dev/learn/reusing-logic-with-custom-hooks) | 폴링 타이머와 비동기 fetch 수명을 이펙트 클린업에 묶어 경쟁 조건(Race Condition) 차단 |

### 오픈소스 구현 원리 · 예시 추적

| 추적 대상 | 고정 퍼머링크 (태그 / 커밋 해시) | 원리 및 코드 포인트 |
| :--- | :--- | :--- |
| **ReactHooks.useEffect 디스패처 (ReactHooks.js)** | [소스 코드 보기](https://github.com/facebook/react/blob/v19.0.0/packages/react/src/ReactHooks.js#L114-L144) | 컴포넌트 커밋 단계 이후 비동기 구독과 정리(cleanup) 함수를 예약하는 코어 훅 |

---

## TypeScript (`6.0.3`)

- **분류 · 역할**: `정적 타입 시스템` — strict 모드 및 tsc --noEmit 빌드 게이트로 프론트엔드-FastAPI OpenAPI v1 스키마 일치 보장
- **공식 문서 루트**: [https://www.typescriptlang.org/docs/](https://www.typescriptlang.org/docs/)
- **오픈소스 저장소 (고정 기준 `v5.7.2`)**: [https://github.com/microsoft/TypeScript](https://github.com/microsoft/TypeScript)

### 우리 저장소 사용 위치

| 파일 경로 | 적용 내용 |
| :--- | :--- |
| [`frontend/tsconfig.json`](../../frontend/tsconfig.json) | strict, noUnusedLocals, noUnusedParameters, isolatedModules, moduleResolution: bundler |
| [`frontend/src/types/documentApi.ts`](../../frontend/src/types/documentApi.ts) | DocumentJobState·ProblemDetail·CapabilitiesSnapshot 엄격 계약 타입 |
| [`frontend/src/lib/documentApiClient.ts`](../../frontend/src/lib/documentApiClient.ts) | RFC 9457 오류 파싱·Idempotency-Key UUID·Retry-After 타입 안전 fetch 래퍼 |

### 공식 문서 세부 기술 절

| 세부 기술 · 개념 | 공식 문서 절 링크 | 동작 원리 및 적용 포인트 |
| :--- | :--- | :--- |
| **TSConfig strict 및 isolatedModules** | [바로가기](https://www.typescriptlang.org/tsconfig/#strict) | 엄격한 null 검사와 파일 단위 독립 트랜스파일 호환성을 컴파일 단계에서 강제 |

### 오픈소스 구현 원리 · 예시 추적

| 추적 대상 | 고정 퍼머링크 (태그 / 커밋 해시) | 원리 및 코드 포인트 |
| :--- | :--- | :--- |
| **TypeScript TypeChecker 코어 (checker.ts)** | [소스 코드 보기](https://github.com/microsoft/TypeScript/blob/v5.7.2/src/compiler/checker.ts#L1470-L1500) | AST 심볼 해석·유니언 타입 좁히기·제네릭 추론을 수행하는 컴파일러 타입 검사기 |

---

## Vitest & Testing Library (`Vitest 5.1.2 · @testing-library/react 16.3.3`)

- **분류 · 역할**: `프론트엔드 단위 · 슬라이스 테스트` — PDF 매직 헤더/용량 검증 단위 테스트, 업로드·미리보기·FeatureGate UI 슬라이스 테스트 및 CI JSON 리포트
- **공식 문서 루트**: [https://vitest.dev/guide/](https://vitest.dev/guide/)
- **오픈소스 저장소 (고정 기준 `v5.1.2`)**: [https://github.com/vitest-dev/vitest](https://github.com/vitest-dev/vitest)

### 우리 저장소 사용 위치

| 파일 경로 | 적용 내용 |
| :--- | :--- |
| [`frontend/vite.config.ts`](../../frontend/vite.config.ts) | jsdom 환경 및 setupFiles 통합 테스트 구성 |
| [`frontend/src/__tests__/App.test.tsx`](../../frontend/src/__tests__/App.test.tsx) | 비-PDF 거부·정상 .pmd.md 렌더링·401/503 오류 배너 UI 슬라이스 테스트 |
| [`frontend/src/__tests__/pdfValidation.test.ts`](../../frontend/src/__tests__/pdfValidation.test.ts) | 확장자·0바이트·%PDF- 매직 바이트·30MiB 상한 단위 테스트 |

### 공식 문서 세부 기술 절

| 세부 기술 · 개념 | 공식 문서 절 링크 | 동작 원리 및 적용 포인트 |
| :--- | :--- | :--- |
| **Vitest JSON 리포터 및 테스트 실행** | [바로가기](https://vitest.dev/guide/reporters.html) | 기계 판독 JSON 리포트를 출력해 VERIFICATION_REPORT.md SHA-256 무결성 파이프라인과 연결 |

### 오픈소스 구현 원리 · 예시 추적

| 추적 대상 | 고정 퍼머링크 (태그 / 커밋 해시) | 원리 및 코드 포인트 |
| :--- | :--- | :--- |
| **Vitest 코어 테스트 러너 (core.ts)** | [소스 코드 보기](https://github.com/vitest-dev/vitest/blob/v5.1.2/packages/vitest/src/node/core.ts#L81-L111) | Vite 변환 서버를 공유해 TypeScript/JSX 테스트를 고속 병렬 실행 |
| **React Testing Library render() 구현 (pure.js)** | [소스 코드 보기](https://github.com/testing-library/react-testing-library/blob/v16.3.3/src/pure.js#L238-L268) | jsdom 컨테이너 마운트·접근성 쿼리 바인딩·테스트 후 자동 cleanup 수행 |

---

## Node.js 24 & npm 11 (`24 (node:24-alpine · npm 11.19)`)

- **분류 · 역할**: `프론트엔드 빌드 · 공급망 감사 런타임` — Dockerfile 빌드 스테이지에서 정적 SPA 번들 생성 후 런타임에서 제거, CI npm audit 취약점 게이트 수행
- **공식 문서 루트**: [https://nodejs.org/docs/latest-v24.x/api/](https://nodejs.org/docs/latest-v24.x/api/)
- **오픈소스 저장소 (고정 기준 `v24.0.0`)**: [https://github.com/nodejs/node](https://github.com/nodejs/node)

### 우리 저장소 사용 위치

| 파일 경로 | 적용 내용 |
| :--- | :--- |
| [`Dockerfile`](../../Dockerfile) | FROM node:24-alpine AS frontend-builder 빌드 전용 스테이지 |
| [`.github/workflows/ci.yml`](../../.github/workflows/ci.yml) | actions/setup-node v7.2.0(Node 24) + npm ci + Vitest + build |

### 공식 문서 세부 기술 절

| 세부 기술 · 개념 | 공식 문서 절 링크 | 동작 원리 및 적용 포인트 |
| :--- | :--- | :--- |
| **npm ci 잠금 파일 기반 결정론적 설치** | [바로가기](https://docs.npmjs.com/cli/v11/commands/npm-ci) | package-lock.json을 수정하지 않고 정확한 트리로 설치해 CI 재현성 확보 |

### 오픈소스 구현 원리 · 예시 추적

| 추적 대상 | 고정 퍼머링크 (태그 / 커밋 해시) | 원리 및 코드 포인트 |
| :--- | :--- | :--- |
| **Node.js Web Streams ReadableStream 구현 (readablestream.js)** | [소스 코드 보기](https://github.com/nodejs/node/blob/v24.0.0/lib/internal/webstreams/readablestream.js#L243-L273) | Node.js 24 내장 WHATWG Web Streams ReadableStream 상태 머신과 백프레셔 큐 초기화 원리 |
| **npm CLI Audit 커맨드 구현 (audit.js)** | [소스 코드 보기](https://github.com/npm/cli/blob/libnpmpack-v8.0.6/lib/commands/audit.js#L8-L38) | 잠금 트리를 npm 취약점 권고 API와 대조해 HIGH/CRITICAL 발견 시 실패 반환 |

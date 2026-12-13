---
title: THIRD_PARTY_NOTICES
description: 외부 및 형제 저장소에서 복사·적응해 온 소스 코드의 출처, 커밋 기준, 라이선스 및 수정 내역 목록
authors: [coralstay]
license: AGPL-3.0-only
status: draft
created_date: '2026-12-14'
updated_date: '2026-12-14'
---

# Third-Party & Upstream Notices

이 문서는 `media-orchestrator` 저장소 내부로 복사하거나 적응해 온 모듈의 원본 출처(`upstream`), 기준 커밋, 라이선스, 적용 수정 사항을 기록합니다. `source-header` 규칙 `B6`의 정본 파일입니다.

---

## 1. `coralstay/doctree@dd5ffdc`

- **원본 저장소**: `git@github.com:coralstay/doctree.git` (`https://github.com/coralstay/doctree`)
- **기준 커밋**: `dd5ffdc`
- **라이선스**: `AGPL-3.0-only` (본 저장소 라이선스와 동일)
- **저작자**: `coralstay`
- **용도**: 독립 도큐먼트 처리 코어(`document-core`)의 `PDF` 구조 검증(`ISO 32000-1`), 위험 태그 정적 바이트 감사, `POSIX` 원자적 입출력·해시·잠금, 2단 비전 언어 모델 파이프라인, 9대 자동 품질 검증(`R1~R9`), 장·절 문서 구조화 및 무손실 포함관계 감사

| 이 저장소 경로 | 원본 경로 (`coralstay/doctree@dd5ffdc`) | 주요 적응 사항 |
| :--- | :--- | :--- |
| `document-core/src/document_core/shared/atomic_io.py` | `src/doctree/runtime_env/atomic_io.py` | `doctree` 전용 예외 대신 `document_core.shared.errors.StorageBoundaryError` 사용 |
| `document-core/src/document_core/shared/errors.py` | `src/doctree/runtime_env/boundary_errors.py` | 일시 오류(`TransientDocumentError`) · 영구 오류(`PermanentDocumentError`) · 보안 차단(`SecurityRejectedError`) 재시도 정책 계층으로 확장 |
| `document-core/src/document_core/shared/text_normalization.py` | `src/doctree/pipeline/vision_ocr.py`, `src/doctree/runtime_env/workspace_settings.py` | 개인 전자책 워터마크 정규식·`macOS` `Apple Vision` 결합 완전 제거, 범용 정규화·행번호 제거만 분리 |
| `document-core/src/document_core/ingestion/pdf_primitives.py` | `src/doctree/runtime_env/pdf_primitives.py` | `doctree` 결합 제거, 표준 라이브러리 단독 실행화 |
| `document-core/src/document_core/ingestion/pdf_audit_models.py` | `src/doctree/pdf_threat_audit/pdf_audit_models.py` | 패키지 경로를 `document_core.ingestion`으로 이관 |
| `document-core/src/document_core/ingestion/pdf_byte_inspector.py` | `src/doctree/pdf_threat_audit/pdf_byte_inspector.py` | 내부 import를 `document_core` 경로로 연결 |
| `document-core/src/document_core/quality/reading_order_metrics.py` | `src/doctree/pipeline/reading_order_metrics.py` | 개인 워터마크 정규식 제거 및 주입형 노이즈 필터로 일반화 |
| `document-core/src/document_core/quality/code_syntax_validator.py` | `src/doctree/pipeline/code_syntax_validator.py` | 내부 import를 `document_core` 경로로 연결 |
| `document-core/src/document_core/quality/formula_validator.py` | `src/doctree/pipeline/formula_validator.py` | 패키지 경로를 `document_core.quality`로 이관 |
| `document-core/src/document_core/quality/lexical_diff.py` | `src/doctree/pipeline/lexical_diff.py` | 개인 워터마크 정규식 제거 및 선택적 노이즈 필터 파라미터로 일반화 |
| `document-core/src/document_core/quality/verify_rules.py` | `src/doctree/pipeline/verify_rules.py` | 개인 워터마크 정규식·로컬 트랙 매니페스트 결합 제거 |
| `document-core/src/document_core/vlm/ports.py` | `src/doctree/pipeline/vlm_client.py` | 표준 코어 예외 승격·로그확률 퍼플렉시티 계산 통합 |
| `document-core/src/document_core/vlm/prompts.py` | `src/doctree/pipeline/vlm_prompts.py` | `macOS` `Apple Vision`·특정 서점 워터마크 문구를 플랫폼 중립 표현으로 일반화 |
| `document-core/src/document_core/vlm/two_stage_pipeline.py` | `src/doctree/pipeline/two_stage_vlm.py` | 로컬 도서 디렉터리 의존 제거, 순수 페이지 단위 실행 및 UTC 타임스탬프 적용 |
| `document-core/src/document_core/structuring/document_structurer.py` | `src/doctree/pipeline/book_structurer.py` | 로컬 도서 폴더·`vision_ocr` 결합 제거, 순수 페이지 수열 입력/출력 함수로 분리 |

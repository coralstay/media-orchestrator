---
title: portable-markdown-spec
description: 문서 처리 엔진의 1차 표준 산출물인 포터블 마크다운(Portable Markdown, .pmd.md, pmd.v1) 규격과 동반 4종 번들 명세
authors: [coralstay]
license: AGPL-3.0-only
status: draft
created_date: '2026-12-14'
updated_date: '2026-12-14'
---

# 포터블 마크다운(`Portable Markdown`, `.pmd.md`) 규격 명세서 (`pmd.v1`)

이 문서는 사용자가 PDF 문서를 업로드했을 때 서비스가 반환하는 1차 대표 산출물 **포터블 마크다운(`document.pmd.md`)**의 구조, 6대 이식성 불변식, 그리고 동반 기업용 산출물 3종(`document.json`, `chunks.jsonl`, `report.json`)의 역할을 정의합니다.

관련 구현 파일:
- 직렬화기·검증기: `document-core/src/document_core/pipeline/portable_markdown.py`
- 번들 생성기: `document-core/src/document_core/pipeline/orchestrator.py`
- 계약 테스트: `tests/contract/test_openapi_and_pmd_contract.py`

---

## 1. 왜 포터블 마크다운을 1차 산출물로 선택했는가 (`Why · How · Verify · Limit`)

1. **왜 필요한가 (`Why`)**
   - 일반 마크다운(`.md`) 문자열만 반환하면, 실행 서버의 로컬 파일 경로(`/Users/...`, `/tmp/...`)가 본문에 섞이거나, 운영체제별 줄바꿈(`CRLF` vs `LF`)과 macOS 한글 자모 분리(`NFD`)가 달라 GitHub·Obsidian·검색 증강 생성(`Retrieval-Augmented Generation`) 파이프라인으로 옮겼을 때 깨집니다.
   - 반대로 JSON만 반환하면 고객사 현업 담당자·검수자가 결과 문서를 눈으로 바로 읽고 검수하기 어렵습니다.
2. **어떻게 동작하는가 (`How`)**
   - `CanonicalDocument` 중간 표현을 입력받아 (a) 출처 추적용 표준 `YAML` 프론트매터를 머리에 붙이고, (b) 본문을 `UTF-8` + `NFC` 정규화 + `LF` 개행으로 통일하며, (c) 호스트 절대 경로 패턴을 `<redacted-host-path>`로 정화하고, (d) 페이지 경계 주석(`<!-- page:N -->`)을 단조 증가 순서로 삽입합니다.
   - 저장 직전 `validate_portable_markdown()`이 6대 이식성 불변식을 기계 검증합니다.
3. **무엇으로 확인하는가 (`Verify`)**
   - 단위·속성 테스트(`document-core/tests/test_portable_markdown.py`, `Hypothesis` 임의 텍스트 100회 이상 퍼징)와 계약 테스트(`tests/contract/test_openapi_and_pmd_contract.py`) 및 배포 후 검수(`deploy/onprem/acceptance_check.py`)에서 `.pmd.md` 다운로드 및 `pmd.v1` 검증을 자동 실행합니다.
4. **적용 경계 및 한계 (`Limit`)**
   - 현재 `pmd.v1`은 텍스트·표·코드 블록·수식 중심의 순수 텍스트 이식성에 집중합니다. PDF 내부 도표 이미지의 Base64 인라인 임베딩이나 별도 이미지 에셋 추출은 추후 이미지 도메인(`worker-image`) 연동 시 선택 옵션으로 확장합니다.

---

## 2. 파일 구조 예시 (`document.pmd.md`)

```markdown
---
pmd_version: "pmd.v1"
job_id: "5d38c7e9-41a8-4b64-a312-903a4b0b1f21"
source_filename: "quarterly_report.pdf"
source_sha256: "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"
engine_version: "0.1.0"
extractor: "pymupdf"
vlm_backend: "none"
page_count: 2
pages_passed: 2
generated_at_utc: "2026-12-14T00:00:00+00:00"
---

<!-- page:1 -->
# 1분기 실적 요약

매출은 전년 동기 대비 14% 증가했습니다.

<!-- page:2 -->
## 주요 지표 표

| 항목 | 실적 |
| --- | --- |
| 매출 | 120억 |
```

### 필수 YAML 프론트매터 키 (8종 필수 + 2종 보조)

| 키 | 필수 여부 | 설명 |
| :--- | :--- | :--- |
| `pmd_version` | 필수 | 포맷 규격 버전. 현재 고정값 `"pmd.v1"` |
| `job_id` | 필수 | 작업 고유 식별자 (`UUID`) |
| `source_filename` | 필수 | 업로드 원본 파일명 (경로 제거 완료) |
| `source_sha256` | 필수 | 원본 PDF 바이트의 `SHA-256` 해시 (출처 무결성 추적) |
| `engine_version` | 필수 | 처리에 사용된 `document-core` 엔진 버전 |
| `page_count` | 필수 | 전체 처리 페이지 수 |
| `pages_passed` | 필수 | 품질 규칙(`R1~R9`)을 통과한 페이지 수 |
| `generated_at_utc` | 필수 | 생성 시각 (`ISO 8601` UTC) |
| `extractor` | 보조 | 사용된 PDF 텍스트 추출기 (`pymupdf` 또는 `pypdf`) |
| `vlm_backend` | 보조 | 사용된 시각 언어 모델 백엔드 (`none`, `mock`, `vllm`, `gemini`) |

---

## 3. 6대 이식성 불변식 (`validate_portable_markdown`)

모든 `.pmd.md` 파일은 아래 6가지 조건을 **모두** 통과해야 유효(`valid=True`) 판정을 받습니다.

| 번호 | 불변식 | 검사 기준 | 차단하는 문제 |
| :--- | :--- | :--- | :--- |
| **PMD-01** | `LF` 전용 개행 | 문자열에 `\r` (`CR` / `CRLF`)이 0개 | Windows/Linux/macOS 간 줄바꿈 오염 및 해시 불일치 |
| **PMD-02** | `Unicode NFC` 정규화 | `content == unicodedata.normalize("NFC", content)` | macOS 한글 자모 분리(`NFD`)로 인한 검색 실패 및 깨짐 |
| **PMD-03** | 유효한 `YAML` 프론트매터 | `---\n...\n---\n` 구획과 필수 8개 키 비어있지 않음 | 출처·버전·품질 추적성 상실 |
| **PMD-04** | 호스트 절대 경로 부재 | `/Users/...`, `/home/...`, `file:///...`, `C:\...` 패턴 0건 | 내부 서버 경로 노출 보안 취약점 (`CWE-200`) |
| **PMD-05** | 코드 펜스 균형 | 행 시작 ```` ``` ```` 개수가 짝수 | 마크다운 렌더러·청커의 코드 블록 파손 |
| **PMD-06** | 단조 증가 페이지 앵커 | `<!-- page:N -->`이 1개 이상이며 중복 없이 엄격히 증가 | 페이지 원문 역추적 및 검색 출처 인용 실패 |

---

## 4. 동반 4종 기업용 산출물 번들 및 조회 API

작업이 `succeeded` 상태가 되면 객체 스토리지(`MinIO` / `Google Cloud Storage` / 로컬 파일시스템)에 아래 4종 파일이 함께 기록되며, `GET /v1/documents/jobs/{job_id}/artifacts/{artifact_name}`으로 내려받습니다.

| `artifact_name` | 저장 파일명 | Content-Type | 주요 소비자 | 용도 |
| :--- | :--- | :--- | :--- | :--- |
| `portable_markdown` | `document.pmd.md` | `text/markdown; charset=utf-8` | 사람 검수자, 위키, LLM 입력 | **1차 표준 산출물**. 어디로 옮겨도 깨지지 않는 자족적 마크다운 |
| `json` | `document.json` | `application/json` | 백엔드 연동 시스템 | 페이지별 텍스트, 구조화 문단, 품질 규칙(`R1~R9`) 상세 점수 포함 정본 JSON |
| `chunks` | `chunks.jsonl` | `application/x-ndjson` | 벡터 데이터베이스, 검색 증강 생성(`RAG`) | 페이지·섹션·문자 오프셋 메타데이터가 붙은 줄 단위 JSON 청크 |
| `report` | `report.json` | `application/json` | 품질 감사, 운영 지표 대시보드 | 처리 시간, 단계별 지연, 페이지 통과율, 포터블 마크다운 검증 결과 요약 |

실패(`rejected` 또는 `dead_letter`)한 작업은 대신 `GET /v1/documents/jobs/{job_id}/repro-bundle`로 **실패 재현 번들(`repro_bundle.tar.gz`)**을 내려받아 코어 엔지니어가 로컬에서 `doc-repro inspect` · `doc-repro replay`로 100% 동일 조건을 재현합니다.

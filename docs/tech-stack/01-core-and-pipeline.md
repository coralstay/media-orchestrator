---
title: media-orchestrator 기술 스택 추적 — 01. Python 코어 · 비동기 파이프라인 · 프로토콜
description: 'Python 3.14, uv, FastAPI, Uvicorn, Pydantic, PyMuPDF, pypdf, Celery, Kombu/RabbitMQ, Redis, HTTPX, gRPC/Protobuf, OpenFeature, vLLM, psutil, PyYAML, python-multipart'
authors: [coralstay]
license: AGPL-3.0-only
status: draft
created_date: '2026-12-19'
updated_date: '2026-12-19'
---

# 01. Python 코어 · 비동기 파이프라인 · 프로토콜 (`media-orchestrator`)

> 상위 지도: [`docs/tech-stack/README.md`](README.md) · 단일 정본: [`catalog.json`](catalog.json)

Python 3.14, uv, FastAPI, Uvicorn, Pydantic, PyMuPDF, pypdf, Celery, Kombu/RabbitMQ, Redis, HTTPX, gRPC/Protobuf, OpenFeature, vLLM, psutil, PyYAML, python-multipart

## 목차

- [Python 3.14 (CPython) (`3.14.11 (python:3.14-slim)` — 런타임 · 언어)](#python-314-cpython-31411-python314-slim)
- [uv (Astral) (`0.12.9` — Python 패키지 · 잠금 파일 관리)](#uv-astral-0129)
- [FastAPI (Starlette) (`0.168.0 (starlette 1.10.0)` — 비동기 HTTP 게이트웨이 프레임워크)](#fastapi-starlette-01680-starlette-1100)
- [Uvicorn (`0.56.0 (uvloop 0.24 · httptools 0.9)` — ASGI 웹 서버)](#uvicorn-0560-uvloop-024-httptools-09)
- [Pydantic & pydantic-settings (`2.14.4 · 2.16.4` — 스키마 검증 · 12-Factor 환경 설정)](#pydantic-pydantic-settings-2144-2164)
- [PyMuPDF (MuPDF Python 바인딩) (`2.2` — 고성능 PDF 파싱 · 래스터화)](#pymupdf-mupdf-python-바인딩-22)
- [pypdf (`7.3.1` — 순수 Python PDF 추출기 (폴백 어댑터))](#pypdf-731)
- [Celery (`5.7.0` — 분산 비동기 작업 큐 · 스케줄러)](#celery-570)
- [Kombu & RabbitMQ (`kombu 5.7.0 · rabbitmq:4-management-alpine` — AMQP 메시징 라이브러리 · 브로커)](#kombu-rabbitmq-kombu-570-rabbitmq4-management-alpine)
- [Redis & redis-py (`redis:7-alpine · redis-py 8.2.0` — 분산 세마포어 · 결과 백엔드)](#redis-redis-py-redis7-alpine-redis-py-820)
- [HTTPX (`0.29.0` — 현대적 HTTP 클라이언트 · MockTransport)](#httpx-0290)
- [gRPC Python & Protocol Buffers (`grpcio 1.86.0 · protobuf 7.37.0` — 내부 HTTP/2 RPC · 바이너리 계약)](#grpc-python-protocol-buffers-grpcio-1860-protobuf-7370)
- [CNCF OpenFeature Python SDK (`0.11.0` — 벤더 중립 피처 플래그 · A/B 버킷팅)](#cncf-openfeature-python-sdk-0110)
- [vLLM & NVIDIA CUDA MIG/MPS (선택 GPU 추론) (`vllm-openai v0.7.3 (오프라인 서빙 오버레이)` — 시각 언어 모델(VLM) 추론 엔진)](#vllm-nvidia-cuda-migmps-선택-gpu-추론-vllm-openai-v073-오프라인-서빙-오버레이)
- [psutil · PyYAML · python-multipart (`psutil 7.2.2 · PyYAML 6.0.4 · python-multipart 0.0.34` — 자원 계측 · 포터블 마크다운 파싱 · 멀티파트 스트림)](#psutil-pyyaml-python-multipart-psutil-722-pyyaml-604-python-multipart-0034)

---

## Python 3.14 (CPython) (`3.14.11 (python:3.14-slim)`)

- **분류 · 역할**: `런타임 · 언어` — PEP 695 네이티브 제네릭·StrEnum·표준 라이브러리 원자적 파일 쓰기 기반 문서 처리·게이트웨이 런타임
- **공식 문서 루트**: [https://docs.python.org/3/](https://docs.python.org/3/)
- **오픈소스 저장소 (고정 기준 `v3.12.13`)**: [https://github.com/python/cpython](https://github.com/python/cpython)

### 우리 저장소 사용 위치

| 파일 경로 | 적용 내용 |
| :--- | :--- |
| [`pyproject.toml`](../../pyproject.toml) | requires-python = '>=3.14' 및 Ruff target-version = 'py314' |
| [`platform/src/media_platform/feature_flags/router.py`](../../platform/src/media_platform/feature_flags/router.py) | PEP 695 네이티브 제네릭 문법(class FeatureStrategyRouter[T]) 및 Protocol 적용 |
| [`contracts/src/media_contracts/document/v1/schemas.py`](../../contracts/src/media_contracts/document/v1/schemas.py) | StrEnum·MappingProxyType·PEP 604 유니언 타입 활용 |
| [`document-core/src/document_core/shared/atomic_io.py`](../../document-core/src/document_core/shared/atomic_io.py) | POSIX fsync + os.replace 기반 원자적 파일 쓰기 |

### 공식 문서 세부 기술 절

| 세부 기술 · 개념 | 공식 문서 절 링크 | 동작 원리 및 적용 포인트 |
| :--- | :--- | :--- |
| **PEP 695 타입 파라미터 문법 (제네릭 클래스)** | [바로가기](https://peps.python.org/pep-0695/) | TypeVar 전역 선언 없이 class Router[T] 문법으로 간결하고 스코프가 명확한 제네릭 정의 |
| **Python 표준 라이브러리 ast 모듈** | [바로가기](https://docs.python.org/3/library/ast.html) | 아키텍처 피트니스(L2) 및 추상 구문 트리 변이 테스트(mut-audit)의 코드 구조 분석 기반 |

### 오픈소스 구현 원리 · 예시 추적

| 추적 대상 | 고정 퍼머링크 (태그 / 커밋 해시) | 원리 및 코드 포인트 |
| :--- | :--- | :--- |
| **CPython ast.NodeTransformer (Lib/ast.py)** | [소스 코드 보기](https://github.com/python/cpython/blob/v3.12.13/Lib/ast.py#L441-L471) | 추상 구문 트리를 순회·치환하는 표준 방문자 패턴으로 변이 테스트와 정적 감사에 활용 |

---

## uv (Astral) (`0.12.9`)

- **분류 · 역할**: `Python 패키지 · 잠금 파일 관리` — 97개 의존성 SHA-256 결정론적 잠금(uv.lock), 바이트코드 사전 컴파일, 컨테이너/CI 초고속 동기화
- **공식 문서 루트**: [https://docs.astral.sh/uv/](https://docs.astral.sh/uv/)
- **오픈소스 저장소 (고정 기준 `0.14.0`)**: [https://github.com/astral-sh/uv](https://github.com/astral-sh/uv)

### 우리 저장소 사용 위치

| 파일 경로 | 적용 내용 |
| :--- | :--- |
| [`uv.lock`](../../uv.lock) | 97개 런타임·백엔드·개발 의존성 SHA-256 해시 잠금 파일 |
| [`Dockerfile`](../../Dockerfile) | ghcr.io/astral-sh/uv:0.12.9 + uv sync --frozen --no-dev --extra backend + UV_COMPILE_BYTECODE=1 |
| [`.github/workflows/ci.yml`](../../.github/workflows/ci.yml) | astral-sh/setup-uv v7(0.12.9) 및 uvx mypy==2.5.0 격리 실행 |

### 공식 문서 세부 기술 절

| 세부 기술 · 개념 | 공식 문서 절 링크 | 동작 원리 및 적용 포인트 |
| :--- | :--- | :--- |
| **uv 프로젝트 잠금 및 재현 동기화 (uv sync --frozen)** | [바로가기](https://docs.astral.sh/uv/concepts/projects/sync/) | 잠금 파일 수정 없이 정확한 해시와 버전으로 가상 환경을 결정론적으로 복원 |

### 오픈소스 구현 원리 · 예시 추적

| 추적 대상 | 고정 퍼머링크 (태그 / 커밋 해시) | 원리 및 코드 포인트 |
| :--- | :--- | :--- |
| **uv PubGrub 의존성 해석기 (resolver/mod.rs)** | [소스 코드 보기](https://github.com/astral-sh/uv/blob/0.14.0/crates/uv-resolver/src/resolver/mod.rs#L122-L152) | Rust 기반 PubGrub 충돌 구동 버전 해석기로 전이 의존성 그래프를 밀리초 단위로 해석 |

---

## FastAPI (Starlette) (`0.168.0 (starlette 1.10.0)`)

- **분류 · 역할**: `비동기 HTTP 게이트웨이 프레임워크` — 의존성 주입 기반 RBAC, 업로드 크기 상한 미들웨어, RFC 9457 오류 응답, ETag/If-Match 조건부 요청, OpenAPI 3.1
- **공식 문서 루트**: [https://fastapi.tiangolo.com/](https://fastapi.tiangolo.com/)
- **오픈소스 저장소 (고정 기준 `0.168.0`)**: [https://github.com/fastapi/fastapi](https://github.com/fastapi/fastapi)

### 우리 저장소 사용 위치

| 파일 경로 | 적용 내용 |
| :--- | :--- |
| [`gateway-fastapi/src/gateway_fastapi/app.py`](../../gateway-fastapi/src/gateway_fastapi/app.py) | create_app() 팩토리, lifespan, ASGI 스트림 업로드 상한, RFC 9457 예외 핸들러, SPA 서빙 |
| [`gateway-fastapi/src/gateway_fastapi/routes/documents.py`](../../gateway-fastapi/src/gateway_fastapi/routes/documents.py) | APIRouter('/v1/documents'), Depends() RBAC, 202 Accepted, ETag/304, If-Match/412, Link 헤더 |
| [`gateway-fastapi/src/gateway_fastapi/http_standards.py`](../../gateway-fastapi/src/gateway_fastapi/http_standards.py) | application/problem+json 응답 및 hmac.compare_digest 상수 시간 키 인증 |
| [`gateway-fastapi/tests/test_documents_api_slice.py`](../../gateway-fastapi/tests/test_documents_api_slice.py) | TestClient 기반 L3 슬라이스 테스트 |

### 공식 문서 세부 기술 절

| 세부 기술 · 개념 | 공식 문서 절 링크 | 동작 원리 및 적용 포인트 |
| :--- | :--- | :--- |
| **FastAPI 의존성 주입 시스템 (Depends)** | [바로가기](https://fastapi.tiangolo.com/tutorial/dependencies/) | 경로 핸들러 시그니처를 정적 분석해 인증·권한·저장소 의존 트리를 요청마다 해결 |
| **Lifespan 이벤트 (시작/종료 자원 수명주기)** | [바로가기](https://fastapi.tiangolo.com/advanced/events/) | asynccontextmanager로 DB 풀·스토리지·OpenFeature 공급자 초기화와 우아한 정리를 보장 |

### 오픈소스 구현 원리 · 예시 추적

| 추적 대상 | 고정 퍼머링크 (태그 / 커밋 해시) | 원리 및 코드 포인트 |
| :--- | :--- | :--- |
| **FastAPI 요청 핸들러 조립기 (routing.py)** | [소스 코드 보기](https://github.com/fastapi/fastapi/blob/0.168.0/fastapi/routing.py#L413-L443) | 의존성 해결·Pydantic 검증·스레드풀 분기·응답 직렬화를 단일 ASGI 핸들러로 합성 |
| **의존성 트리 해석기 (dependencies/utils.py)** | [소스 코드 보기](https://github.com/fastapi/fastapi/blob/0.168.0/fastapi/dependencies/utils.py#L338-L368) | get_dependant()가 함수 시그니처를 재귀 검사해 Dependant 의존 그래프를 구축 |

---

## Uvicorn (`0.56.0 (uvloop 0.24 · httptools 0.9)`)

- **분류 · 역할**: `ASGI 웹 서버` — FastAPI 앱 팩토리(--factory) 구동 및 C 가속 이벤트 루프(uvloop)·HTTP 파서(httptools) 제공
- **공식 문서 루트**: [https://uvicorn.dev/](https://uvicorn.dev/)
- **오픈소스 저장소 (고정 기준 `e6a0beeff64f1ebb94f68d98069b1e8d37045827`)**: [https://github.com/Kludex/uvicorn](https://github.com/Kludex/uvicorn)

### 우리 저장소 사용 위치

| 파일 경로 | 적용 내용 |
| :--- | :--- |
| [`Dockerfile`](../../Dockerfile) | CMD ['uvicorn', 'gateway_fastapi.app:create_app', '--factory', '--host', '0.0.0.0', '--port', '8000'] |
| [`pyproject.toml`](../../pyproject.toml) | uvicorn[standard]>=0.34.0 백엔드 선택 의존성 선언 |

### 공식 문서 세부 기술 절

| 세부 기술 · 개념 | 공식 문서 절 링크 | 동작 원리 및 적용 포인트 |
| :--- | :--- | :--- |
| **Uvicorn ASGI 서버 배포 및 --factory 모드** | [바로가기](https://uvicorn.dev/deployment/) | 모듈 임포트 시 부작용 없이 팩토리 함수로 ASGI 애플리케이션을 지연 생성·기동 |

### 오픈소스 구현 원리 · 예시 추적

| 추적 대상 | 고정 퍼머링크 (태그 / 커밋 해시) | 원리 및 코드 포인트 |
| :--- | :--- | :--- |
| **Uvicorn Server 라이프사이클 루프 (server.py)** | [소스 코드 보기](https://github.com/Kludex/uvicorn/blob/e6a0beeff64f1ebb94f68d98069b1e8d37045827/uvicorn/server.py#L68-L98) | 시그널 핸들러·lifespan startup/shutdown·소켓 리스닝 및 우아한 연결 드레인을 관리 |

---

## Pydantic & pydantic-settings (`2.14.4 · 2.16.4`)

- **분류 · 역할**: `스키마 검증 · 12-Factor 환경 설정` — 불변 계약 DTO(frozen=True, extra='forbid'), JSON Schema 생성, MEDIA_ORCH_* 환경 변수 검증
- **공식 문서 루트**: [https://docs.pydantic.dev/latest/](https://docs.pydantic.dev/latest/)
- **오픈소스 저장소 (고정 기준 `fbe42e12864312cf95ffb1592f943d1778306e4d`)**: [https://github.com/pydantic/pydantic](https://github.com/pydantic/pydantic)

### 우리 저장소 사용 위치

| 파일 경로 | 적용 내용 |
| :--- | :--- |
| [`contracts/src/media_contracts/document/v1/schemas.py`](../../contracts/src/media_contracts/document/v1/schemas.py) | ConfigDict(frozen=True, extra='forbid') 불변 계약 모델 및 @field_validator |
| [`platform/src/media_platform/settings.py`](../../platform/src/media_platform/settings.py) | PlatformSettings(BaseSettings) MEDIA_ORCH_ 접두어 12-Factor 설정 로드 |
| [`gateway-fastapi/src/gateway_fastapi/document_presenters.py`](../../gateway-fastapi/src/gateway_fastapi/document_presenters.py) | OpenAPI/JSON 응답 DTO 모델 직렬화 |

### 공식 문서 세부 기술 절

| 세부 기술 · 개념 | 공식 문서 절 링크 | 동작 원리 및 적용 포인트 |
| :--- | :--- | :--- |
| **Pydantic v2 모델 및 ConfigDict 불변성** | [바로가기](https://docs.pydantic.dev/latest/concepts/models/) | Rust 코어(pydantic-core) 스키마 검증기로 미정의 필드 거부(extra='forbid')와 불변 계약 강제 |
| **pydantic-settings 환경 변수 관리** | [바로가기](https://docs.pydantic.dev/latest/concepts/pydantic_settings/) | 환경 변수·.env 파일 우선순위를 타입 검증된 불변 설정 객체로 바인딩 |

### 오픈소스 구현 원리 · 예시 추적

| 추적 대상 | 고정 퍼머링크 (태그 / 커밋 해시) | 원리 및 코드 포인트 |
| :--- | :--- | :--- |
| **Pydantic BaseModel 메타클래스 조립 (main.py)** | [소스 코드 보기](https://github.com/pydantic/pydantic/blob/fbe42e12864312cf95ffb1592f943d1778306e4d/pydantic/main.py#L127-L157) | 타입 어노테이션과 ConfigDict를 pydantic-core SchemaValidator로 컴파일 |

---

## PyMuPDF (MuPDF Python 바인딩) (`2.2`)

- **분류 · 역할**: `고성능 PDF 파싱 · 래스터화` — 암호화 PDF 차단, 정렬 텍스트 추출, 픽셀 폭탄 상한 적용 PNG 래스터화(워커·코어 격리 실행)
- **공식 문서 루트**: [https://pymupdf.readthedocs.io/en/latest/](https://pymupdf.readthedocs.io/en/latest/)
- **오픈소스 저장소 (고정 기준 `53cac511b60249ebbdc7c23211e8620d74de0938`)**: [https://github.com/pymupdf/PyMuPDF](https://github.com/pymupdf/PyMuPDF)

### 우리 저장소 사용 위치

| 파일 경로 | 적용 내용 |
| :--- | :--- |
| [`document-core/src/document_core/extractors/pymupdf_extractor.py`](../../document-core/src/document_core/extractors/pymupdf_extractor.py) | pymupdf.open() 컨텍스트, 암호화 거부, sort=True 텍스트 추출, 스케일 상한 get_pixmap() |
| [`tests/architecture/test_architecture_fitness.py`](../../tests/architecture/test_architecture_fitness.py) | 게이트웨이 계층의 pymupdf 직접 임포트 차단(코어·워커 하위 프로세스 격리) |

### 공식 문서 세부 기술 절

| 세부 기술 · 개념 | 공식 문서 절 링크 | 동작 원리 및 적용 포인트 |
| :--- | :--- | :--- |
| **PyMuPDF Document 및 페이지 텍스트·래스터화 API** | [바로가기](https://pymupdf.readthedocs.io/en/latest/document.html) | C 라이브러리 MuPDF를 바인딩해 대용량 PDF 페이지 트리 파싱과 지정 DPI 픽스맵 렌더링 수행 |

### 오픈소스 구현 원리 · 예시 추적

| 추적 대상 | 고정 퍼머링크 (태그 / 커밋 해시) | 원리 및 코드 포인트 |
| :--- | :--- | :--- |
| **PyMuPDF Document 클래스 (src/__init__.py)** | [소스 코드 보기](https://github.com/pymupdf/PyMuPDF/blob/53cac511b60249ebbdc7c23211e8620d74de0938/src/__init__.py#L2870-L2900) | MuPDF fz_document 수명주기·페이지 로드·암호화 검증을 감싸는 Python 래퍼 |

---

## pypdf (`7.3.1`)

- **분류 · 역할**: `순수 Python PDF 추출기 (폴백 어댑터)` — C 확장 의존성이 없는 순수 Python PageExtractorPort 폴백 구현으로 이중 추출기 호환성 검증
- **공식 문서 루트**: [https://pypdf.readthedocs.io/en/stable/](https://pypdf.readthedocs.io/en/stable/)
- **오픈소스 저장소 (고정 기준 `0ccd760ca8c547a8ca745936a6da4f99fea0aaf9`)**: [https://github.com/py-pdf/pypdf](https://github.com/py-pdf/pypdf)

### 우리 저장소 사용 위치

| 파일 경로 | 적용 내용 |
| :--- | :--- |
| [`document-core/src/document_core/extractors/pypdf_extractor.py`](../../document-core/src/document_core/extractors/pypdf_extractor.py) | PdfReader 기반 암호화 검사·mediabox 크기·extract_text() 어댑터 |
| [`document-core/src/document_core/extractors/__init__.py`](../../document-core/src/document_core/extractors/__init__.py) | ExtractorBackend.PYPDF 전략 팩토리 디스패치 |

### 공식 문서 세부 기술 절

| 세부 기술 · 개념 | 공식 문서 절 링크 | 동작 원리 및 적용 포인트 |
| :--- | :--- | :--- |
| **pypdf 텍스트 추출 및 페이지 객체 모델** | [바로가기](https://pypdf.readthedocs.io/en/stable/user/extract-text.html) | PDF 스트림 연산자(Tj/TJ)를 순수 Python으로 해석해 안전하고 이식성 높은 텍스트 추출 수행 |

### 오픈소스 구현 원리 · 예시 추적

| 추적 대상 | 고정 퍼머링크 (태그 / 커밋 해시) | 원리 및 코드 포인트 |
| :--- | :--- | :--- |
| **pypdf PdfReader 코어 파서 (_reader.py)** | [소스 코드 보기](https://github.com/py-pdf/pypdf/blob/0ccd760ca8c547a8ca745936a6da4f99fea0aaf9/pypdf/_reader.py#L96-L126) | xref 테이블·트레일러·페이지 트리를 지연 로딩으로 해석하는 리더 구현 |

---

## Celery (`5.7.0`)

- **분류 · 역할**: `분산 비동기 작업 큐 · 스케줄러` — acks_late·prefetch=1·워커 손실 시 재큐잉·DLQ 거부·주기적 좀비 회수(Celery Beat) 비동기 파이프라인
- **공식 문서 루트**: [https://docs.celeryq.dev/en/stable/](https://docs.celeryq.dev/en/stable/)
- **오픈소스 저장소 (고정 기준 `0e500e09c40ad4fde502b5f3c9c45914fcee4e5c`)**: [https://github.com/celery/celery](https://github.com/celery/celery)

### 우리 저장소 사용 위치

| 파일 경로 | 적용 내용 |
| :--- | :--- |
| [`worker-document/src/document_worker/celery_app.py`](../../worker-document/src/document_worker/celery_app.py) | task_acks_late=True, prefetch=1, max_tasks_per_child=100, Beat 좀비 회수·만료 정리 스케줄 |
| [`worker-document/src/document_worker/tasks.py`](../../worker-document/src/document_worker/tasks.py) | self.retry() 일시 오류 재시도 및 Reject(requeue=False) 영구 실패 DLQ 라우팅 |
| [`gateway-fastapi/src/gateway_fastapi/task_dispatcher.py`](../../gateway-fastapi/src/gateway_fastapi/task_dispatcher.py) | 문자열 작업명 send_task()로 게이트웨이-워커 간 임포트 결합 0 유지 |

### 공식 문서 세부 기술 절

| 세부 기술 · 개념 | 공식 문서 절 링크 | 동작 원리 및 적용 포인트 |
| :--- | :--- | :--- |
| **Celery 작업 신뢰성 설정 (acks_late · prefetch · Reject)** | [바로가기](https://docs.celeryq.dev/en/stable/userguide/tasks.html) | 실행 완료 후 ACK와 프리페치 1 제한으로 워커 OOM 종료 시 작업 유실과 편중 배정 방지 |

### 오픈소스 구현 원리 · 예시 추적

| 추적 대상 | 고정 퍼머링크 (태그 / 커밋 해시) | 원리 및 코드 포인트 |
| :--- | :--- | :--- |
| **Celery Consumer 브로커 소비 루프 (consumer.py)** | [소스 코드 보기](https://github.com/celery/celery/blob/0e500e09c40ad4fde502b5f3c9c45914fcee4e5c/celery/worker/consumer/consumer.py#L146-L176) | 부트스텝 파이프라인으로 브로커 연결·QoS 프리페치·하트비트·작업 소비를 조율 |
| **Celery App 코어 진입점 (app/base.py)** | [소스 코드 보기](https://github.com/celery/celery/blob/0e500e09c40ad4fde502b5f3c9c45914fcee4e5c/celery/app/base.py#L376-L406) | send_task() 직렬화·라우팅·작업 레지스트리 등록을 담당하는 애플리케이션 객체 |

---

## Kombu & RabbitMQ (`kombu 5.7.0 · rabbitmq:4-management-alpine`)

- **분류 · 역할**: `AMQP 메시징 라이브러리 · 브로커` — document.direct / document.dlx 익스체인지와 내구성 큐·데드레터(DLQ) 토폴로지 계약 일치 보장
- **공식 문서 루트**: [https://www.rabbitmq.com/docs](https://www.rabbitmq.com/docs)
- **오픈소스 저장소 (고정 기준 `v4.4.2`)**: [https://github.com/rabbitmq/rabbitmq-server](https://github.com/rabbitmq/rabbitmq-server)

### 우리 저장소 사용 위치

| 파일 경로 | 적용 내용 |
| :--- | :--- |
| [`worker-document/src/document_worker/celery_app.py`](../../worker-document/src/document_worker/celery_app.py) | document.direct/document.dlx 익스체인지 및 document.ingest/vlm/dlq 내구성 큐 선언 |
| [`gateway-fastapi/src/gateway_fastapi/task_dispatcher.py`](../../gateway-fastapi/src/gateway_fastapi/task_dispatcher.py) | 워커와 동일한 GATEWAY_DOCUMENT_QUEUES 선언으로 AMQP 406 불일치 차단 |
| [`tests/contract/test_openapi_and_pmd_contract.py`](../../tests/contract/test_openapi_and_pmd_contract.py) | 게이트웨이 vs 워커 DLX 큐 토폴로지 1:1 계약 검증 |
| [`docker-compose.yml`](../../docker-compose.yml) | rabbitmq:4-management-alpine AMQP 5672 및 헬스체크 구성 |

### 공식 문서 세부 기술 절

| 세부 기술 · 개념 | 공식 문서 절 링크 | 동작 원리 및 적용 포인트 |
| :--- | :--- | :--- |
| **RabbitMQ Dead Letter Exchanges (DLX)** | [바로가기](https://www.rabbitmq.com/docs/dlx) | 워커가 Reject(requeue=False)한 독성 메시지를 별도 DLX/DLQ로 격리해 무한 재시도 루프 차단 |

### 오픈소스 구현 원리 · 예시 추적

| 추적 대상 | 고정 퍼머링크 (태그 / 커밋 해시) | 원리 및 코드 포인트 |
| :--- | :--- | :--- |
| **RabbitMQ 데드레터 발행 구현 (rabbit_dead_letter.erl)** | [소스 코드 보기](https://github.com/rabbitmq/rabbitmq-server/blob/v4.4.2/deps/rabbit/src/rabbit_dead_letter.erl#L24-L54) | 거부·만료된 메시지에 x-death 헤더를 부착하고 지정된 데드레터 익스체인지로 재라우팅 |
| **Kombu AMQP Connection 추상화 (connection.py)** | [소스 코드 보기](https://github.com/celery/kombu/blob/4718dbbbc89fed3f6b43def03824f9ee57ed623a/kombu/connection.py#L90-L120) | 전송 어댑터·재연결 백오프·채널 풀링을 캡슐화하는 Python 메시징 클라이언트 |

---

## Redis & redis-py (`redis:7-alpine · redis-py 8.2.0`)

- **분류 · 역할**: `분산 세마포어 · 결과 백엔드` — SET NX EX 슬롯 점유와 원자적 Lua Compare-And-Delete로 GPU vLLM 동시 실행 수 제어 및 Celery 결과 저장
- **공식 문서 루트**: [https://redis.io/docs/latest/](https://redis.io/docs/latest/)
- **오픈소스 저장소 (고정 기준 `8.12.2`)**: [https://github.com/redis/redis](https://github.com/redis/redis)

### 우리 저장소 사용 위치

| 파일 경로 | 적용 내용 |
| :--- | :--- |
| [`worker-document/src/document_worker/process_isolation.py`](../../worker-document/src/document_worker/process_isolation.py) | RedisConcurrencyLimiter: SET NX EX + 원자적 Lua Compare-And-Delete 세마포어 |
| [`worker-document/src/document_worker/celery_app.py`](../../worker-document/src/document_worker/celery_app.py) | Celery 결과 백엔드(backend=cfg.redis_url) 연결 |
| [`tests/integration/test_postgres_minio_integration.py`](../../tests/integration/test_postgres_minio_integration.py) | 실제 Redis 7 대상 12스레드 동시성 상한(max=3) 및 소유권 안전 해제 통합 테스트 |

### 공식 문서 세부 기술 절

| 세부 기술 · 개념 | 공식 문서 절 링크 | 동작 원리 및 적용 포인트 |
| :--- | :--- | :--- |
| **Redis SET NX EX 원자적 잠금 패턴** | [바로가기](https://redis.io/docs/latest/commands/set/) | 단일 스레드 원자 연산으로 키 미존재 시에만 TTL 포함 토큰을 설정해 분산 상호 배제 구현 |

### 오픈소스 구현 원리 · 예시 추적

| 추적 대상 | 고정 퍼머링크 (태그 / 커밋 해시) | 원리 및 코드 포인트 |
| :--- | :--- | :--- |
| **Redis SET 명령 코어 (src/t_string.c)** | [소스 코드 보기](https://github.com/redis/redis/blob/8.12.2/src/t_string.c#L87-L117) | setGenericCommand()가 NX/XX 조건 검사와 만료 시각 설정을 단일 원자 단계로 처리 |
| **redis-py 분산 Lock 구현 (redis/lock.py)** | [소스 코드 보기](https://github.com/redis/redis-py/blob/6f5fd041a58faacd3156c79d802c277ef1252dd4/redis/lock.py#L14-L44) | 토큰 비교 후 삭제(Lua 스크립트)로 타 워커의 잠금을 오삭제하지 않도록 보호하는 참조 패턴 |

---

## HTTPX (`0.29.0`)

- **분류 · 역할**: `현대적 HTTP 클라이언트 · MockTransport` — vLLM OpenAI 호환 서버 호출(세분화 타임아웃·Retry-After·회로 차단기) 및 MockTransport 오프라인 단위 검증
- **공식 문서 루트**: [https://www.python-httpx.org/](https://www.python-httpx.org/)
- **오픈소스 저장소 (고정 기준 `0.29.0`)**: [https://github.com/encode/httpx](https://github.com/encode/httpx)

### 우리 저장소 사용 위치

| 파일 경로 | 적용 내용 |
| :--- | :--- |
| [`document-core/src/document_core/vlm/vllm_client.py`](../../document-core/src/document_core/vlm/vllm_client.py) | httpx.Client + connect/read/write/pool 타임아웃 + BaseTransport 주입 + VllmCircuitBreaker |
| [`document-core/tests/test_document_core_pipeline.py`](../../document-core/tests/test_document_core_pipeline.py) | httpx.MockTransport로 200/429(Retry-After)/503/타임아웃 오프라인 단위 테스트 |
| [`tests/e2e/test_full_stack_e2e.py`](../../tests/e2e/test_full_stack_e2e.py) | 전체 스택 블랙박스 종단(E2E) HTTP 클라이언트 |

### 공식 문서 세부 기술 절

| 세부 기술 · 개념 | 공식 문서 절 링크 | 동작 원리 및 적용 포인트 |
| :--- | :--- | :--- |
| **HTTPX 타임아웃 및 커스텀 Transport** | [바로가기](https://www.python-httpx.org/advanced/transports/) | 네트워크 계층을 BaseTransport로 추상화해 실서버 없이 MockTransport로 오류 시나리오 재현 |

### 오픈소스 구현 원리 · 예시 추적

| 추적 대상 | 고정 퍼머링크 (태그 / 커밋 해시) | 원리 및 코드 포인트 |
| :--- | :--- | :--- |
| **HTTPX Client 요청 파이프라인 (_client.py)** | [소스 코드 보기](https://github.com/encode/httpx/blob/0.29.0/httpx/_client.py#L594-L624) | 커넥션 풀·리다이렉트·인증·타임아웃을 Transport.handle_request()로 위임하는 동기 클라이언트 |

---

## gRPC Python & Protocol Buffers (`grpcio 1.86.0 · protobuf 7.37.0`)

- **분류 · 역할**: `내부 HTTP/2 RPC · 바이너리 계약` — DocumentEngineService(InspectPdf/ProcessDocument), 서비스 토큰 제로 트러스트 인터셉터, gRPC 표준 헬스 체크
- **공식 문서 루트**: [https://grpc.io/docs/languages/python/](https://grpc.io/docs/languages/python/)
- **오픈소스 저장소 (고정 기준 `v1.86.1`)**: [https://github.com/grpc/grpc](https://github.com/grpc/grpc)

### 우리 저장소 사용 위치

| 파일 경로 | 적용 내용 |
| :--- | :--- |
| [`contracts/proto/coralstay/document/v1/document_engine.proto`](../../contracts/proto/coralstay/document/v1/document_engine.proto) | Google AIP 스타일 Proto3 서비스 계약 및 상태 코드 매핑 |
| [`worker-document/src/document_worker/grpc_server.py`](../../worker-document/src/document_worker/grpc_server.py) | ServiceTokenAuthInterceptor + AIP-193 StatusCode + grpc_health.v1.HealthServicer |
| [`worker-document/tests/test_grpc_engine_slice.py`](../../worker-document/tests/test_grpc_engine_slice.py) | 로컬 HTTP/2 loopback 채널 대상 L3 슬라이스 테스트 |

### 공식 문서 세부 기술 절

| 세부 기술 · 개념 | 공식 문서 절 링크 | 동작 원리 및 적용 포인트 |
| :--- | :--- | :--- |
| **gRPC Python 기본 및 인터셉터** | [바로가기](https://grpc.io/docs/languages/python/basics/) | protoc 스텁과 C-core HTTP/2 전송 계층으로 저지연 타입 안전 내부 RPC 제공 |

### 오픈소스 구현 원리 · 예시 추적

| 추적 대상 | 고정 퍼머링크 (태그 / 커밋 해시) | 원리 및 코드 포인트 |
| :--- | :--- | :--- |
| **gRPC Python 서버 상태 머신 (_server.py)** | [소스 코드 보기](https://github.com/grpc/grpc/blob/v1.86.1/src/python/grpcio/grpc/_server.py#L1124-L1154) | 스레드풀 실행기·인터셉터 체인·우아한 종료(grace) 단계를 관리하는 서버 구현 |
| **Protobuf Python Message 베이스 (message.py)** | [소스 코드 보기](https://github.com/protocolbuffers/protobuf/blob/v37.0/python/google/protobuf/message.py#L41-L71) | SerializeToString/ParseFromString 바이너리 직렬화 인터페이스를 정의하는 기반 클래스 |

---

## CNCF OpenFeature Python SDK (`0.11.0`)

- **분류 · 역할**: `벤더 중립 피처 플래그 · A/B 버킷팅` — 단조 SHA-256 비율 롤아웃 규칙, 4단계 감사 훅, GoF 전략 토글 라우터로 배포와 기능 개방을 분리
- **공식 문서 루트**: [https://openfeature.dev/docs/reference/intro](https://openfeature.dev/docs/reference/intro)
- **오픈소스 저장소 (고정 기준 `v0.11.0`)**: [https://github.com/open-feature/python-sdk](https://github.com/open-feature/python-sdk)

### 우리 저장소 사용 위치

| 파일 경로 | 적용 내용 |
| :--- | :--- |
| [`platform/src/media_platform/feature_flags/provider.py`](../../platform/src/media_platform/feature_flags/provider.py) | ProgrammableOpenFeatureProvider(AbstractProvider) 불리언·문자열 평가 구현 |
| [`platform/src/media_platform/feature_flags/rules.py`](../../platform/src/media_platform/feature_flags/rules.py) | 명세(Specification) 조합 규칙 및 단조 SHA-256 0..99 PercentageRolloutRule |
| [`platform/src/media_platform/feature_flags/hooks.py`](../../platform/src/media_platform/feature_flags/hooks.py) | AuditTelemetryHook(Hook) 4단계(before/after/error/finally_after) 감사 텔레메트리 |
| [`platform/src/media_platform/feature_flags/router.py`](../../platform/src/media_platform/feature_flags/router.py) | FeatureStrategyRouter[T] 제네릭 전략 패턴 토글 라우터 |

### 공식 문서 세부 기술 절

| 세부 기술 · 개념 | 공식 문서 절 링크 | 동작 원리 및 적용 포인트 |
| :--- | :--- | :--- |
| **OpenFeature 평가 API · Provider · Hook 규격** | [바로가기](https://openfeature.dev/specification/) | 애플리케이션 코드를 플래그 평가 표준 인터페이스에 고정하고 공급자·감사 훅을 교체 가능하게 분리 |

### 오픈소스 구현 원리 · 예시 추적

| 추적 대상 | 고정 퍼머링크 (태그 / 커밋 해시) | 원리 및 코드 포인트 |
| :--- | :--- | :--- |
| **OpenFeatureClient 평가 파이프라인 (client.py)** | [소스 코드 보기](https://github.com/open-feature/python-sdk/blob/v0.11.0/openfeature/client.py#L78-L108) | EvaluationContext 병합, before/after/error 훅 실행, 공급자 실패 시 안전한 기본값 반환 |
| **OpenFeature Hook 4단계 생명주기 (hook/__init__.py)** | [소스 코드 보기](https://github.com/open-feature/python-sdk/blob/v0.11.0/openfeature/hook/__init__.py#L35-L65) | 플래그 평가 전후에 텔레메트리·감사 로그를 횡단 주입하는 훅 인터페이스 |

---

## vLLM & NVIDIA CUDA MIG/MPS (선택 GPU 추론) (`vllm-openai v0.7.3 (오프라인 서빙 오버레이)`)

- **분류 · 역할**: `시각 언어 모델(VLM) 추론 엔진` — 폐쇄망(HF_HUB_OFFLINE=1) OpenAI 호환 Qwen2.5-VL 서빙 및 GPU MIG/MPS 자원 분할 CLI
- **공식 문서 루트**: [https://docs.vllm.ai/en/latest/](https://docs.vllm.ai/en/latest/)
- **오픈소스 저장소 (고정 기준 `v0.35.0`)**: [https://github.com/vllm-project/vllm](https://github.com/vllm-project/vllm)

### 우리 저장소 사용 위치

| 파일 경로 | 적용 내용 |
| :--- | :--- |
| [`deploy/gpu/docker-compose.vllm.yml`](../../deploy/gpu/docker-compose.vllm.yml) | vllm/vllm-openai:v0.7.3 폐쇄망 Qwen2.5-VL-7B-Instruct GPU 서빙 오버레이 |
| [`deploy/gpu/configure_mig_mps.py`](../../deploy/gpu/configure_mig_mps.py) | nvidia-smi MIG 및 MPS 분할 명령 생성·적용 CLI |
| [`document-core/src/document_core/vlm/vllm_client.py`](../../document-core/src/document_core/vlm/vllm_client.py) | vLLM OpenAI 호환 API 호출 및 회로 차단기 보호 어댑터 |

### 공식 문서 세부 기술 절

| 세부 기술 · 개념 | 공식 문서 절 링크 | 동작 원리 및 적용 포인트 |
| :--- | :--- | :--- |
| **vLLM OpenAI 호환 서버 및 PagedAttention** | [바로가기](https://docs.vllm.ai/en/latest/serving/openai_compatible_server.html) | KV 캐시를 비연속 메모리 블록으로 페이징해 다중 문서 VLM 요청의 GPU 처리량 극대화 |

### 오픈소스 구현 원리 · 예시 추적

| 추적 대상 | 고정 퍼머링크 (태그 / 커밋 해시) | 원리 및 코드 포인트 |
| :--- | :--- | :--- |
| **vLLM OpenAI 호환 API 서버 진입점 (api_server.py)** | [소스 코드 보기](https://github.com/vllm-project/vllm/blob/v0.35.0/vllm/entrypoints/openai/api_server.py#L1-L31) | FastAPI 기반 OpenAI chat/completions 엔드포인트를 연속 배칭 엔진에 연결 |

---

## psutil · PyYAML · python-multipart (`psutil 7.2.2 · PyYAML 6.0.4 · python-multipart 0.0.34`)

- **분류 · 역할**: `자원 계측 · 포터블 마크다운 파싱 · 멀티파트 스트림` — 단계별 RSS 메모리 실측, .pmd.md YAML 머리말 안전 파싱(safe_load), 256KiB 청크 제한 PDF 멀티파트 수신
- **공식 문서 루트**: [https://psutil.readthedocs.io/en/latest/](https://psutil.readthedocs.io/en/latest/)
- **오픈소스 저장소 (고정 기준 `6cd3813ef66d6f71b7cad24f8d2a731b5a2ee50c`)**: [https://github.com/giampaolo/psutil](https://github.com/giampaolo/psutil)

### 우리 저장소 사용 위치

| 파일 경로 | 적용 내용 |
| :--- | :--- |
| [`document-core/src/document_core/pipeline/orchestrator.py`](../../document-core/src/document_core/pipeline/orchestrator.py) | psutil.Process().memory_info().rss 단계별 피크 메모리 계측 |
| [`document-core/src/document_core/pipeline/portable_markdown.py`](../../document-core/src/document_core/pipeline/portable_markdown.py) | yaml.safe_load()로 임의 코드 실행 없이 .pmd.md YAML 머리말 파싱 |
| [`gateway-fastapi/src/gateway_fastapi/routes/documents.py`](../../gateway-fastapi/src/gateway_fastapi/routes/documents.py) | python-multipart 기반 UploadFile + Form 256KiB 청크 업로드 상한 |

### 공식 문서 세부 기술 절

| 세부 기술 · 개념 | 공식 문서 절 링크 | 동작 원리 및 적용 포인트 |
| :--- | :--- | :--- |
| **psutil 프로세스 메모리 계측 (memory_info)** | [바로가기](https://psutil.readthedocs.io/en/latest/#psutil.Process.memory_info) | OS procfs/mach API를 크로스플랫폼 추상화해 워커 OOM 임계치 감시 지표 수집 |
| **PyYAML safe_load 보안 역직렬화** | [바로가기](https://pyyaml.org/wiki/PyYAMLDocumentation) | SafeLoader만 허용해 악성 YAML 태그를 통한 임의 Python 객체 생성 공격 차단 |

### 오픈소스 구현 원리 · 예시 추적

| 추적 대상 | 고정 퍼머링크 (태그 / 커밋 해시) | 원리 및 코드 포인트 |
| :--- | :--- | :--- |
| **psutil Process 클래스 (psutil/__init__.py)** | [소스 코드 보기](https://github.com/giampaolo/psutil/blob/6cd3813ef66d6f71b7cad24f8d2a731b5a2ee50c/psutil/__init__.py#L367-L397) | PID 재사용 감지(create_time)와 RSS/VMS 메모리 정보 조회를 캡슐화 |
| **PyYAML safe_load 진입점 (lib/yaml/__init__.py)** | [소스 코드 보기](https://github.com/yaml/pyyaml/blob/6.0.5/lib/yaml/__init__.py#L117-L142) | 표준 스칼라·시퀀스·매핑만 해석하는 SafeLoader에 입력 스트림을 고정 바인딩 |
| **python-multipart MultipartParser 상태 머신** | [소스 코드 보기](https://github.com/Kludex/python-multipart/blob/0.0.37/python_multipart/multipart.py#L1051-L1081) | 경계(boundary) 토큰을 스트리밍 상태로 분할 파싱해 대용량 PDF 업로드 메모리 폭주 방지 |

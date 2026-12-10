---
title: media-orchestrator
description: Python FastAPI 게이트웨이 <-> Protobuf/gRPC 계약 <-> Go 워커 간 폴리글랏 미디어 작업 오케스트레이션 초기 스켈레톤 저장소
authors: [coralstay]
license: AGPL-3.0-only
status: draft
created_date: '2026-12-08'
updated_date: '2026-12-10'
---

# media-orchestrator

외부 HTTP 요청 수락·검증 계층(`gateway-fastapi`, Python)과 CPU/I/O 집약 미디어 처리 워커(`worker-gin`, Go) 사이의 통신 경계를 단일 Protobuf 스키마(`proto/media.proto`)로 분리해 실험하기 위한 **초기 아키텍처 스켈레톤(Boilerplate) 저장소**입니다.

---

## 1. 설계 배경 (`Why · How · Verify · Limit`)

| 항목 | 내용 |
| :--- | :--- |
| **1. 왜 필요한가 (`Why`)** | 단일 웹 프로세스 안에서 요청 인가·상태 조회와 무거운 미디어 변환 워커를 함께 돌리면 이벤트 루프 블로킹과 장애 전파가 발생하며, 다언어(Python ↔ Go) 경계에서 비정형 JSON을 쓰면 스키마 불일치가 생깁니다. |
| **2. 어떻게 동작하는가 (`How`)** | `proto/media.proto`를 단일 인터페이스 계약(SSOT)으로 두고, `gateway-fastapi`가 외부 요청 검증·작업 위임을, `worker-gin`이 실제 작업 실행·상태 보고를 담당하도록 디렉터리와 컨테이너 토폴로지(`docker-compose.yml`)를 분리합니다. |
| **3. 무엇으로 확인하는가 (`Verify`)** | 현재는 토폴로지·계약 스켈레톤 단계이며, 추후 `buf`/`protoc` 코드 생성 무결성, 게이트웨이-워커 간 타임아웃·재시도 계약 테스트, `docker-compose` 종단간 통합 테스트로 검증합니다. |
| **4. 적용 경계 및 한계 (`Limit`)** | **초기 보일러플레이트 상태(`status: draft`)**: 현재 디렉터리 경계(`gateway-fastapi/`, `proto/media.proto`, `worker-gin/`, `docker-compose.yml`, `.gitlab-ci.yml`)만 잡혀 있으며 본체 애플리케이션 로직과 런타임 워커는 아직 구현 전입니다. |

---

## 2. 디렉터리 구조

```text
media-orchestrator/
├── proto/
│   └── media.proto         # Gateway <-> Worker 간 Protobuf v3 서비스·메시지 계약
├── gateway-fastapi/        # [스켈레톤] 외부 HTTP API 인가·검증 게이트웨이 (Python FastAPI 예정)
├── worker-gin/             # [스켈레톤] 미디어 처리 워커 노드 (Go 예정)
├── docker-compose.yml      # 로컬 멀티 서비스 컨테이너 구성 파일 (초기 자리표시자)
└── .gitlab-ci.yml          # CI 파이프라인 구성 파일 (초기 자리표시자)
```

## 라이선스

`AGPL-3.0-only` ([`LICENSE`](./LICENSE))

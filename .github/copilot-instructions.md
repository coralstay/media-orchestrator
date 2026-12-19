---
title: copilot-instructions
description: pdf-flow-server(구 media-orchestrator) 저장소의 GitHub Copilot 코드 리뷰 기준과 아키텍처·보안 경계 지침
authors: [coralstay]
license: AGPL-3.0-only
status: draft
created_date: '2026-12-14'
updated_date: '2026-12-19'
---

# GitHub Copilot 코드 리뷰 지침 (`pdf-flow-server`)

이 저장소는 문서 인공지능 처리 백엔드(`document-core`, `contracts`, `platform`, `gateway-fastapi`, `worker-document`, `frontend`, `deploy`)로 구성되어 있습니다. 코드 리뷰 시 아래 기준을 우선 적용합니다.

## 1. 아키텍처·계층 경계

- `document-core`는 웹 프레임워크(`FastAPI`), 메시지 큐(`Celery`, `RabbitMQ`), 데이터베이스(`SQLAlchemy`, `PostgreSQL`)에 의존하지 않는 순수 코어로 유지해야 합니다.
- 계약(`contracts`)의 `Pydantic v2` 모델, `Protocol Buffers` 정의, `OpenAPI` 스펙 간 불일치나 하위 호환성 파괴 여부를 확인합니다.
- `gateway-fastapi`의 요청 본문 크기 상한(`413`), `Idempotency-Key` 처리, 보안 응답 헤더 누락을 확인합니다.
- `worker-document`의 `acks_late`, `prefetch=1`, `Dead Letter Exchange` / `Dead Letter Queue` 라우팅, 지수 백오프 재시도, 하위 프로세스 격리 회귀를 확인합니다.

## 2. 보안·데이터 무결성·비용 가드

- 비밀 키·토큰·인증 정보 노출, `subprocess` 셸 주입, 경로 순회(`TarSlip` 포함 `repro_bundle` 처리), 안전하지 않은 역직렬화를 최우선(`High` 이상)으로 지적합니다.
- `PostgreSQL` / `Alembic` 마이그레이션의 파괴적 스키마 변경, 잠금 위험, 트랜잭션 경계 누락을 확인합니다.
- `deploy/gcp/` Terraform 구성의 월간 비용 상한(`$10 USD`) 및 `Cloud Run` 인스턴스 제한 회귀를 확인합니다.
- 신규·실험 기능이 프론트엔드 `FeatureGate` 숨김에만 의존하지 않고 백엔드 `enforce_feature()`로 서버 측 차단을 강제하는지, 그리고 정식 공개 완료된 임시 출시 플래그(`FeatureCategory.RELEASE`)가 방치되지 않았는지 점검합니다.

## 3. 리뷰 출력 원칙

- 한국어로 작성하고, 임의의 줄임말 대신 풀 네임(예: 풀 리퀘스트, 명령줄 인터페이스, 추상 구문 트리)을 사용합니다.
- 확인되지 않은 추측은 적지 말고, 반드시 **파일 경로·줄 번호(또는 변경 조각)·구체적 근거·재현 또는 검증 방법**을 함께 제시합니다.
- `docs/reviews/`, `docs/reports/`, `references/`, `*.bak` 경로는 리뷰 대상에서 제외합니다.

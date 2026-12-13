# ---
# title: document_worker
# description: 도큐먼트 처리 파이프라인 워커 패키지 루트
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-14'
# updated_date: '2026-12-14'
# ---
# [왜] A안(공용 게이트웨이 + 도메인별 분리)에 따라 도큐먼트 처리 전용 워커 경계를 독립 패키지로 분리한다.
# [동작] 입력·보안 검사(ingestion), 품질 계측(quality), 원자적 저장(shared) 하위 패키지를 제공한다.
# [확인] worker-document/tests/test_doctree_reused_modules.py 단위 테스트로 하위 모듈 동작을 확인한다.
# [한계] 비동기 작업 큐 소비자(Celery/Redis)와 문서 파싱 엔진 어댑터는 다음 단계에서 추가한다.
"""도큐먼트 처리 워커 패키지."""

# ---
# title: document_core_ingestion
# description: 문서 입력 단계의 PDF 프레이밍·위험 태그 바이트 감사·사전 검문(Preflight) 패키지
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-14'
# updated_date: '2026-12-14'
# ---
# [왜] 파싱 엔진 호출 전에 손상 파일·대용량 폭탄·악성 스크립트·심볼릭 링크 탈출을 0단계에서 차단한다.
# [동작] pdf_primitives, pdf_audit_models, pdf_byte_inspector, preflight 모듈을 제공한다.
# [확인] document-core/tests/test_document_core_pipeline.py 단위 테스트로 검증한다.
# [한계] 암호화된 PDF 복호화는 지원하지 않으며 정책에 따라 차단하거나 경고한다.
"""도큐먼트 입력 프레이밍·보안 감사·사전 검문 패키지."""

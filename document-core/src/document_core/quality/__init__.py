# ---
# title: document_core_quality
# description: 9대 자동 품질 검증(R1~R9)·어휘 보존율·코드/수식 구문·읽기 순서 지표 패키지
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-14'
# updated_date: '2026-12-14'
# ---
# [왜] 문서 처리 엔진 출력의 환각·누락·읽기 순서 붕괴·코드/수식 파손을 자동 판정해 품질 게이트와 실패 재현 근거로 제공한다.
# [동작] reading_order_metrics, code_syntax_validator, formula_validator, lexical_diff, verify_rules 모듈을 제공한다.
# [확인] document-core/tests 전체 테스트로 R1~R9 규칙과 경계 조건을 검증한다.
# [한계] 구문 검사는 외부 컴파일러 없이 추상 구문 트리·심볼 테이블·구분자 균형 규칙으로 판정한다.
"""도큐먼트 추출 품질 검증 엔진 패키지."""

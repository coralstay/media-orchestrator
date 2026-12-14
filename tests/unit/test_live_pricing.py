# ---
# title: test_live_pricing
# description: Google Cloud Billing Catalog 실시간 단가 파싱·무료 티어·문서당 한계 원가 계산(scripts/live_pricing.py) 단위 테스트
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-14'
# updated_date: '2026-12-14'
# ---
# [왜] 외부 Google Billing API에 의존하지 않고도 SKU 선택, nanos 정밀도 단가 변환, 무료 티어 차감,
#   문서 1건·1만 건당 단위 원가 계산의 정확성을 밀리초 단위로 보증한다.
# [동작] 모의 Google Cloud Billing Catalog JSON 픽스처로 extract_live_sku_quotes, compute_document_unit_economics,
#   format_pricing_report를 단언한다.
# [확인] make test-unit (.venv/bin/pytest -m unit) 실행으로 검증한다.
# [한계] 실제 Google Cloud API 인증 및 서울 리전 실시간 응답 연동은 `make pricing` 수동 실행으로 확인한다.
"""실시간 GCP 단가 파싱 및 문서당 단위 원가 시뮬레이터 단위 테스트."""
from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

import pytest

_ROOT = Path(__file__).resolve().parents[2]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))


def _sku(
    sku_id: str,
    description: str,
    regions: list[str],
    unit: str,
    tiers: list[tuple[float, int, int]],
) -> dict[str, Any]:
    return {
        "skuId": sku_id,
        "description": description,
        "serviceRegions": regions,
        "category": {"usageType": "OnDemand"},
        "pricingInfo": [
            {
                "pricingExpression": {
                    "usageUnitDescription": unit,
                    "tieredRates": [
                        {
                            "startUsageAmount": start,
                            "unitPrice": {"currencyCode": "USD", "units": str(units), "nanos": nanos},
                        }
                        for start, units, nanos in tiers
                    ],
                }
            }
        ],
    }


@pytest.mark.unit
def test_extract_live_sku_quotes_and_compute_unit_economics() -> None:
    from scripts.live_pricing import (
        UnitEconomicsInput,
        compute_document_unit_economics,
        extract_live_sku_quotes,
        format_pricing_report,
    )

    sample_catalog: dict[str, list[dict[str, Any]]] = {
        "cloud_run": [
            _sku("085C-A237-027A", "Services CPU Tier 2 (Request-based billing)", ["asia-northeast3"], "second", [(0, 0, 33_600)]),
            _sku("600C-3782-6708", "Services Memory Tier 2 (Request-based billing)", ["asia-northeast3"], "gibibyte second", [(0, 0, 3_500)]),
            _sku("2DA5-55D3-E679", "Requests", ["global"], "count", [(0, 0, 0), (2_000_000, 0, 400)]),
        ],
        "cloud_storage": [
            _sku("59CF-0E01-97FE", "Standard Storage Seoul", ["asia-northeast3"], "gibibyte month", [(0, 0, 23_000_000)]),
            _sku("4DBF-185F-A415", "Regional Standard Class A Operations", ["global"], "count", [(0, 0, 0), (5000, 0, 5_000)]),
            _sku("7870-010B-2763", "Regional Standard Class B Operations", ["global"], "count", [(0, 0, 0), (50000, 0, 400)]),
        ],
        "artifact_registry": [
            _sku("8502-299A-ABAF", "Artifact Registry Storage", ["global"], "gibibyte month", [(0, 0, 0), (0.5, 0, 100_000_000)]),
        ],
        "secret_manager": [
            _sku("7756-ADEF-84F4", "Secret version replica storage", ["asia-northeast3"], "month", [(0, 0, 0), (6, 0, 60_000_000)]),
            _sku("EBA7-264F-2D2C", "Secret access operations", ["asia-northeast3"], "count", [(0, 0, 0), (10000, 0, 3_000)]),
        ],
    }

    quotes = extract_live_sku_quotes(sample_catalog, region="asia-northeast3")
    assert len(quotes) == 9
    assert quotes["cloud_run_cpu_sec"].unit_price_usd == pytest.approx(0.0000336)
    assert quotes["cloud_run_requests"].free_tier_limit == 2_000_000.0
    assert quotes["gcs_standard_gib_month"].unit_price_usd == pytest.approx(0.023)
    assert quotes["artifact_registry_gib_month"].free_tier_limit == 0.5

    params = UnitEconomicsInput(
        monthly_documents=5000,
        avg_duration_seconds=1.2,
        avg_pdf_mb=2.0,
        artifact_images_gib=2.5,
        active_secret_versions=2,
        monthly_budget_usd=10.0,
    )
    report = compute_document_unit_economics(quotes, params)
    # Artifact Registry: (2.5 - 0.5) * 0.10 = $0.20, Secret Manager: 2 <= 6 무료($0.00)
    assert report.breakdown_usd["artifact_registry"] == pytest.approx(0.2)
    assert report.breakdown_usd["secret_manager"] == pytest.approx(0.0)
    assert 0.5 < report.monthly_total_usd < 2.0
    assert report.marginal_cost_per_document_usd > 0.0
    assert report.max_documents_within_budget > 40_000

    rendered = format_pricing_report(
        region="asia-northeast3",
        quotes=quotes,
        report=report,
        params=params,
        infracost_resources=[{"columns": {"resource": "google_storage_bucket.documents"}, "cost": "0.308"}],
    )
    assert "Google Cloud Billing Catalog 실시간 단가" in rendered
    assert "085C-A237-027A" in rendered
    assert "google_storage_bucket.documents" in rendered


@pytest.mark.unit
def test_keyword_fallback_excludes_cud_and_wrong_region() -> None:
    from scripts.live_pricing import extract_live_sku_quotes

    us_catalog: dict[str, list[dict[str, Any]]] = {
        "cloud_run": [
            # 선호 서울 SKU는 us-central1에 맞지 않으므로 건너뛰어야 함
            _sku("085C-A237-027A", "Services CPU Tier 2 (Request-based billing)", ["asia-northeast3"], "second", [(0, 0, 33_600)]),
            # 약정(CUD) SKU는 제외되어야 함
            _sku("FAKE-CUD-CPU", "Commitment Services CPU (Request-based)", ["us-central1"], "second", [(0, 0, 10_000)]),
            # 정상 OnDemand us-central1 SKU가 키워드 폴백으로 선택되어야 함
            _sku("REAL-US-CPU", "Services CPU (Request-based billing)", ["us-central1"], "second", [(0, 0, 24_000)]),
        ],
    }

    quotes = extract_live_sku_quotes(us_catalog, region="us-central1")
    assert "cloud_run_cpu_sec" in quotes
    assert quotes["cloud_run_cpu_sec"].sku_id == "REAL-US-CPU"
    assert quotes["cloud_run_cpu_sec"].region == "us-central1"
    assert quotes["cloud_run_cpu_sec"].unit_price_usd == pytest.approx(0.000024)


@pytest.mark.unit
def test_empty_quotes_and_zero_documents_guard() -> None:
    from scripts.live_pricing import UnitEconomicsInput, compute_document_unit_economics

    report = compute_document_unit_economics({}, UnitEconomicsInput(monthly_documents=0))
    assert report.monthly_total_usd == 0.0
    assert report.effective_cost_per_document_usd == 0.0
    assert report.marginal_cost_per_document_usd == 0.0
    assert report.max_documents_within_budget == 0


@pytest.mark.unit
def test_infracost_cache_ownership_rejects_foreign_repository() -> None:
    from scripts.live_pricing import is_matching_infracost_summary

    own_cache = {"project_details": [{"name": "gcp-document-backend", "path": "deploy/gcp", "monthly_cost": "0.78"}]}
    foreign_cache = {"project_details": [{"name": "settlebook-gcp-prod", "path": "infra/terraform", "monthly_cost": "98.67"}]}
    assert is_matching_infracost_summary(own_cache) is True
    assert is_matching_infracost_summary(foreign_cache) is False
    assert is_matching_infracost_summary({}) is False

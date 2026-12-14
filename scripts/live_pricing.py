#!/usr/bin/env python3
# ---
# title: live_pricing
# description: Google Cloud Billing Catalog API 실시간 리전 단가 조회 및 문서 1건·1만 건당 단위 원가(Unit Economics) 시뮬레이터 CLI
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-14'
# updated_date: '2026-12-14'
# ---
# [왜] Infracost 정적 추정은 월 총액 상한($10) 검증에 적합하지만, 실제 서울 리전(asia-northeast3) 최신 SKU 단가와
#   문서 처리량(건수·평균 처리 시간·파일 크기)별 단위 원가를 즉시 산출하려면 Google 공식 카탈로그 실시간 조회가 필요하다.
# [동작] Google Cloud Billing Catalog API(무료)에서 4개 서비스 9종 SKU 단가를 병렬 조회해 표·JSON과 문서당 원가 시뮬레이션을 출력한다.
# [확인] tests/unit/test_live_pricing.py 단위 테스트와 실제 `make pricing` 라이브 조회로 검증한다.
# [한계] 실시간 공식 정가(On-Demand) 기준이며 약정 할인(CUD)·부가세·실제 청구서 정산은 Google Cloud Billing 콘솔이 정본이다.
"""Google Cloud Billing Catalog 실시간 단가 조회 및 문서당 단위 원가 시뮬레이터 CLI."""
from __future__ import annotations

import argparse
import concurrent.futures
import json
import os
import shutil
import subprocess
import sys
import urllib.request
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Final

_UTC_TZ: Final[timezone] = timezone(timedelta(0))

__all__ = [
    "GCP_SERVICE_IDS",
    "SkuPriceQuote",
    "UnitEconomicsInput",
    "UnitEconomicsReport",
    "compute_document_unit_economics",
    "extract_live_sku_quotes",
    "format_pricing_report",
    "main",
]

GCP_SERVICE_IDS: Final[dict[str, str]] = {
    "cloud_run": "152E-C115-5142",
    "cloud_storage": "95FF-2EF5-5EA1",
    "artifact_registry": "149C-F9EC-3994",
    "secret_manager": "EE82-7A5E-871C",
}

_BILLING_API_BASE: Final[str] = "https://cloudbilling.googleapis.com/v1"


@dataclass(frozen=True)
class _SkuTarget:
    key: str
    service: str
    label: str
    preferred_sku_id: str
    required_keywords: tuple[str, ...]
    excluded_keywords: tuple[str, ...] = ("commitment", "cud", "min instance", "idle", "gpu", "nvidia")


_SKU_TARGETS: Final[tuple[_SkuTarget, ...]] = (
    _SkuTarget(
        key="cloud_run_cpu_sec",
        service="cloud_run",
        label="Cloud Run CPU (요청 기반)",
        preferred_sku_id="085C-A237-027A",
        required_keywords=("services cpu", "request-based"),
    ),
    _SkuTarget(
        key="cloud_run_mem_gib_sec",
        service="cloud_run",
        label="Cloud Run 메모리 (요청 기반)",
        preferred_sku_id="600C-3782-6708",
        required_keywords=("services memory", "request-based"),
    ),
    _SkuTarget(
        key="cloud_run_requests",
        service="cloud_run",
        label="Cloud Run 요청 수",
        preferred_sku_id="2DA5-55D3-E679",
        required_keywords=("requests",),
    ),
    _SkuTarget(
        key="gcs_standard_gib_month",
        service="cloud_storage",
        label="Cloud Storage Standard 저장",
        preferred_sku_id="59CF-0E01-97FE",
        required_keywords=("standard storage",),
        excluded_keywords=("autoclass", "dual-region", "multi-region", "nearline", "coldline", "archive", "hns"),
    ),
    _SkuTarget(
        key="gcs_class_a_ops",
        service="cloud_storage",
        label="Cloud Storage Class A (쓰기/목록)",
        preferred_sku_id="4DBF-185F-A415",
        required_keywords=("regional standard class a",),
        excluded_keywords=("autoclass", "hns", "tagging", "rapid", "reduced"),
    ),
    _SkuTarget(
        key="gcs_class_b_ops",
        service="cloud_storage",
        label="Cloud Storage Class B (읽기)",
        preferred_sku_id="7870-010B-2763",
        required_keywords=("regional standard class b",),
        excluded_keywords=("autoclass", "hns", "tagging", "rapid", "reduced"),
    ),
    _SkuTarget(
        key="artifact_registry_gib_month",
        service="artifact_registry",
        label="Artifact Registry 이미지 저장",
        preferred_sku_id="8502-299A-ABAF",
        required_keywords=("artifact registry storage",),
    ),
    _SkuTarget(
        key="secret_version_month",
        service="secret_manager",
        label="Secret Manager 활성 버전",
        preferred_sku_id="7756-ADEF-84F4",
        required_keywords=("secret version",),
    ),
    _SkuTarget(
        key="secret_access_ops",
        service="secret_manager",
        label="Secret Manager 조회 연산",
        preferred_sku_id="EBA7-264F-2D2C",
        required_keywords=("secret access",),
    ),
)


@dataclass(frozen=True)
class SkuPriceQuote:
    """단일 GCP SKU의 실시간 공식 정가 및 무료 티어 정보."""

    key: str
    service: str
    label: str
    sku_id: str
    description: str
    region: str
    usage_unit: str
    currency: str
    free_tier_limit: float
    unit_price_usd: float


@dataclass(frozen=True)
class UnitEconomicsInput:
    """문서 처리량·리소스 기준 월간 원가 및 문서당 단위 원가 시뮬레이션 입력."""

    monthly_documents: int = 5000
    avg_duration_seconds: float = 1.2
    avg_pdf_mb: float = 2.0
    vcpu: float = 1.0
    memory_gib: float = 1.0
    artifact_images_gib: float = 2.5
    active_secret_versions: int = 2
    monthly_budget_usd: float = 10.0


@dataclass(frozen=True)
class UnitEconomicsReport:
    """실시간 단가 기반 월간 총 추정액·문서 1건/1만 건 원가·예산 내 처리 한도."""

    monthly_total_usd: float
    effective_cost_per_document_usd: float
    marginal_cost_per_document_usd: float
    marginal_cost_per_10k_documents_usd: float
    max_documents_within_budget: int
    breakdown_usd: dict[str, float]


def _extract_tiered_price(sku: dict[str, Any]) -> tuple[str, str, float, float]:
    """SKU pricingExpression에서 사용 단위, 통화, 무료 티어 상한, 과금 단가를 추출한다."""
    pricing_list = sku.get("pricingInfo") or []
    expr = (pricing_list[0].get("pricingExpression") or {}) if pricing_list else {}
    usage_unit = str(expr.get("usageUnitDescription") or "unit")
    rates = expr.get("tieredRates") or []

    currency = "USD"
    free_tier_limit = 0.0
    paid_price = 0.0
    for tier in rates:
        unit_price = tier.get("unitPrice") or {}
        currency = str(unit_price.get("currencyCode") or currency)
        price_val = int(unit_price.get("units") or 0) + int(unit_price.get("nanos") or 0) / 1e9
        start_amount = float(tier.get("startUsageAmount") or 0.0)
        if price_val > 0.0:
            paid_price = price_val
            if start_amount > 0.0 and free_tier_limit == 0.0:
                free_tier_limit = start_amount
            break
    return usage_unit, currency, free_tier_limit, paid_price


def _sku_matches_region(sku: dict[str, Any], region: str) -> bool:
    regions = sku.get("serviceRegions") or []
    return region in regions or "global" in regions


def _select_sku_for_target(
    skus: list[dict[str, Any]],
    target: _SkuTarget,
    region: str,
) -> dict[str, Any] | None:
    """선호 SKU ID 일치 → OnDemand 리전·키워드 일치 순으로 가장 정확한 SKU를 선택한다."""
    for sku in skus:
        if sku.get("skuId") == target.preferred_sku_id and _sku_matches_region(sku, region):
            return sku

    for sku in skus:
        if not _sku_matches_region(sku, region):
            continue
        category = sku.get("category") or {}
        if category.get("usageType") != "OnDemand":
            continue
        desc = str(sku.get("description") or "").lower()
        if all(kw in desc for kw in target.required_keywords) and not any(
            ex in desc for ex in target.excluded_keywords
        ):
            return sku
    return None


def extract_live_sku_quotes(
    raw_skus_by_service: dict[str, list[dict[str, Any]]],
    *,
    region: str = "asia-northeast3",
) -> dict[str, SkuPriceQuote]:  # ---- 1
    """서비스별 원시 SKU 목록에서 핵심 9종 실시간 단가 견적 사전을 추출한다."""
    quotes: dict[str, SkuPriceQuote] = {}
    for target in _SKU_TARGETS:
        skus = raw_skus_by_service.get(target.service, [])
        matched = _select_sku_for_target(skus, target, region)
        if matched is None:
            continue
        usage_unit, currency, free_tier, unit_price = _extract_tiered_price(matched)
        matched_regions = matched.get("serviceRegions") or []
        effective_region = region if region in matched_regions else "global"
        quotes[target.key] = SkuPriceQuote(
            key=target.key,
            service=target.service,
            label=target.label,
            sku_id=str(matched.get("skuId") or ""),
            description=str(matched.get("description") or ""),
            region=effective_region,
            usage_unit=usage_unit,
            currency=currency,
            free_tier_limit=free_tier,
            unit_price_usd=unit_price,
        )
    return quotes


def _billable(usage: float, quote: SkuPriceQuote | None) -> float:
    if quote is None:
        return 0.0
    return max(0.0, usage - quote.free_tier_limit) * quote.unit_price_usd


def compute_document_unit_economics(  # ---- 2
    quotes: dict[str, SkuPriceQuote],
    params: UnitEconomicsInput,
) -> UnitEconomicsReport:
    """실시간 SKU 단가와 문서 작업 프로파일로 월간 비용과 문서당 한계 원가를 산출한다."""
    docs = max(1, params.monthly_documents)
    # 작업 1건당 요청 3회(제출 1 + 조회 1 + 산출물 다운로드 1), GCS 쓰기 5회(원본+4종), 읽기 2회 가정
    total_requests = docs * 3.0
    total_vcpu_secs = docs * params.avg_duration_seconds * params.vcpu
    total_gib_secs = docs * params.avg_duration_seconds * params.memory_gib
    # 원본 PDF + 산출물(~15%)을 90일 보존하는 정상 상태 월평균 저장량(GiB)
    avg_stored_gib = (docs * params.avg_pdf_mb * 1.15 * 3.0) / 1024.0
    class_a_ops = docs * 5.0
    class_b_ops = docs * 2.0
    secret_accesses = max(100.0, docs * 0.2)

    breakdown = {
        "cloud_run_cpu": _billable(total_vcpu_secs, quotes.get("cloud_run_cpu_sec")),
        "cloud_run_memory": _billable(total_gib_secs, quotes.get("cloud_run_mem_gib_sec")),
        "cloud_run_requests": _billable(total_requests, quotes.get("cloud_run_requests")),
        "cloud_storage_data": _billable(avg_stored_gib, quotes.get("gcs_standard_gib_month")),
        "cloud_storage_ops": (
            _billable(class_a_ops, quotes.get("gcs_class_a_ops"))
            + _billable(class_b_ops, quotes.get("gcs_class_b_ops"))
        ),
        "artifact_registry": _billable(params.artifact_images_gib, quotes.get("artifact_registry_gib_month")),
        "secret_manager": (
            _billable(float(params.active_secret_versions), quotes.get("secret_version_month"))
            + _billable(secret_accesses, quotes.get("secret_access_ops"))
        ),
    }
    monthly_total = sum(breakdown.values())

    # 무료 티어 소진 이후 문서 1건당 한계 변동 원가(Marginal Unit Cost)
    def _rate(key: str) -> float:
        q = quotes.get(key)
        return q.unit_price_usd if q is not None else 0.0

    marginal_per_doc = (
        params.avg_duration_seconds * params.vcpu * _rate("cloud_run_cpu_sec")
        + params.avg_duration_seconds * params.memory_gib * _rate("cloud_run_mem_gib_sec")
        + 3.0 * _rate("cloud_run_requests")
        + ((params.avg_pdf_mb * 1.15 * 3.0) / 1024.0) * _rate("gcs_standard_gib_month")
        + 5.0 * _rate("gcs_class_a_ops")
        + 2.0 * _rate("gcs_class_b_ops")
    )
    fixed_monthly = breakdown["artifact_registry"] + breakdown["secret_manager"]
    remaining_budget = max(0.0, params.monthly_budget_usd - fixed_monthly)
    max_docs = int(remaining_budget / marginal_per_doc) if marginal_per_doc > 0 else 0

    return UnitEconomicsReport(
        monthly_total_usd=round(monthly_total, 4),
        effective_cost_per_document_usd=round(monthly_total / docs, 6),
        marginal_cost_per_document_usd=round(marginal_per_doc, 6),
        marginal_cost_per_10k_documents_usd=round(marginal_per_doc * 10_000, 4),
        max_documents_within_budget=max_docs,
        breakdown_usd={k: round(v, 4) for k, v in breakdown.items()},
    )


def _get_gcloud_access_token() -> str:
    env_token = os.environ.get("GCP_ACCESS_TOKEN", "").strip()
    if env_token:
        return env_token
    gcloud_bin = shutil.which("gcloud")
    if not gcloud_bin:
        raise RuntimeError("gcloud CLI를 찾을 수 없습니다. GCP_ACCESS_TOKEN 환경변수를 설정하거나 gcloud를 설치하세요.")
    res = subprocess.run(  # noqa: S603
        [gcloud_bin, "auth", "print-access-token"],
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    )
    if res.returncode != 0 or not res.stdout.strip():
        raise RuntimeError(f"gcloud 액세스 토큰 발급 실패: {res.stderr.strip()}")
    return res.stdout.strip()


def _fetch_service_skus(service_id: str, *, token: str, quota_project: str) -> list[dict[str, Any]]:
    skus: list[dict[str, Any]] = []
    page_token = ""
    while True:
        query = "?pageSize=5000" + (f"&pageToken={page_token}" if page_token else "")
        url = f"{_BILLING_API_BASE}/services/{service_id}/skus{query}"
        if not url.startswith("https://"):
            raise ValueError("HTTPS URL만 허용됩니다.")
        req = urllib.request.Request(  # noqa: S310
            url,
            headers={
                "Authorization": f"Bearer {token}",
                "x-goog-user-project": quota_project,
            },
        )
        with urllib.request.urlopen(req, timeout=30) as resp:  # noqa: S310
            payload = json.loads(resp.read().decode("utf-8"))
        skus.extend(payload.get("skus") or [])
        page_token = str(payload.get("nextPageToken") or "")
        if not page_token:
            break
    return skus


def fetch_all_live_skus(*, project_id: str) -> dict[str, list[dict[str, Any]]]:
    """4개 핵심 GCP 서비스의 실시간 카탈로그 SKU를 병렬 조회한다."""
    token = _get_gcloud_access_token()
    results: dict[str, list[dict[str, Any]]] = {}
    with concurrent.futures.ThreadPoolExecutor(max_workers=len(GCP_SERVICE_IDS)) as pool:
        future_map = {
            pool.submit(_fetch_service_skus, svc_id, token=token, quota_project=project_id): svc_name
            for svc_name, svc_id in GCP_SERVICE_IDS.items()
        }
        for future in concurrent.futures.as_completed(future_map):
            svc_name = future_map[future]
            results[svc_name] = future.result()
    return results


EXPECTED_INFRACOST_PATHS = ("deploy/gcp",)
EXPECTED_INFRACOST_PROJECT_NAMES = ("gcp-document-backend",)


def is_matching_infracost_summary(
    summary_payload: dict[str, Any],
    *,
    expected_paths: tuple[str, ...] = EXPECTED_INFRACOST_PATHS,
    expected_names: tuple[str, ...] = EXPECTED_INFRACOST_PROJECT_NAMES,
) -> bool:
    """Infracost v2 inspect --json 메타데이터가 현재 저장소의 Terraform 프로젝트인지 검증한다."""
    details = summary_payload.get("project_details")
    if not isinstance(details, list) or not details:
        return False
    for item in details:
        if not isinstance(item, dict):
            continue
        path_val = str(item.get("path") or "").strip().strip("./")
        name_val = str(item.get("name") or "").strip()
        if path_val in expected_paths or name_val in expected_names:
            return True
    return False


def _try_load_infracost_resources(
    *,
    infracost_json_path: str | None = None,
    refresh: bool = False,
) -> list[dict[str, Any]]:
    if infracost_json_path:
        try:
            parsed = json.loads(Path(infracost_json_path).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return []
        return parsed if isinstance(parsed, list) else []

    repo_root = Path(__file__).resolve().parent.parent
    unified_bin = Path.home() / "githubs" / "bin" / "infracost"
    infracost_bin = str(unified_bin) if unified_bin.is_file() else shutil.which("infracost")
    if not infracost_bin:
        return []

    if refresh:
        subprocess.run(  # noqa: S603
            [infracost_bin, "scan", "--no-color"],
            cwd=str(repo_root),
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )

    # 타 저장소 전역 캐시 오염을 차단하기 위해 먼저 inspect --json의 project_details 소유를 검증한다.
    meta = subprocess.run(  # noqa: S603
        [infracost_bin, "inspect", "--json", "--no-color"],
        cwd=str(repo_root),
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    )
    if meta.returncode != 0 or not meta.stdout.strip():
        return []
    try:
        meta_payload = json.loads(meta.stdout)
    except ValueError:
        return []
    if not isinstance(meta_payload, dict) or not is_matching_infracost_summary(meta_payload):
        return []

    res = subprocess.run(  # noqa: S603
        [infracost_bin, "inspect", "--group-by", "resource", "--json", "--no-color"],
        cwd=str(repo_root),
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    )
    if res.returncode != 0 or not res.stdout.strip():
        return []
    try:
        parsed = json.loads(res.stdout)
    except ValueError:
        return []
    return parsed if isinstance(parsed, list) else []


def format_pricing_report(
    *,
    region: str,
    quotes: dict[str, SkuPriceQuote],
    report: UnitEconomicsReport,
    params: UnitEconomicsInput,
    infracost_resources: list[dict[str, Any]] | None = None,
) -> str:
    """실시간 단가표와 문서당 단위 원가 시뮬레이션 결과를 읽기 쉬운 마크다운 표로 직렬화한다."""
    now_iso = datetime.now(_UTC_TZ).strftime("%Y-%m-%d %H:%M UTC")
    lines = [
        f"## Google Cloud Billing Catalog 실시간 단가 ({region} · {now_iso})",
        "",
        "| 항목 | SKU ID | 리전 | 무료 티어 | 실시간 정가 (USD) | 단위 |",
        "| :--- | :--- | :--- | ---: | ---: | :--- |",
    ]
    for target in _SKU_TARGETS:
        q = quotes.get(target.key)
        if q is None:
            continue
        free_str = f"{q.free_tier_limit:,.1f}" if q.free_tier_limit > 0 else "-"
        lines.append(
            f"| {q.label} | `{q.sku_id}` | `{q.region}` | {free_str} | `${q.unit_price_usd:.8f}` | {q.usage_unit} |"
        )

    lines.extend(
        [
            "",
            f"## 문서 처리 단위 원가 시뮬레이션 (월 {params.monthly_documents:,}건 · 평균 {params.avg_duration_seconds}s · {params.avg_pdf_mb} MiB)",
            "",
            f"- **월간 총 추정 원가 (무료 티어 반영)**: **`${report.monthly_total_usd:.4f} USD/월`** (예산 상한 `${params.monthly_budget_usd:.2f}`)",
            f"- **실효 문서 1건당 원가**: `${report.effective_cost_per_document_usd:.6f} USD/건`",
            f"- **한계 문서 1건당 변동 원가 (무료 티어 소진 후)**: `${report.marginal_cost_per_document_usd:.6f} USD/건`",
            f"- **문서 10,000건당 한계 변동 원가**: **`${report.marginal_cost_per_10k_documents_usd:.4f} USD`**",
            f"- **월 `${params.monthly_budget_usd:.0f}` 예산 내 처리 가능 최대 문서 수 (한계 원가 기준)**: 약 **`{report.max_documents_within_budget:,}건/월`**",
            "",
            "### 세부 비용 분해 (USD/월)",
        ]
    )
    lines.extend(f"- `{item}`: `${cost:.4f}`" for item, cost in report.breakdown_usd.items())

    if infracost_resources:
        costed = [r for r in infracost_resources if float(r.get("cost") or 0.0) > 0.0]
        if costed:
            lines.extend(["", "### Infracost 정적 리소스별 과금 참고 (USD/월)"])
            lines.extend(
                f"- `{(r.get('columns') or {}).get('resource', 'unknown')}`: `${float(r.get('cost') or 0.0):.4f}`"
                for r in costed
            )
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Google Cloud Billing Catalog 실시간 단가 및 문서당 원가 조회 CLI")
    parser.add_argument("--project", default=os.environ.get("GCP_PROJECT_ID", "media-orchestrator-coralstay"))
    parser.add_argument("--region", default="asia-northeast3", help="GCP 리전 (기본: asia-northeast3 서울)")
    parser.add_argument("--docs", type=int, default=5000, help="월간 시뮬레이션 문서 건수")
    parser.add_argument("--avg-seconds", type=float, default=1.2, help="문서 1건당 평균 Cloud Run 처리 시간(초)")
    parser.add_argument("--avg-pdf-mb", type=float, default=2.0, help="문서 1건당 평균 PDF 크기(MiB)")
    parser.add_argument("--budget-usd", type=float, default=10.0, help="월간 예산 상한(USD)")
    parser.add_argument("--include-infracost", action="store_true", help="로컬 Infracost 캐시 리소스 분해 함께 표시")
    parser.add_argument("--infracost-json", default=None, help="명시적 Infracost 리소스 분해 JSON 파일 경로")
    parser.add_argument("--refresh-infracost", action="store_true", help="조회 전 현재 저장소에서 infracost scan을 선행 실행")
    parser.add_argument("--json", action="store_true", dest="as_json", help="기계 판독용 JSON 출력")
    args = parser.parse_args(argv)

    raw_skus = fetch_all_live_skus(project_id=args.project)
    quotes = extract_live_sku_quotes(raw_skus, region=args.region)
    if not quotes:
        print("실시간 단가를 1건도 조회하지 못했습니다.", file=sys.stderr)
        return 1

    params = UnitEconomicsInput(
        monthly_documents=args.docs,
        avg_duration_seconds=args.avg_seconds,
        avg_pdf_mb=args.avg_pdf_mb,
        monthly_budget_usd=args.budget_usd,
    )
    report = compute_document_unit_economics(quotes, params)
    infracost_rows = (
        _try_load_infracost_resources(
            infracost_json_path=args.infracost_json,
            refresh=args.refresh_infracost,
        )
        if (args.include_infracost or args.infracost_json)
        else []
    )

    if args.as_json:
        out = {
            "region": args.region,
            "fetched_at_utc": datetime.now(_UTC_TZ).isoformat(),
            "quotes": {k: asdict(v) for k, v in quotes.items()},
            "simulation_input": asdict(params),
            "unit_economics": asdict(report),
            "infracost_resources": infracost_rows,
        }
        print(json.dumps(out, ensure_ascii=False, indent=2))
    else:
        print(
            format_pricing_report(
                region=args.region,
                quotes=quotes,
                report=report,
                params=params,
                infracost_resources=infracost_rows,
            )
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())


# ======== 노트 ========
# 1 순수 함수형 코어(extract_live_sku_quotes)
#   설명: 외부 HTTP 호출 없이 Google Cloud Billing Catalog JSON 응답만으로 9종 SKU 단가와 무료 티어를 결정론적 추출한다.
# 2 문서 처리 단위 원가(Unit Economics)
#   설명: 월 무료 티어 반영 실효 원가와 무료 티어 소진 후 한계 변동 원가(1건·1만 건)를 분리 산출해 대규모 트래픽 견적을 지원한다.

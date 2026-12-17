#!/usr/bin/env python3
# ---
# title: check_deploy_status
# description: 실제 Google Cloud 라이브 서버리스 배포 상태(Cloud Run·Cloud Storage)와 Infracost 사각지대 고아 과금 자원(GKE·Cloud SQL·고정 IP·포워딩 규칙·VPC 커넥터·1분 스케줄러)을 원클릭 검증하는 CLI
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-17'
# updated_date: '2026-12-17'
# ---
# [왜] Infracost는 저장소 Terraform 코드만 정적 분석하므로, 실제 Google Cloud 계정에 삭제되지 않고 남은
#   Google Kubernetes Engine 클러스터·Cloud SQL·외부 고정 주소·로드밸런서·고빈도 스케줄러 같은 고아 과금 자원과
#   Cloud Run 리비전·Zero Trust 관리자 격리(/metrics 401/403)를 한 번에 감시할 실행 도구가 필요하다.
# [동작] 읽기 전용 gcloud JSON 조회와 비파괴 HTTPS 프로브로 Cloud Run 게이트웨이(min=0·max<=1·cpu-throttling·ingress),
#   Cloud Storage 산출물 버킷, 고아 과금 자원 6종, 라이브 엔드포인트 4종을 수집한 뒤
#   순수 판정 함수로 PASS/WARN/FAIL과 추정 누수 비용을 계산해 마크다운 표 또는 --json으로 출력한다.
# [확인] tests/unit/test_check_deploy_status.py 단위 테스트 및 media-orchestrator-coralstay 라이브 실행으로 검증한다.
# [한계] 실제 월말 청구서 정산(부가세·크레딧 잔액)은 Google Cloud Billing 콘솔·예산 경보에 위임하며,
#   라이브 조회에는 로컬 gcloud 읽기 인증이 필요하다.
"""media-orchestrator 실시간 Google Cloud 서버리스 배포 상태 및 고아 과금 자원 점검 CLI."""
from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.request
from datetime import UTC, datetime
from typing import Any

DEFAULT_PROJECT_ID = "media-orchestrator-coralstay"
DEFAULT_REGION = "asia-northeast3"
DEFAULT_SERVICE_NAME = "media-orchestrator-gateway"
DEFAULT_GATEWAY_URL = "https://media-orchestrator-gateway-hh4g3hs3ka-du.a.run.app"
DEFAULT_DOCS_BUCKET = "media-orchestrator-coralstay-media-orchestrator-docs"
MAX_ALLOWED_INSTANCES = 1
HTTP_TIMEOUT_SECONDS = 45


# ---------------------------------------------------------------------------
# Functional Core: 순수 상태·고아 과금 자원 판정 및 마크다운 렌더링
# ---------------------------------------------------------------------------


def _extract_cloud_run_summary(raw_service: dict[str, Any]) -> dict[str, Any]:
    meta = raw_service.get("metadata") or {}
    meta_ann = meta.get("annotations") or {}
    spec_tpl = (raw_service.get("spec") or {}).get("template") or {}
    tpl_ann = (spec_tpl.get("metadata") or {}).get("annotations") or {}
    status = raw_service.get("status") or {}
    conditions = status.get("conditions") or []
    ready_cond: dict[str, Any] = next((c for c in conditions if c.get("type") == "Ready"), {})

    min_scale = int(str(tpl_ann.get("autoscaling.knative.dev/minScale") or "0"))
    max_scale = int(str(tpl_ann.get("autoscaling.knative.dev/maxScale") or "0"))
    cpu_throttling = str(tpl_ann.get("run.googleapis.com/cpu-throttling") or "true").lower() == "true"
    ingress = str(meta_ann.get("run.googleapis.com/ingress") or "unknown")
    ready = str(ready_cond.get("status") or "False") == "True"

    return {
        "name": str(meta.get("name") or "unknown"),
        "url": str(status.get("url") or ""),
        "ready": ready,
        "latest_revision": str(status.get("latestReadyRevisionName") or ""),
        "ingress": ingress,
        "min_instances": min_scale,
        "max_instances": max_scale,
        "cpu_throttling": cpu_throttling,
    }


def _evaluate_gateway_and_buckets(
    services: list[dict[str, Any]],
    buckets: list[dict[str, Any]],
    *,
    target_service: str,
    expected_bucket: str,
) -> list[str]:
    failures: list[str] = []
    by_name = {svc["name"]: svc for svc in services}
    gw = by_name.get(target_service)
    if gw is None:
        failures.append(f"필수 Cloud Run 서비스 누락: {target_service}")
    else:
        if not gw["ready"]:
            failures.append(f"Cloud Run 서비스 비정상(Ready!=True): {target_service}")
        if gw["min_instances"] > 0:
            failures.append(f"Cloud Run 유휴 과금 위험(min_instances={gw['min_instances']} > 0): {target_service}")
        if gw["max_instances"] > MAX_ALLOWED_INSTANCES:
            failures.append(
                f"Cloud Run 월 $10 상한 초과 위험(max_instances={gw['max_instances']} > {MAX_ALLOWED_INSTANCES}): {target_service}"
            )
        if not gw["cpu_throttling"]:
            failures.append(f"Cloud Run 상시 CPU 과금 위험(cpu_throttling=false): {target_service}")
        if gw["ingress"] != "all":
            failures.append(f"Cloud Run 공개 인그레스 불일치({target_service}: 실제={gw['ingress']}, 기대=all)")

    if not any(b["name"] == expected_bucket for b in buckets):
        failures.append(f"필수 Cloud Storage 산출물 버킷 누락: {expected_bucket}")
    return failures


def _evaluate_orphans(snapshot: dict[str, Any]) -> tuple[dict[str, Any], float, list[str], list[str]]:
    gke_clusters = [
        {"name": str(c.get("name") or "unknown"), "status": str(c.get("status") or "UNKNOWN")}
        for c in (snapshot.get("gke_clusters") or [])
    ]
    cloud_sql_instances = [
        {"name": str(d.get("name") or "unknown"), "state": str(d.get("state") or "UNKNOWN")}
        for d in (snapshot.get("cloud_sql_instances") or [])
    ]
    external_ips = [
        {"name": str(a.get("name") or "unknown"), "address": str(a.get("address") or ""), "status": str(a.get("status") or "")}
        for a in (snapshot.get("external_ips") or [])
    ]
    forwarding_rules = [str(f.get("name") or "unknown") for f in (snapshot.get("forwarding_rules") or [])]
    vpc_connectors = [str(v.get("name") or "unknown") for v in (snapshot.get("vpc_connectors") or [])]
    high_freq_schedulers = [
        {"name": str(j.get("name") or "").rsplit("/", 1)[-1], "schedule": str(j.get("schedule") or "")}
        for j in (snapshot.get("scheduler_jobs") or [])
        if str(j.get("state") or "").upper() == "ENABLED" and str(j.get("schedule") or "").strip() == "* * * * *"
    ]

    failures: list[str] = []
    warnings: list[str] = []
    estimated_leak_usd = 0.0
    if gke_clusters:
        estimated_leak_usd += 122.91 * len(gke_clusters)
        desc = ", ".join(f"{c['name']}({c['status']})" for c in gke_clusters)
        failures.append(f"고아 Google Kubernetes Engine 클러스터 잔존({len(gke_clusters)}건: {desc}, 추정 +$122.91/월)")
    if cloud_sql_instances:
        estimated_leak_usd += 15.00 * len(cloud_sql_instances)
        desc = ", ".join(f"{d['name']}({d['state']})" for d in cloud_sql_instances)
        failures.append(f"서버리스 경계 위반 Cloud SQL 인스턴스 잔존({len(cloud_sql_instances)}건: {desc}, 추정 +$15.00/월)")
    if external_ips:
        estimated_leak_usd += 10.95 * len(external_ips)
        desc = ", ".join(f"{a['name']}({a['address']})" for a in external_ips)
        failures.append(f"고아 외부 고정 IP 주소 잔존({len(external_ips)}건: {desc}, 추정 +$10.95/월)")
    if forwarding_rules:
        estimated_leak_usd += 18.00 * len(forwarding_rules)
        failures.append(f"고아 로드밸런서 포워딩 규칙 잔존({len(forwarding_rules)}건: {', '.join(forwarding_rules)}, 추정 +$18.00/월)")
    if vpc_connectors:
        estimated_leak_usd += 15.00 * len(vpc_connectors)
        failures.append(f"유료 Serverless VPC Connector 잔존({len(vpc_connectors)}건: {', '.join(vpc_connectors)}, 추정 +$15.00/월)")
    if high_freq_schedulers:
        names = ", ".join(j["name"] for j in high_freq_schedulers)
        warnings.append(f"매분(* * * * *) 실행 중인 Cloud Scheduler 감지({names}) — Cloud Run 유휴 절전을 방해합니다.")

    orphan_checks = {
        "gke_clusters": gke_clusters,
        "cloud_sql_instances": cloud_sql_instances,
        "external_ips": external_ips,
        "forwarding_rules": forwarding_rules,
        "vpc_connectors": vpc_connectors,
        "high_freq_schedulers": high_freq_schedulers,
    }
    return orphan_checks, round(estimated_leak_usd, 2), failures, warnings


def evaluate_deploy_status(snapshot: dict[str, Any]) -> dict[str, Any]:
    """수집된 라이브 GCP 스냅샷을 평가해 FAIL/WARN/PASS 판정과 누수 비용 추정을 반환한다."""
    services = [_extract_cloud_run_summary(item) for item in (snapshot.get("cloud_run_services") or [])]
    buckets = [
        {
            "name": str(b.get("name") or "unknown"),
            "location": str(b.get("location") or ""),
            "storage_class": str(b.get("default_storage_class") or b.get("storage_class") or b.get("storageClass") or ""),
        }
        for b in (snapshot.get("storage_buckets") or [])
    ]
    failures = _evaluate_gateway_and_buckets(
        services,
        buckets,
        target_service=str(snapshot.get("service_name") or DEFAULT_SERVICE_NAME),
        expected_bucket=str(snapshot.get("docs_bucket") or DEFAULT_DOCS_BUCKET),
    )
    orphan_checks, estimated_leak_usd, orphan_failures, warnings = _evaluate_orphans(snapshot)
    failures.extend(orphan_failures)

    probes = list(snapshot.get("http_probes") or [])
    failures.extend(
        f"라이브 HTTP 프로브 실패({probe.get('name')}: HTTP {probe.get('status_code')}, 기대={probe.get('expected_statuses')})"
        for probe in probes
        if not probe.get("ok")
    )

    overall = "FAIL" if failures else ("WARN" if warnings else "PASS")
    return {
        "checked_at_utc": str(snapshot.get("checked_at_utc") or datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")),
        "project_id": str(snapshot.get("project_id") or DEFAULT_PROJECT_ID),
        "region": str(snapshot.get("region") or DEFAULT_REGION),
        "overall_status": overall,
        "estimated_orphan_leak_usd_per_month": estimated_leak_usd,
        "baseline_serverless_gross_usd_per_month": 1.30,
        "cloud_run_services": services,
        "storage_buckets": buckets,
        "orphan_checks": orphan_checks,
        "http_probes": probes,
        "failures": failures,
        "warnings": warnings,
    }


def render_markdown(report: dict[str, Any]) -> str:
    """판정 결과를 사람이 바로 읽는 마크다운 요약표로 렌더링한다."""
    orph = report["orphan_checks"]
    leak = report["estimated_orphan_leak_usd_per_month"]
    base = report["baseline_serverless_gross_usd_per_month"]
    lines = [
        f"# media-orchestrator 라이브 배포 및 고아 과금 자원 점검 ({report['project_id']} · {report['region']})",
        f"- 점검 시각 (UTC): `{report['checked_at_utc']}`",
        f"- 종합 판정: **`{report['overall_status']}`** | 기준 서버리스 월 정가: `~${base:.2f} USD/월` (월 상한 `$10.00`) | 고아 자원 추정 누수: **`${leak:.2f} USD/월`**",
        "",
        "## 1. Cloud Run 서비스 상태 (스케일-투-제로 · $10 물리 상한)",
        "| 서비스 | 상태 | 인그레스 | 최소/최대 인스턴스 | 유휴 CPU 절전 | 최신 리비전 | 공개 주소 |",
        "| :--- | :---: | :---: | :---: | :---: | :--- | :--- |",
    ]
    for svc in report["cloud_run_services"]:
        ready_str = "READY" if svc["ready"] else "NOT_READY"
        idle_str = "ON" if svc["cpu_throttling"] else "OFF"
        lines.append(
            f"| `{svc['name']}` | `{ready_str}` | `{svc['ingress']}` | "
            f"`{svc['min_instances']} / {svc['max_instances']}` | `{idle_str}` | `{svc['latest_revision']}` | {svc['url']} |"
        )

    lines.extend(
        [
            "",
            "## 2. Cloud Storage 산출물·상태 버킷",
            "| 버킷 | 리전 | 스토리지 클래스 |",
            "| :--- | :---: | :---: |",
        ]
    )
    lines.extend(f"| `{b['name']}` | `{b['location']}` | `{b['storage_class']}` |" for b in report["storage_buckets"])

    lines.extend(
        [
            "",
            "## 3. 고아 과금 자원 점검 (Infracost 사각지대 감시)",
            "| 점검 항목 | 잔존 수량 | 판정 | 비고 |",
            "| :--- | ---: | :---: | :--- |",
            f"| Google Kubernetes Engine 클러스터 | `{len(orph['gke_clusters'])}` | `{'PASS' if not orph['gke_clusters'] else 'FAIL'}` | 상시 클러스터 잔존 시 약 `$122.91/월` 누수 |",
            f"| Cloud SQL 인스턴스 | `{len(orph['cloud_sql_instances'])}` | `{'PASS' if not orph['cloud_sql_instances'] else 'FAIL'}` | managed 모드는 SQLite+GCS 경계(잔존 시 약 `$15+/월`) |",
            f"| 외부 고정 IP 주소 | `{len(orph['external_ips'])}` | `{'PASS' if not orph['external_ips'] else 'FAIL'}` | 잔존 시 약 `$10.95/월` 누수 |",
            f"| 로드밸런서 포워딩 규칙 | `{len(orph['forwarding_rules'])}` | `{'PASS' if not orph['forwarding_rules'] else 'FAIL'}` | 잔존 시 약 `$18+/월` 누수 |",
            f"| Serverless VPC Access Connector | `{len(orph['vpc_connectors'])}` | `{'PASS' if not orph['vpc_connectors'] else 'FAIL'}` | 유료 커넥터 미사용 |",
            f"| 매분(`* * * * *`) 활성 Cloud Scheduler | `{len(orph['high_freq_schedulers'])}` | `{'PASS' if not orph['high_freq_schedulers'] else 'WARN'}` | 유휴 Cloud Run 강제 기상 방지 |",
        ]
    )

    if report["http_probes"]:
        lines.extend(
            [
                "",
                "## 4. 라이브 HTTPS 엔드포인트 및 Zero Trust 격리 프로브",
                "| 대상 | HTTP 상태 | 기대 코드 | 지연(ms) | 판정 |",
                "| :--- | ---: | :---: | ---: | :---: |",
            ]
        )
        for p in report["http_probes"]:
            exp = "/".join(str(c) for c in p["expected_statuses"])
            lines.append(
                f"| `{p['name']}` | `{p['status_code']}` | `{exp}` | `{p['latency_ms']}` | `{'PASS' if p['ok'] else 'FAIL'}` |"
            )

    if report["failures"]:
        lines.extend(["", "### 차단 항목 (FAIL)"])
        lines.extend(f"- {item}" for item in report["failures"])
    if report["warnings"]:
        lines.extend(["", "### 경고 항목 (WARN)"])
        lines.extend(f"- {item}" for item in report["warnings"])

    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------------------
# Imperative Shell: 읽기 전용 gcloud JSON 수집 및 HTTPS 프로브
# ---------------------------------------------------------------------------


def _run_gcloud_json(args: list[str], *, allow_api_disabled: bool = False) -> list[dict[str, Any]]:
    gcloud_bin = shutil.which("gcloud")
    if not gcloud_bin:
        raise RuntimeError("gcloud CLI를 찾을 수 없습니다.")
    try:
        proc = subprocess.run(  # noqa: S603
            [gcloud_bin, *args, "--quiet", "--format=json"],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=45,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError(f"gcloud {' '.join(args)} 시간 초과(45초)") from exc
    if proc.returncode != 0:
        stderr = proc.stderr.strip()
        disabled_markers = (
            "not enabled",
            "has not been used",
            "SERVICE_DISABLED",
            "NOT_FOUND",
            "PERMISSION_DENIED",
        )
        if allow_api_disabled and any(marker in stderr for marker in disabled_markers):
            return []
        raise RuntimeError(f"gcloud {' '.join(args)} 실패: {stderr}")
    raw = proc.stdout.strip()
    if not raw:
        return []
    parsed = json.loads(raw)
    return parsed if isinstance(parsed, list) else []


def _probe_http(name: str, url: str, expected_statuses: tuple[int, ...]) -> dict[str, Any]:
    if not url.startswith("https://"):
        raise ValueError(f"HTTPS 주소만 허용됩니다: {url}")
    start = time.perf_counter()
    req = urllib.request.Request(url, headers={"User-Agent": "media-orchestrator-deploy-status/1.0"})  # noqa: S310
    status = 0
    error = ""
    try:
        with urllib.request.urlopen(req, timeout=HTTP_TIMEOUT_SECONDS) as resp:  # noqa: S310
            status = int(resp.status)
    except urllib.error.HTTPError as exc:
        status = int(exc.code)
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        error = str(exc)
    latency_ms = round((time.perf_counter() - start) * 1000.0, 1)
    result: dict[str, Any] = {
        "name": name,
        "url": url,
        "status_code": status,
        "expected_statuses": list(expected_statuses),
        "latency_ms": latency_ms,
        "ok": status in expected_statuses,
    }
    if error:
        result["error"] = error
    return result


def collect_live_snapshot(
    *,
    project_id: str,
    region: str,
    service_name: str,
    gateway_url: str,
    docs_bucket: str,
    skip_http: bool = False,
) -> dict[str, Any]:
    """Google Cloud 프로젝트의 실제 라이브 자원 및 HTTP 응답 스냅샷을 수집한다."""
    services = _run_gcloud_json(["run", "services", "list", f"--project={project_id}", f"--region={region}"])
    buckets = _run_gcloud_json(["storage", "buckets", "list", f"--project={project_id}"], allow_api_disabled=True)
    gke_clusters = _run_gcloud_json(["container", "clusters", "list", f"--project={project_id}"], allow_api_disabled=True)
    sql_instances = _run_gcloud_json(["sql", "instances", "list", f"--project={project_id}"], allow_api_disabled=True)
    external_ips = _run_gcloud_json(
        ["compute", "addresses", "list", f"--project={project_id}", "--filter=addressType=EXTERNAL"],
        allow_api_disabled=True,
    )
    forwarding_rules = _run_gcloud_json(
        ["compute", "forwarding-rules", "list", f"--project={project_id}"],
        allow_api_disabled=True,
    )
    vpc_connectors = _run_gcloud_json(
        ["compute", "networks", "vpc-access", "connectors", "list", f"--project={project_id}", f"--region={region}"],
        allow_api_disabled=True,
    )
    scheduler_jobs = _run_gcloud_json(
        ["scheduler", "jobs", "list", f"--project={project_id}", f"--location={region}"],
        allow_api_disabled=True,
    )

    probes: list[dict[str, Any]] = []
    if not skip_http:
        by_name = {(s.get("metadata") or {}).get("name"): (s.get("status") or {}).get("url", "") for s in services}
        resolved_gw = str(by_name.get(service_name) or gateway_url).rstrip("/")
        if resolved_gw:
            probes.append(_probe_http("web_root", f"{resolved_gw}/", (200,)))
            probes.append(_probe_http("health", f"{resolved_gw}/v1/health", (200,)))
            probes.append(_probe_http("readyz", f"{resolved_gw}/readyz", (200,)))
            probes.append(_probe_http("metrics_admin_protected", f"{resolved_gw}/metrics", (401, 403)))

    return {
        "checked_at_utc": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "project_id": project_id,
        "region": region,
        "service_name": service_name,
        "docs_bucket": docs_bucket,
        "cloud_run_services": services,
        "storage_buckets": buckets,
        "gke_clusters": gke_clusters,
        "cloud_sql_instances": sql_instances,
        "external_ips": external_ips,
        "forwarding_rules": forwarding_rules,
        "vpc_connectors": vpc_connectors,
        "scheduler_jobs": scheduler_jobs,
        "http_probes": probes,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="media-orchestrator 실시간 Google Cloud 서버리스 배포 상태 및 고아 과금 자원 점검 도구"
    )
    parser.add_argument("--project", default=DEFAULT_PROJECT_ID, help="Google Cloud 프로젝트 ID")
    parser.add_argument("--region", default=DEFAULT_REGION, help="Google Cloud 리전")
    parser.add_argument("--service", default=DEFAULT_SERVICE_NAME, help="Cloud Run 서비스 이름")
    parser.add_argument("--gateway-url", default=DEFAULT_GATEWAY_URL, help="Cloud Run 공개 기본 주소")
    parser.add_argument("--docs-bucket", default=DEFAULT_DOCS_BUCKET, help="필수 Cloud Storage 산출물 버킷 이름")
    parser.add_argument("--skip-http", action="store_true", help="라이브 HTTPS 프로브 건너뛰기")
    parser.add_argument("--json", action="store_true", help="JSON 형식으로 출력")
    args = parser.parse_args(argv)

    try:
        snapshot = collect_live_snapshot(
            project_id=args.project,
            region=args.region,
            service_name=args.service,
            gateway_url=args.gateway_url,
            docs_bucket=args.docs_bucket,
            skip_http=args.skip_http,
        )
    except RuntimeError as exc:
        print(f"[DEPLOY STATUS ERROR] {exc}", file=sys.stderr)
        return 2

    report = evaluate_deploy_status(snapshot)
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print(render_markdown(report), end="")
    return 0 if report["overall_status"] != "FAIL" else 1


if __name__ == "__main__":
    raise SystemExit(main())

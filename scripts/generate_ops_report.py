#!/usr/bin/env python3
# ---
# title: generate_ops_report
# description: 라이브 가용성·전송 계층 보안(TLS) 만료·실시간 단가·의존성 공급망·주간 운영 활동을 기계 수집해 docs/ops-reports/ 원시 JSON·SHA-256·마크다운으로 기록·검증하는 스크립트
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-14'
# updated_date: '2026-12-19'
# ---
# [왜] 코드·빌드 검증(docs/reports/)만으로는 실운영 중인 Cloud Run 서비스의 가용성, TLS 인증서 만료 임박, 서울 리전 실시간 단가 변동, 의존성 취약점, 미병합 주간 풀 리퀘스트 적체를 추적할 수 없으므로 매주 기계 실측 운영 리포트를 파일로 남긴다.
# [동작] 라이브 HTTP/TLS 프로브, scripts/live_pricing.py --json, 프론트엔드·백엔드 의존성 공급망, 주간 Git·GitHub 활동 4종 원시 JSON을 docs/ops-reports/raw/에 저장하고 SHA-256 해시와 1:1 대조되는 OPS_REPORT.md를 생성·검증한다.
# [확인] tests/unit/test_ops_report.py 단위 테스트, python3 scripts/generate_ops_report.py --check, ruff check, actionlint, source-header lint로 검증한다.
# [한계] 실시간 분 단위 알림과 실제 청구서 정산(부가세·변동 트래픽)은 Google Cloud Monitoring·Billing 콘솔이 정본이며, 오프라인 환경에서는 --preserve-missing으로 기존 검증된 원시 스냅샷을 보존한다.
"""pdf-flow-server(구 media-orchestrator) 주간 서비스 운영 기계 리포트 생성·무결성 검증 CLI."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import socket
import ssl
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_LICENSE = "AGPL-3.0-only"
DEFAULT_REPOSITORY = "coralstay/pdf-flow-server"
DEFAULT_SERVICE_URL = "https://media-orchestrator-gateway-hh4g3hs3ka-du.a.run.app"
GENERATOR_PROGRAM_PATH = "scripts/generate_ops_report.py"
GENERATOR_WORKFLOW_PATH = ".github/workflows/weekly-ops-report.yml"
GENERATOR_COMMAND = "python3 scripts/generate_ops_report.py --preserve-missing"
VERIFY_COMMAND = "python3 scripts/generate_ops_report.py --check"
CHECK_COLLECTOR_PROGRAMS: dict[str, str] = {
    "live_probe": "scripts/generate_ops_report.py (Python urllib.request + ssl)",
    "live_pricing": "scripts/live_pricing.py (Google Cloud Billing Catalog API)",
    "supply_chain": "scripts/generate_ops_report.py + npm audit --json",
    "ops_activity": "scripts/generate_ops_report.py + git + GitHub REST API",
}
TLS_WARN_DAYS = 14
REQUEST_TIMEOUT_SECONDS = 45
EXPECTED_DEPENDABOT_ECOSYSTEMS = 5
EXPECTED_SECURITY_HEADERS: tuple[str, ...] = (
    "strict-transport-security",
    "x-content-type-options",
    "x-frame-options",
)


def sha256_file(path: Path) -> str:
    """파일의 SHA-256 16진수 해시를 계산한다."""
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _resolve_bin(name: str) -> str:
    found = shutil.which(name)
    if found is None:
        raise FileNotFoundError(f"실행 파일을 찾을 수 없습니다: {name}")
    return found


def _write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")


# ---------------------------------------------------------------------------
# 1. 라이브 엔드포인트 · TLS 인증서 · 보안 헤더 프로브
# ---------------------------------------------------------------------------


def inspect_tls_certificate(hostname: str, *, port: int = 443, now_utc: datetime | None = None) -> dict[str, Any]:
    """대상 호스트의 X.509 TLS 인증서 프로토콜 버전·발급자·남은 유효 일수를 실측한다."""
    now = now_utc or datetime.now(UTC)
    context = ssl.create_default_context()
    with (
        socket.create_connection((hostname, port), timeout=REQUEST_TIMEOUT_SECONDS) as sock,
        context.wrap_socket(sock, server_hostname=hostname) as tls_sock,
    ):
        cert = tls_sock.getpeercert()
        tls_version = tls_sock.version() or "unknown"
    not_after_raw = str((cert or {}).get("notAfter") or "")
    not_after = datetime.strptime(not_after_raw, "%b %d %H:%M:%S %Y %Z").replace(tzinfo=UTC)
    days_remaining = int((not_after - now).total_seconds() // 86400)
    issuer_raw: Any = (cert or {}).get("issuer") or ()
    issuer_items = [f"{k}={v}" for rdn in issuer_raw for k, v in rdn]
    return {
        "hostname": hostname,
        "tls_version": tls_version,
        "issuer": ", ".join(issuer_items),
        "not_after_utc": not_after.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "days_remaining": days_remaining,
    }


def _probe_single_url(url: str, expected_statuses: tuple[int, ...], *, check_headers: bool) -> dict[str, Any]:
    """단일 HTTPS 엔드포인트를 최대 2회(콜드 스타트 재시도 1회) 비파괴 GET 조회한다."""
    if not url.startswith("https://"):
        raise ValueError(f"HTTPS 주소만 허용됩니다: {url}")
    last_error = ""
    for attempt in range(2):
        start = time.perf_counter()
        req = urllib.request.Request(url, headers={"User-Agent": "coralstay-ops-probe/1.0"})  # noqa: S310
        try:
            with urllib.request.urlopen(req, timeout=REQUEST_TIMEOUT_SECONDS) as resp:  # noqa: S310
                status = int(resp.status)
                headers = {k.lower(): v for k, v in resp.headers.items()}
        except urllib.error.HTTPError as exc:
            status = int(exc.code)
            headers = {k.lower(): v for k, v in exc.headers.items()} if exc.headers else {}
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            last_error = str(exc)
            if attempt == 0:
                time.sleep(1.0)
                continue
            return {
                "url": url,
                "status_code": 0,
                "latency_ms": round((time.perf_counter() - start) * 1000.0, 1),
                "ok": False,
                "error": last_error,
                "security_headers": {},
            }
        latency_ms = round((time.perf_counter() - start) * 1000.0, 1)
        sec_headers = {h: headers.get(h, "") for h in EXPECTED_SECURITY_HEADERS} if check_headers else {}
        return {
            "url": url,
            "status_code": status,
            "latency_ms": latency_ms,
            "ok": status in expected_statuses,
            "security_headers": sec_headers,
        }
    return {"url": url, "status_code": 0, "latency_ms": 0.0, "ok": False, "error": last_error, "security_headers": {}}


def evaluate_live_probe(payload: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    """라이브 프로브 원시 JSON에서 상태(PASS/WARN/FAIL)와 핵심 수치를 계산한다."""
    endpoints = payload.get("endpoints") or []
    passed = sum(1 for item in endpoints if item.get("ok"))
    total = len(endpoints)
    tls_info = payload.get("tls") or {}
    days_left = int(tls_info.get("days_remaining", -1))
    latencies = [float(item.get("latency_ms", 0.0)) for item in endpoints if item.get("ok")]
    max_latency_ms = round(max(latencies), 1) if latencies else 0.0
    hsts_present = any(bool((item.get("security_headers") or {}).get("strict-transport-security")) for item in endpoints)

    if total == 0 or passed < total or days_left <= 0:
        status = "FAIL"
    elif days_left < TLS_WARN_DAYS or not hsts_present:
        status = "WARN"
    else:
        status = "PASS"
    return status, {
        "endpoints_passed": passed,
        "endpoints_total": total,
        "tls_version": str(tls_info.get("tls_version") or "unknown"),
        "tls_days_remaining": days_left,
        "max_latency_ms": max_latency_ms,
        "hsts_present": hsts_present,
    }


def collect_live_probe(service_url: str, *, now_utc: datetime) -> dict[str, Any]:
    """Cloud Run 라이브 서비스의 엔드포인트 4종과 TLS 인증서를 실측한다."""
    base = service_url.rstrip("/")
    parsed = urllib.parse.urlparse(base)
    if parsed.scheme != "https" or not parsed.hostname:
        raise ValueError(f"유효한 HTTPS 서비스 주소가 아닙니다: {service_url}")
    tls_info = inspect_tls_certificate(parsed.hostname, port=parsed.port or 443, now_utc=now_utc)
    specs: tuple[tuple[str, str, tuple[int, ...], bool], ...] = (
        ("health", f"{base}/v1/health", (200,), True),
        ("readyz", f"{base}/readyz", (200,), False),
        ("openapi", f"{base}/openapi.json", (200,), False),
        ("auth_guard_anonymous", f"{base}/v1/documents/jobs", (401, 403, 405), False),
    )
    endpoints = []
    for name, url, expected, check_headers in specs:
        result = _probe_single_url(url, expected, check_headers=check_headers)
        result["name"] = name
        result["expected_statuses"] = list(expected)
        endpoints.append(result)
    return {
        "service_url": base,
        "probed_at_utc": now_utc.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "tls": tls_info,
        "endpoints": endpoints,
    }


# ---------------------------------------------------------------------------
# 2. 실시간 서울 리전 단가 · 단위 원가 스냅샷
# ---------------------------------------------------------------------------


def collect_live_pricing(repo_root: Path) -> dict[str, Any]:
    """scripts/live_pricing.py --json을 실행해 실시간 서울 리전 단가 JSON을 수집한다."""
    script_path = repo_root / "scripts" / "live_pricing.py"
    proc = subprocess.run(  # noqa: S603
        [sys.executable, str(script_path), "--json"],
        cwd=repo_root,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=90,
        check=False,
    )
    if proc.returncode != 0 or not proc.stdout.strip():
        detail = (proc.stderr or proc.stdout).strip()
        raise RuntimeError(f"live_pricing.py 실행 실패 (종료 코드 {proc.returncode}): {detail}")
    data = json.loads(proc.stdout)
    if not isinstance(data, dict):
        raise TypeError("live_pricing.py JSON 최상위가 객체가 아닙니다.")
    return data


def evaluate_live_pricing(payload: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    """live_pricing.py JSON 출력에서 예산 준수 여부와 단위 원가 수치를 추출한다."""
    ue = payload.get("unit_economics") or {}
    sim = payload.get("simulation_input") or {}
    quotes = payload.get("quotes") or {}
    monthly_total = float(ue.get("monthly_total_usd", 0.0))
    budget_usd = float(sim.get("monthly_budget_usd", 10.0))
    cost_10k = float(ue.get("marginal_cost_per_10k_documents_usd", 0.0))
    max_docs = int(ue.get("max_documents_within_budget", 0))
    status = "PASS" if quotes and monthly_total <= budget_usd else "FAIL"
    return status, {
        "region": str(payload.get("region") or "asia-northeast3"),
        "sku_count": len(quotes),
        "monthly_documents": int(sim.get("monthly_documents", 0)),
        "monthly_total_usd": round(monthly_total, 4),
        "budget_usd": round(budget_usd, 2),
        "marginal_cost_per_10k_documents_usd": round(cost_10k, 4),
        "max_documents_within_budget": max_docs,
    }


# ---------------------------------------------------------------------------
# 3. 의존성 · 공급망 취약점 스냅샷
# ---------------------------------------------------------------------------


def _run_frontend_npm_audit(frontend_dir: Path) -> dict[str, Any]:
    npm_bin = shutil.which("npm")
    if not npm_bin or not (frontend_dir / "package-lock.json").is_file():
        return {"audit_executed": False, "vulnerabilities": {}}
    proc = subprocess.run(  # noqa: S603
        [npm_bin, "audit", "--json"],
        cwd=frontend_dir,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=60,
        check=False,
    )
    if not proc.stdout.strip():
        return {"audit_executed": False, "error": proc.stderr.strip(), "vulnerabilities": {}}
    try:
        parsed = json.loads(proc.stdout)
    except json.JSONDecodeError:
        return {"audit_executed": False, "error": "npm audit JSON 파싱 실패", "vulnerabilities": {}}
    if "error" in parsed and "metadata" not in parsed:
        return {"audit_executed": False, "error": str(parsed.get("error")), "vulnerabilities": {}}
    vulns = ((parsed.get("metadata") or {}).get("vulnerabilities")) or {}
    return {
        "audit_executed": True,
        "vulnerabilities": {
            "critical": int(vulns.get("critical", 0)),
            "high": int(vulns.get("high", 0)),
            "moderate": int(vulns.get("moderate", 0)),
            "low": int(vulns.get("low", 0)),
        },
    }


def collect_supply_chain(repo_root: Path, *, now_utc: datetime, run_npm_audit: bool = True) -> dict[str, Any]:
    """Python(uv.lock)·프론트엔드(package-lock.json)·Dependabot 공급망 지표를 수집한다."""
    uv_lock = repo_root / "uv.lock"
    python_packages = len(re.findall(r"(?m)^\[\[package\]\]$", uv_lock.read_text(encoding="utf-8"))) if uv_lock.is_file() else 0

    pkg_lock = repo_root / "frontend" / "package-lock.json"
    npm_packages = 0
    if pkg_lock.is_file():
        lock_data = json.loads(pkg_lock.read_text(encoding="utf-8"))
        npm_packages = max(0, len(lock_data.get("packages") or {}) - 1)

    dep_file = repo_root / ".github" / "dependabot.yml"
    ecosystems = re.findall(r'package-ecosystem:\s*"([^"]+)"', dep_file.read_text(encoding="utf-8")) if dep_file.is_file() else []

    audit = _run_frontend_npm_audit(repo_root / "frontend") if run_npm_audit else {"audit_executed": False, "vulnerabilities": {}}
    return {
        "collected_at_utc": now_utc.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "python_locked_packages": python_packages,
        "frontend_locked_packages": npm_packages,
        "dependabot_ecosystems": ecosystems,
        "frontend_npm_audit": audit,
    }


def evaluate_supply_chain(payload: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    """공급망 원시 JSON에서 취약점·잠금·Dependabot 상태를 판정한다."""
    audit = payload.get("frontend_npm_audit") or {}
    vulns = audit.get("vulnerabilities") or {}
    critical = int(vulns.get("critical", 0))
    high = int(vulns.get("high", 0))
    ecosystems = payload.get("dependabot_ecosystems") or []
    audit_executed = bool(audit.get("audit_executed"))

    if critical > 0 or high > 0 or len(ecosystems) < EXPECTED_DEPENDABOT_ECOSYSTEMS:
        status = "FAIL"
    elif not audit_executed:
        status = "WARN"
    else:
        status = "PASS"
    return status, {
        "python_locked_packages": int(payload.get("python_locked_packages", 0)),
        "frontend_locked_packages": int(payload.get("frontend_locked_packages", 0)),
        "dependabot_ecosystems": len(ecosystems),
        "npm_audit_executed": audit_executed,
        "npm_critical": critical,
        "npm_high": high,
    }


# ---------------------------------------------------------------------------
# 4. 주간 저장소 활동 · 자동화 풀 리퀘스트 현황
# ---------------------------------------------------------------------------


def _fetch_github_json(url: str, token: str) -> Any:
    if not url.startswith("https://api.github.com/"):
        raise ValueError(f"허용되지 않은 GitHub API 주소: {url}")
    req = urllib.request.Request(  # noqa: S310
        url,
        headers={
            "Accept": "application/vnd.github+json",
            "Authorization": f"Bearer {token}",
            "User-Agent": "coralstay-ops-report/1.0",
        },
    )
    with urllib.request.urlopen(req, timeout=10) as resp:  # noqa: S310
        return json.loads(resp.read().decode("utf-8"))


def _collect_remote_github_activity(repository: str, token: str) -> dict[str, Any]:
    if not token or "/" not in repository:
        return {"remote_collected": False, "recent_runs_total": 0, "recent_runs_success": 0, "open_weekly_prs": []}
    try:
        runs_data = _fetch_github_json(
            f"https://api.github.com/repos/{repository}/actions/runs?branch=main&status=completed&per_page=20",
            token,
        )
        prs_data = _fetch_github_json(
            f"https://api.github.com/repos/{repository}/pulls?state=open&per_page=30",
            token,
        )
    except (urllib.error.URLError, TimeoutError, OSError, json.JSONDecodeError) as exc:
        return {"remote_collected": False, "error": str(exc), "recent_runs_total": 0, "recent_runs_success": 0, "open_weekly_prs": []}

    runs = runs_data.get("workflow_runs") or []
    success_runs = sum(1 for r in runs if r.get("conclusion") == "success")
    weekly_prs = [
        {"number": pr.get("number"), "head": (pr.get("head") or {}).get("ref", ""), "title": pr.get("title", "")}
        for pr in (prs_data if isinstance(prs_data, list) else [])
        if str((pr.get("head") or {}).get("ref", "")).startswith("chore/weekly-")
    ]
    return {
        "remote_collected": True,
        "recent_runs_total": len(runs),
        "recent_runs_success": success_runs,
        "open_weekly_prs": weekly_prs,
    }


def collect_ops_activity(repo_root: Path, *, repository: str, now_utc: datetime) -> dict[str, Any]:
    """최근 7일·30일 커밋, 주간 리뷰 누적 파일 수, 원격 GitHub 워크플로·주간 풀 리퀘스트 현황을 수집한다."""
    git_bin = _resolve_bin("git")

    def _git(args: list[str]) -> str:
        proc = subprocess.run(  # noqa: S603
            [git_bin, *args],
            cwd=repo_root,
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=True,
        )
        return proc.stdout.strip()

    head_sha = _git(["rev-parse", "HEAD"])
    commits_7d = int(_git(["rev-list", "--count", "--since=7 days ago", "HEAD"]))
    commits_30d = int(_git(["rev-list", "--count", "--since=30 days ago", "HEAD"]))
    weekly_dir = repo_root / "docs" / "reviews" / "weekly"
    review_files = sorted(p.name for p in weekly_dir.glob("*.md")) if weekly_dir.is_dir() else []

    token = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN") or ""
    remote = _collect_remote_github_activity(repository, token)
    return {
        "collected_at_utc": now_utc.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "repository": repository,
        "head_commit": head_sha,
        "commits_last_7d": commits_7d,
        "commits_last_30d": commits_30d,
        "weekly_review_files_count": len(review_files),
        "latest_review_file": review_files[-1] if review_files else "",
        "remote": remote,
    }


def evaluate_ops_activity(payload: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    """주간 운영 활동 원시 JSON에서 커밋·리뷰·원격 성공률을 요약한다."""
    remote = payload.get("remote") or {}
    runs_total = int(remote.get("recent_runs_total", 0))
    runs_success = int(remote.get("recent_runs_success", 0))
    open_weekly = remote.get("open_weekly_prs") or []
    success_rate = round((runs_success / runs_total) * 100.0, 1) if runs_total > 0 else None
    status = "WARN" if len(open_weekly) > 0 else "PASS"
    return status, {
        "commits_last_7d": int(payload.get("commits_last_7d", 0)),
        "commits_last_30d": int(payload.get("commits_last_30d", 0)),
        "weekly_review_files_count": int(payload.get("weekly_review_files_count", 0)),
        "remote_collected": bool(remote.get("remote_collected")),
        "recent_runs_success_rate": success_rate,
        "open_weekly_prs_count": len(open_weekly),
    }


# ---------------------------------------------------------------------------
# 마크다운 렌더링 · 무결성 검증(--check) · 보존 폴백
# ---------------------------------------------------------------------------


def _format_check_metric(check_id: str, m: dict[str, Any]) -> str:
    if check_id == "live_probe":
        hsts = "HSTS 확인" if m.get("hsts_present") else "HSTS 미확인"
        return (
            f"엔드포인트 {m['endpoints_passed']}/{m['endpoints_total']} 정상 · "
            f"{m['tls_version']} 만료 {m['tls_days_remaining']}일 남음 · "
            f"최대 지연 {m['max_latency_ms']}ms · {hsts}"
        )
    if check_id == "live_pricing":
        return (
            f"{m['region']} {m['sku_count']}종 SKU · 월 {m['monthly_documents']:,}건 기준 "
            f"${m['monthly_total_usd']:.4f} (상한 ${m['budget_usd']:.2f}) · "
            f"1만 건 한계원가 ${m['marginal_cost_per_10k_documents_usd']:.4f}"
        )
    if check_id == "supply_chain":
        audit_str = (
            f"npm CRITICAL {m['npm_critical']} / HIGH {m['npm_high']}"
            if m.get("npm_audit_executed")
            else "npm audit 오프라인 생략"
        )
        return (
            f"Python 잠금 {m['python_locked_packages']}종 · 프론트엔드 {m['frontend_locked_packages']}종 · "
            f"Dependabot {m['dependabot_ecosystems']}생태계 · {audit_str}"
        )
    if check_id == "ops_activity":
        rate = f"{m['recent_runs_success_rate']}%" if m.get("recent_runs_success_rate") is not None else "로컬 미조회"
        return (
            f"최근 7일 커밋 {m['commits_last_7d']}건 (30일 {m['commits_last_30d']}건) · "
            f"누적 주간 리뷰 {m['weekly_review_files_count']}건 · "
            f"원격 성공률 {rate} · 미병합 주간 풀 리퀘스트 {m['open_weekly_prs_count']}건"
        )
    return json.dumps(m, ensure_ascii=False)


def build_generator_metadata(
    *,
    script_path: Path | None = None,
    environ: dict[str, str] | os._Environ[str] | None = None,
) -> dict[str, Any]:
    """리포트 생성 프로그램·런타임·실행 워크플로·스크립트 SHA-256 출처 메타데이터를 구성한다."""
    env = environ if environ is not None else os.environ
    resolved_script = (script_path or Path(__file__)).resolve()
    if env.get("GITHUB_ACTIONS") == "true":
        workflow_name = env.get("GITHUB_WORKFLOW") or "Weekly Service Operations Report"
        event_name = env.get("GITHUB_EVENT_NAME") or "unknown"
        run_id = env.get("GITHUB_RUN_ID") or "unknown"
        trigger = f"GitHub Actions ({workflow_name}, event={event_name}, run_id={run_id})"
    else:
        trigger = "로컬 CLI 직접 실행"
    return {
        "program": GENERATOR_PROGRAM_PATH,
        "program_sha256": sha256_file(resolved_script),
        "runtime": f"Python {sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}",
        "workflow": GENERATOR_WORKFLOW_PATH,
        "trigger": trigger,
        "command": GENERATOR_COMMAND,
        "verify_command": VERIFY_COMMAND,
        "collectors": dict(CHECK_COLLECTOR_PROGRAMS),
    }


def render_ops_markdown(summary: dict[str, Any]) -> str:
    """summary.json으로부터 1:1 결정적 마크다운 운영 리포트를 렌더링한다."""
    created_date = str(summary["generated_at_utc"])[:10]
    gen = summary.get("generator") or {}
    program = str(gen.get("program") or GENERATOR_PROGRAM_PATH)
    program_sha = str(gen.get("program_sha256") or "")
    runtime = str(gen.get("runtime") or "Python 3")
    workflow = str(gen.get("workflow") or GENERATOR_WORKFLOW_PATH)
    trigger = str(gen.get("trigger") or "미기록")
    command = str(gen.get("command") or GENERATOR_COMMAND)
    verify_cmd = str(gen.get("verify_command") or VERIFY_COMMAND)
    collectors_map = gen.get("collectors") or CHECK_COLLECTOR_PROGRAMS
    program_detail = f"{runtime}, 스크립트 `SHA-256` `{program_sha[:16]}...`" if program_sha else runtime
    rows = [
        f"| **{item['title']}** | `{item['status']}` | `{item['source']}` | "
        f"`{item.get('collector_program') or collectors_map.get(item['id']) or program}` | "
        f"{_format_check_metric(item['id'], item['metrics'])} | "
        f"[`{Path(item['raw_file']).name}`](./raw/{Path(item['raw_file']).name}) | `{item['sha256'][:16]}...` |"
        for item in summary["checks"]
    ]
    return "\n".join(
        [
            "---",
            "title: weekly-ops-report",
            f"description: '{summary['repository']} 라이브 가용성·TLS·실시간 단가·공급망·주간 운영 활동 기계 실측 리포트'",
            "authors: [coralstay]",
            f"license: {summary['license']}",
            "status: draft",
            f"created_date: '{created_date}'",
            f"updated_date: '{created_date}'",
            "---",
            "",
            f"# 주간 서비스 운영 기계 실측 리포트 (`{summary['repository']}`)",
            "",
            f"> 이 문서는 수작업 전사 없이 [`{program}`](../../{program})가 라이브 엔드포인트·`TLS` 인증서·실시간 서울 리전 단가·의존성 공급망·저장소 활동을 직접 수집한 **원시 JSON(`docs/ops-reports/raw/`)만 파싱해 자동 생성**했습니다.",
            "",
            f"- **리포트 생성 프로그램**: [`{program}`](../../{program}) ({program_detail})",
            f"- **자동 실행 워크플로**: [`{workflow}`](../../{workflow}) (`{trigger}`)",
            f"- **생성 실행 명령**: `{command}`",
            f"- **무결성 검증 명령**: `{verify_cmd}`",
            f"- **기준 커밋 (`HEAD`)**: `{summary['git_commit_sha']}`",
            f"- **생성 시각 (협정 세계시)**: `{summary['generated_at_utc']}`",
            f"- **대상 서비스 주소**: `{summary['service_url']}`",
            f"- **전체 판정**: **`{summary['overall_status']}`** (`{summary['passed_checks']}/{summary['total_checks']}` 정상)",
            "",
            "## 1. 서비스 운영 4대 실측 요약",
            "",
            "| 운영 점검 영역 | 판정 | 수집 출처 | 수집 프로그램 | 기계 추출 실측 수치 | 원시 JSON | `SHA-256` (앞 16자리) |",
            "| :--- | :---: | :---: | :--- | :--- | :--- | :--- |",
            *rows,
            "",
            "## 2. 리포트 생성 프로그램 및 운영 경계",
            "",
            f"- 이 리포트는 [`{program}`](../../{program})가 [`scripts/live_pricing.py`](../../scripts/live_pricing.py)·`npm audit`·`git`·`GitHub REST API`·`Python urllib.request/ssl` 결과를 원시 JSON(`docs/ops-reports/raw/`)으로 저장한 뒤 1:1 결정적으로 렌더링했습니다.",
            "- 실시간 Cloud Run·Cloud Storage 배포 상태 및 고아 과금 자원(구글 쿠버네티스 엔진·Cloud SQL·외부 고정 주소·로드밸런서·커넥터·매분 스케줄러) 현장 점검은 [`scripts/check_deploy_status.py`](../../scripts/check_deploy_status.py)(`python3 scripts/check_deploy_status.py`)로 실행합니다.",
            "- 실시간 분 단위 장애 경보와 실제 청구서 정산(부가세·변동 트래픽)은 `Google Cloud Monitoring` 및 `Google Cloud Billing` 콘솔이 정본입니다.",
            "- 코드·테스트·보안 정적 실측은 [`docs/reports/VERIFICATION_REPORT.md`](../reports/VERIFICATION_REPORT.md), 주간 증분 코드 리뷰는 [`docs/reviews/LATEST.md`](../reviews/LATEST.md)에서 확인할 수 있습니다.",
            "",
        ]
    )


def verify_existing(out_dir: Path, *, repo_root: Path = REPO_ROOT) -> int:
    """summary.json의 원시 JSON SHA-256과 OPS_REPORT.md 1:1 일치를 검증한다."""
    summary_path = out_dir / "summary.json"
    md_path = out_dir / "OPS_REPORT.md"
    if not summary_path.is_file() or not md_path.is_file():
        print("[ops-report-check] FAIL: summary.json 또는 OPS_REPORT.md 누락", file=sys.stderr)
        return 1
    summary = json.loads(summary_path.read_text(encoding="utf-8"))
    checks = summary.get("checks") or []
    for item in checks:
        raw_path = repo_root / item["raw_file"]
        if not raw_path.is_file() or sha256_file(raw_path) != item["sha256"]:
            print(f"[ops-report-check] FAIL: 원시 파일 누락 또는 SHA-256 불일치 ({item['raw_file']})", file=sys.stderr)
            return 1
    if md_path.read_text(encoding="utf-8") != render_ops_markdown(summary):
        print("[ops-report-check] FAIL: OPS_REPORT.md 수동 변조 감지", file=sys.stderr)
        return 1
    print(f"[ops-report-check] PASS: {len(checks)}개 운영 원시 JSON SHA-256 및 마크다운 1:1 일치")
    return 0


def _load_preserved_check(out_dir: Path, check_id: str, *, repo_root: Path) -> dict[str, Any] | None:
    summary_path = out_dir / "summary.json"
    if not summary_path.is_file():
        return None
    prev = json.loads(summary_path.read_text(encoding="utf-8"))
    for item in prev.get("checks") or []:
        if item.get("id") != check_id:
            continue
        raw_path = repo_root / item["raw_file"]
        if raw_path.is_file() and sha256_file(raw_path) == item.get("sha256"):
            copied = dict(item)
            copied["source"] = "preserved"
            copied.setdefault("collector_program", CHECK_COLLECTOR_PROGRAMS.get(check_id, GENERATOR_PROGRAM_PATH))
            return copied
    return None


def _run_or_preserve(
    *,
    out_dir: Path,
    repo_root: Path,
    check_id: str,
    title: str,
    filename: str,
    collector: Any,
    evaluator: Any,
    preserve_missing: bool,
) -> dict[str, Any]:
    raw_path = out_dir / "raw" / filename
    try:
        payload = collector()
        _write_json(raw_path, payload)
        status, metrics = evaluator(payload)
        return {
            "id": check_id,
            "title": title,
            "status": status,
            "source": "live",
            "collector_program": CHECK_COLLECTOR_PROGRAMS.get(check_id, GENERATOR_PROGRAM_PATH),
            "raw_file": raw_path.relative_to(repo_root).as_posix(),
            "sha256": sha256_file(raw_path),
            "metrics": metrics,
        }
    except Exception as exc:
        if preserve_missing:
            preserved = _load_preserved_check(out_dir, check_id, repo_root=repo_root)
            if preserved is not None:
                print(f"[ops-report] WARN: {check_id} 수집 실패로 검증된 기존 스냅샷 유지 ({exc})", file=sys.stderr)
                return preserved
        raise


def _parse_args(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="주간 서비스 운영 기계 리포트 생성·무결성 검증기")
    parser.add_argument("--repo-root", type=Path, default=REPO_ROOT, help="저장소 루트 경로")
    parser.add_argument("--out-dir", type=Path, default=Path("docs/ops-reports"), help="리포트 출력 디렉터리")
    parser.add_argument("--service-url", default=DEFAULT_SERVICE_URL, help="라이브 서비스 HTTPS 기본 주소")
    parser.add_argument("--repository", default=os.environ.get("GITHUB_REPOSITORY", DEFAULT_REPOSITORY), help="owner/repo 이름")
    parser.add_argument("--license", dest="license_id", default=DEFAULT_LICENSE, help="YAML 머리글 license 값")
    parser.add_argument("--preserve-missing", action="store_true", help="수집 실패 항목이 있으면 검증된 기존 원시 파일 유지")
    parser.add_argument("--skip-npm-audit", action="store_true", help="프론트엔드 npm audit 네트워크 호출 생략")
    parser.add_argument("--step-summary", type=Path, default=None, help="GitHub Actions 요약 출력 파일 경로")
    parser.add_argument("--check", action="store_true", help="기존 docs/ops-reports/ SHA-256 및 마크다운 일치만 검증")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)
    repo_root = args.repo_root.resolve()
    out_dir = args.out_dir if args.out_dir.is_absolute() else repo_root / args.out_dir
    if args.check:
        return verify_existing(out_dir, repo_root=repo_root)

    now_utc = datetime.now(UTC)
    checks = [
        _run_or_preserve(
            out_dir=out_dir,
            repo_root=repo_root,
            check_id="live_probe",
            title="라이브 가용성 · TLS 만료 · 보안 헤더",
            filename="live-probe.json",
            collector=lambda: collect_live_probe(args.service_url, now_utc=now_utc),
            evaluator=evaluate_live_probe,
            preserve_missing=args.preserve_missing,
        ),
        _run_or_preserve(
            out_dir=out_dir,
            repo_root=repo_root,
            check_id="live_pricing",
            title="서울 리전 실시간 단가 · 문서당 단위 원가",
            filename="live-pricing.json",
            collector=lambda: collect_live_pricing(repo_root),
            evaluator=evaluate_live_pricing,
            preserve_missing=args.preserve_missing,
        ),
        _run_or_preserve(
            out_dir=out_dir,
            repo_root=repo_root,
            check_id="supply_chain",
            title="의존성 잠금 · 공급망 취약점 · Dependabot",
            filename="supply-chain.json",
            collector=lambda: collect_supply_chain(repo_root, now_utc=now_utc, run_npm_audit=not args.skip_npm_audit),
            evaluator=evaluate_supply_chain,
            preserve_missing=args.preserve_missing,
        ),
        _run_or_preserve(
            out_dir=out_dir,
            repo_root=repo_root,
            check_id="ops_activity",
            title="주간 커밋 · 리뷰 · 자동화 풀 리퀘스트 현황",
            filename="ops-activity.json",
            collector=lambda: collect_ops_activity(repo_root, repository=args.repository, now_utc=now_utc),
            evaluator=evaluate_ops_activity,
            preserve_missing=args.preserve_missing,
        ),
    ]

    git_sha = subprocess.run(  # noqa: S603
        [_resolve_bin("git"), "rev-parse", "HEAD"],
        cwd=repo_root,
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()
    statuses = [c["status"] for c in checks]
    overall = "FAIL" if "FAIL" in statuses else ("WARN" if "WARN" in statuses else "PASS")
    summary = {
        "schema_version": 1,
        "repository": args.repository,
        "license": args.license_id,
        "service_url": args.service_url.rstrip("/"),
        "git_commit_sha": git_sha,
        "generated_at_utc": now_utc.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "generator": build_generator_metadata(),
        "overall_status": overall,
        "passed_checks": sum(1 for s in statuses if s == "PASS"),
        "total_checks": len(checks),
        "checks": checks,
    }
    _write_json(out_dir / "summary.json", summary)
    markdown = render_ops_markdown(summary)
    (out_dir / "OPS_REPORT.md").write_text(markdown, encoding="utf-8")
    if args.step_summary is not None:
        args.step_summary.parent.mkdir(parents=True, exist_ok=True)
        with args.step_summary.open("a", encoding="utf-8") as handle:
            handle.write(markdown + "\n")
    return verify_existing(out_dir, repo_root=repo_root)


if __name__ == "__main__":
    raise SystemExit(main())

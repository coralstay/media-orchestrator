#!/usr/bin/env python3
# ---
# title: onprem_acceptance_check
# description: 온프레미스·구글 클라우드 배포 직후 헬스·정상 PDF(포터블 마크다운)·악성 PDF 차단·메트릭 자동 검수 도구
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-14'
# updated_date: '2026-12-15'
# ---
# [왜] 현장 설치나 클라우드 배포가 끝난 뒤 사람이 눈으로만 확인하면 큐·스토리지·보안 차단 및 환경별 기능 플래그
#   누락(운영에 개발 화면 노출)을 놓치기 쉽다. 단일 명령으로 정상 문서·악성 문서·메트릭·환경 격리까지 검수 보고서(JSON)를 산출한다.
# [동작] 대상 URL의 /v1/health, /readyz, /v1/capabilities(환경·플래그·X-Robots-Tag·/v1/preview/diagnostics 403/200),
#   /metrics를 점검하고 정상/악성 PDF 제출·폴링 결과를 JSON으로 출력한다.
# [확인] docker compose up -d 후 python3 deploy/onprem/acceptance_check.py --url http://127.0.0.1:8000 실행으로 검증한다.
# [한계] 실제 VLM GPU 추론 검수는 --vlm-backend vllm 옵션 확장 시 수행한다.
"""현장 설치 및 배포 후 자동 검수(Acceptance) CLI."""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
import urllib.error
import urllib.request
from typing import Any

SAMPLE_PDF = (
    b"%PDF-1.4\n"
    b"1 0 obj<< /Type /Catalog /Pages 2 0 R >>endobj\n"
    b"2 0 obj<< /Type /Pages /Kids [3 0 R] /Count 1 >>endobj\n"
    b"3 0 obj<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>endobj\n"
    b"4 0 obj<< /Length 64 >>stream\nBT /F1 12 Tf 72 720 Td (Acceptance Check Portable Markdown 100) Tj ET\nendstream endobj\n"
    b"5 0 obj<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>endobj\n"
    b"xref\n0 6\n0000000000 65535 f \n0000000009 00000 n \n0000000058 00000 n \n0000000115 00000 n \n0000000241 00000 n \n0000000355 00000 n \n"
    b"trailer<< /Size 6 /Root 1 0 R >>\nstartxref\n425\n%%EOF\n"
)


def _assert_http_url(url: str) -> None:
    if not url.startswith(("http://", "https://")):
        raise ValueError(f"허용되지 않는 URL 스킴: {url}")


def _get_text(url: str, *, headers: dict[str, str] | None = None) -> str:
    _assert_http_url(url)
    req = urllib.request.Request(url, headers=headers or {}, method="GET")  # noqa: S310
    with urllib.request.urlopen(req, timeout=15) as resp:  # noqa: S310
        return str(resp.read().decode("utf-8"))


def _get_json(url: str, *, headers: dict[str, str] | None = None) -> dict[str, Any]:
    return dict(json.loads(_get_text(url, headers=headers)))


def _get_json_with_headers(
    url: str,
    *,
    headers: dict[str, str] | None = None,
) -> tuple[int, dict[str, str], dict[str, Any]]:
    _assert_http_url(url)
    req = urllib.request.Request(url, headers=headers or {}, method="GET")  # noqa: S310
    with urllib.request.urlopen(req, timeout=15) as resp:  # noqa: S310
        lower_headers = {k.lower(): v for k, v in resp.headers.items()}
        payload = dict(json.loads(resp.read().decode("utf-8")))
        return int(resp.status), lower_headers, payload


def _probe_status(url: str, *, headers: dict[str, str] | None = None) -> int:
    _assert_http_url(url)
    req = urllib.request.Request(url, headers=headers or {}, method="GET")  # noqa: S310
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:  # noqa: S310
            return int(resp.status)
    except urllib.error.HTTPError as exc:
        return int(exc.code)


def _verify_capabilities(
    base: str,
    *,
    auth_headers: dict[str, str],
    expected_env: str,
) -> tuple[bool, dict[str, Any]]:
    """/v1/capabilities 응답, X-Robots-Tag, /v1/preview/diagnostics 환경 격리를 검증한다."""
    status, resp_headers, payload = _get_json_with_headers(f"{base}/v1/capabilities")
    features = payload.get("features") if isinstance(payload.get("features"), dict) else {}
    env_name = str(payload.get("environment") or "")
    robots_header = resp_headers.get("x-robots-tag", "")
    diag_status: int | None = None
    ok = status == 200 and bool(features)
    if expected_env == "production":
        diag_status = _probe_status(f"{base}/v1/preview/diagnostics", headers=auth_headers) if auth_headers else None
        ok = (
            ok
            and env_name == "production"
            and features.get("dev_diagnostics_panel") is False
            and features.get("experimental_vlm_preview") is False
            and not robots_header
            and (diag_status == 403 if auth_headers else True)
        )
    elif expected_env == "development":
        diag_status = _probe_status(f"{base}/v1/preview/diagnostics", headers=auth_headers) if auth_headers else None
        ok = (
            ok
            and env_name == "development"
            and features.get("dev_diagnostics_panel") is True
            and features.get("experimental_vlm_preview") is True
            and "noindex" in robots_header.lower()
            and (diag_status == 200 if auth_headers else True)
        )
    elif expected_env:
        ok = ok and env_name == expected_env
    return ok, {
        "expected_environment": expected_env or "any",
        "actual_environment": env_name,
        "x_robots_tag": robots_header,
        "dev_diagnostics_panel": features.get("dev_diagnostics_panel"),
        "experimental_vlm_preview": features.get("experimental_vlm_preview"),
        "preview_diagnostics_status": diag_status,
        "ok": ok,
    }


def _probe_anonymous_401(url: str) -> bool:
    _assert_http_url(url)
    req = urllib.request.Request(url, method="GET")  # noqa: S310
    try:
        with urllib.request.urlopen(req, timeout=10):  # noqa: S310
            return False
    except urllib.error.HTTPError as exc:
        return exc.code == 401


def _post_multipart_pdf(
    url: str,
    filename: str,
    data: bytes,
    *,
    headers: dict[str, str] | None = None,
) -> dict[str, Any]:
    _assert_http_url(url)
    boundary = "----MediaOrchAcceptanceBoundary"
    body = (
        f"--{boundary}\r\n"
        f'Content-Disposition: form-data; name="file"; filename="{filename}"\r\n'
        f"Content-Type: application/pdf\r\n\r\n"
    ).encode() + data + f"\r\n--{boundary}--\r\n".encode()
    req_headers = {"Content-Type": f"multipart/form-data; boundary={boundary}", **(headers or {})}
    req = urllib.request.Request(  # noqa: S310
        url,
        data=body,
        method="POST",
        headers=req_headers,
    )
    with urllib.request.urlopen(req, timeout=20) as resp:  # noqa: S310
        return dict(json.loads(resp.read().decode("utf-8")))


def _wait_terminal(
    base_url: str,
    job_id: str,
    *,
    headers: dict[str, str] | None = None,
    timeout_sec: float = 90.0,
) -> dict[str, Any]:
    deadline = time.monotonic() + timeout_sec
    while time.monotonic() < deadline:
        try:
            job = _get_json(f"{base_url}/v1/documents/jobs/{job_id}", headers=headers)
        except urllib.error.HTTPError as exc:
            if exc.code == 429:
                retry_after = int(exc.headers.get("Retry-After", "2"))
                time.sleep(min(max(retry_after, 1), 10))
                continue
            raise
        if job.get("state") in {"succeeded", "rejected", "dead_letter"}:
            return job
        time.sleep(1.5)
    raise TimeoutError(f"작업 {job_id} 타임아웃")


def run_acceptance(
    base_url: str,
    *,
    api_key: str = "",
    admin_api_key: str = "",
    expected_env: str = "",
) -> dict[str, Any]:
    """배포된 서비스에 대해 헬스·인증 차단·기능 플래그 환경 격리·정상 처리·보안 차단 검수를 수행한다."""
    base = base_url.rstrip("/")
    auth_headers = {"X-API-Key": api_key} if api_key else {}
    admin_headers = {"X-API-Key": admin_api_key} if admin_api_key else {}
    health = _get_json(f"{base}/v1/health")
    ready = _get_json(f"{base}/readyz")
    capabilities_ok, capabilities_info = _verify_capabilities(
        base,
        auth_headers=auth_headers,
        expected_env=expected_env.strip().lower(),
    )
    anonymous_blocked = _probe_anonymous_401(f"{base}/v1/documents/jobs") if api_key else None
    metrics_anonymous_blocked = _probe_anonymous_401(f"{base}/metrics") if api_key else None

    ok_submit = _post_multipart_pdf(
        f"{base}/v1/documents/jobs",
        "accept_ok.pdf",
        SAMPLE_PDF,
        headers=auth_headers,
    )
    ok_final = _wait_terminal(base, str(ok_submit["job_id"]), headers=auth_headers)
    pmd_text = _get_text(
        f"{base}/v1/documents/jobs/{ok_submit['job_id']}/artifacts/portable_markdown",
        headers=auth_headers,
    )
    if admin_api_key:
        metrics_text = _get_text(f"{base}/metrics", headers=admin_headers)
        metrics_ok = "document_jobs_submitted_total" in metrics_text and (metrics_anonymous_blocked is True)
    elif api_key:
        metrics_ok = metrics_anonymous_blocked is True
    else:
        metrics_text = _get_text(f"{base}/metrics")
        metrics_ok = "document_jobs_submitted_total" in metrics_text

    bad_pdf = b"%PDF-1.7\n<< /S /Java#53cript >>\n%%EOF\n"
    bad_submit = _post_multipart_pdf(
        f"{base}/v1/documents/jobs",
        "accept_bad.pdf",
        bad_pdf,
        headers=auth_headers,
    )
    bad_final = _wait_terminal(base, str(bad_submit["job_id"]), headers=auth_headers)

    auth_ok = anonymous_blocked is True if api_key else True
    passed = (
        health.get("status") == "ok"
        and ready.get("ready") is True
        and capabilities_ok
        and auth_ok
        and ok_final.get("state") == "succeeded"
        and pmd_text.startswith("---\n")
        and 'pmd_version: "pmd.v1"' in pmd_text
        and metrics_ok
        and bad_final.get("state") == "rejected"
        and bad_final.get("has_repro_bundle") is True
    )
    return {
        "passed": passed,
        "health": health,
        "ready": ready,
        "capabilities_verified": capabilities_info,
        "zero_trust_anonymous_401_verified": anonymous_blocked,
        "metrics_anonymous_401_verified": metrics_anonymous_blocked,
        "happy_path_job": {
            "job_id": ok_final.get("job_id"),
            "state": ok_final.get("state"),
            "pmd_length": len(pmd_text),
        },
        "metrics_ok": metrics_ok,
        "security_block_job": {
            "job_id": bad_final.get("job_id"),
            "state": bad_final.get("state"),
            "error_code": bad_final.get("error_code"),
            "has_repro_bundle": bad_final.get("has_repro_bundle"),
        },
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="배포 후 현장 검수 도구")
    parser.add_argument("--url", default="http://127.0.0.1:8000", help="게이트웨이 기본 URL")
    parser.add_argument(
        "--api-key",
        default=os.environ.get("MEDIA_ORCH_ACCEPTANCE_API_KEY", ""),
        help="제로 트러스트 인증 검수용 X-API-Key (미지정 시 환경 변수 MEDIA_ORCH_ACCEPTANCE_API_KEY 참조)",
    )
    parser.add_argument(
        "--admin-api-key",
        default=os.environ.get("MEDIA_ORCH_ACCEPTANCE_ADMIN_API_KEY", ""),
        help="관리자 /metrics 검수용 X-API-Key (미지정 시 MEDIA_ORCH_ACCEPTANCE_ADMIN_API_KEY 참조)",
    )
    parser.add_argument(
        "--expected-env",
        default=os.environ.get("MEDIA_ORCH_ACCEPTANCE_EXPECTED_ENV", ""),
        help="기대 실행 환경(production 또는 development) — 기능 플래그·X-Robots-Tag·403 격리 검증",
    )
    args = parser.parse_args(argv)
    if not args.url.startswith(("http://", "https://")):
        print("URL은 http:// 또는 https://로 시작해야 합니다.", file=sys.stderr)
        return 2
    report = run_acceptance(
        args.url,
        api_key=args.api_key,
        admin_api_key=args.admin_api_key,
        expected_env=args.expected_env,
    )
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())

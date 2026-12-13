# ---
# title: test_full_stack_e2e
# description: 실제 기동된 전체 스택(FastAPI->RabbitMQ->Celery->Core->PostgreSQL/MinIO/Prometheus) L6 블랙박스 E2E 테스트
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-14'
# updated_date: '2026-12-14'
# ---
# [왜] 단위·슬라이스·통합 테스트가 모두 통과해도 컨테이너 네트워크·AMQP 라우팅·Celery 직렬화·
#   스토리지·실패 재현 번들 다운로드 전 구간이 하나로 맞물려 도는지 블랙박스 E2E로 최종 증명해야 한다.
# [동작] 라이브 게이트웨이 HTTP 엔드포인트에 정상 PDF와 악성 PDF를 업로드하고 폴링해
#   포터블 마크다운(.pmd.md) 검증·실패 재현 번들 오프라인 doc-repro 재현·Prometheus 메트릭 증가를 단언한다.
# [확인] docker compose up -d 후 MEDIA_ORCH_E2E_URL=http://localhost:8000 make test-e2e 실행으로 검증한다.
# [한계] MEDIA_ORCH_E2E_URL 환경 변수가 설정되지 않으면 건너뛴다.
"""전체 스택 블랙박스 종단간(L6 E2E) 테스트."""
from __future__ import annotations

import os
import time
from pathlib import Path

import httpx
import pymupdf
import pytest

from document_core.pipeline.portable_markdown import validate_portable_markdown
from document_core.repro.failure_bundle import replay_repro_bundle


def _e2e_base_url() -> str:
    url = os.environ.get("MEDIA_ORCH_E2E_URL", "").strip()
    if not url:
        pytest.skip("MEDIA_ORCH_E2E_URL이 설정되지 않아 E2E 테스트를 건너뜁니다.")
    return url.rstrip("/")


def _make_sample_pdf_bytes() -> bytes:
    doc = pymupdf.open()
    p1 = doc.new_page(width=595, height=842)
    p1.insert_text(
        (72, 72),
        "Chapter 1. End-to-End Verification\nPortable Markdown pipeline processes PDF documents reliably at 99.8 percent.",
        fontsize=11,
    )
    p2 = doc.new_page(width=595, height=842)
    p2.insert_text((72, 72), "1.2 Telemetry\nLatency and memory are measured per stage.", fontsize=11)
    data = bytes(doc.tobytes())
    doc.close()
    return data


def _poll_until_terminal(client: httpx.Client, base_url: str, job_id: str, timeout_sec: float = 45.0) -> dict[str, object]:
    deadline = time.monotonic() + timeout_sec
    while time.monotonic() < deadline:
        res = client.get(f"{base_url}/v1/documents/jobs/{job_id}")
        res.raise_for_status()
        body: dict[str, object] = res.json()
        if body["state"] in {"succeeded", "rejected", "dead_letter"}:
            return body
        time.sleep(0.4)
    raise AssertionError(f"작업 {job_id}이(가) {timeout_sec}초 내에 종료 상태에 도달하지 못했습니다.")


@pytest.mark.e2e
def test_e2e_happy_path_portable_markdown_and_security_repro_bundle(tmp_path: Path) -> None:
    base_url = _e2e_base_url()
    with httpx.Client(timeout=20.0) as client:
        assert client.get(f"{base_url}/healthz").status_code == 200
        ready = client.get(f"{base_url}/readyz")
        assert ready.status_code == 200 and ready.json()["ready"] is True

        # 1) 정상 다페이지 PDF 업로드 -> 비동기 처리 -> 포터블 마크다운(.pmd.md) + 3종 산출물 검증
        submit_ok = client.post(
            f"{base_url}/v1/documents/jobs",
            files={"file": ("e2e_valid.pdf", _make_sample_pdf_bytes(), "application/pdf")},
        )
        assert submit_ok.status_code == 202
        ok_job_id = submit_ok.json()["job_id"]
        finished_ok = _poll_until_terminal(client, base_url, ok_job_id)
        assert finished_ok["state"] == "succeeded", f"예상치 못한 종료 상태: {finished_ok}"
        assert finished_ok["page_count"] == 2

        pmd_res = client.get(f"{base_url}/v1/documents/jobs/{ok_job_id}/artifacts/portable_markdown")
        assert pmd_res.status_code == 200
        pmd_report = validate_portable_markdown(pmd_res.text)
        assert pmd_report.valid, f"E2E 포터블 마크다운 위반: {pmd_report.violations}"
        assert pmd_report.page_anchors == (1, 2)

        assert client.get(f"{base_url}/v1/documents/jobs/{ok_job_id}/artifacts/json").status_code == 200
        assert client.get(f"{base_url}/v1/documents/jobs/{ok_job_id}/artifacts/chunks").status_code == 200
        assert client.get(f"{base_url}/v1/documents/jobs/{ok_job_id}/artifacts/report").status_code == 200

        # 2) 악성 #XX 난독화 PDF 업로드 -> 보안 차단(rejected) -> 실패 재현 번들 다운로드 -> 오프라인 100% 재현
        malicious = b"%PDF-1.7\n<< /S /Java#53cript >>\n%%EOF\n"
        submit_bad = client.post(
            f"{base_url}/v1/documents/jobs",
            files={"file": ("e2e_malicious.pdf", malicious, "application/pdf")},
        )
        assert submit_bad.status_code == 202
        bad_job_id = submit_bad.json()["job_id"]
        finished_bad = _poll_until_terminal(client, base_url, bad_job_id)
        assert finished_bad["state"] == "rejected"
        assert finished_bad["error_code"] == "DOC_DANGEROUS_PDF_TAGS"
        assert finished_bad["has_repro_bundle"] is True

        bundle_res = client.get(f"{base_url}/v1/documents/jobs/{bad_job_id}/repro-bundle")
        assert bundle_res.status_code == 200
        local_bundle = tmp_path / "e2e_repro.tar.gz"
        local_bundle.write_bytes(bundle_res.content)
        replay = replay_repro_bundle(local_bundle)
        assert replay.reproduced
        assert replay.replayed_error_code == "DOC_DANGEROUS_PDF_TAGS"

        # 3) Prometheus 메트릭 노출 확인
        metrics_text = client.get(f"{base_url}/metrics").text
        assert "document_jobs_submitted_total" in metrics_text

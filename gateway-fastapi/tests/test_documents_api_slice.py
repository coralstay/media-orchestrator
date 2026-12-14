# ---
# title: test_documents_api_slice
# description: RFC 9110/9111/9457/8288·리처드슨 Level 3·조건부 GET(304)·If-Match(412)·제로 트러스트 인증 분리 L3 슬라이스 테스트
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-14'
# updated_date: '2026-12-14'
# ---
# [왜] RabbitMQ·PostgreSQL 컨테이너 없이도 외부 HTTP 계층의 REST/RFC 표준 준수(Location, Link, ETag,
#   If-None-Match 304, If-Match 412, RFC 9457 application/problem+json, 멱등 페이로드 충돌 422,
#   역할 분리 인증 401/403, HTTP/3 Alt-Svc)를 밀리초 단위로 검증한다.
# [동작] 메모리 SQLite(3NF) + LocalFilesystemStorage + InMemoryTaskDispatcher를 create_app()에 주입해 검증한다.
# [확인] make test-slice (.venv/bin/pytest -m slice) 실행으로 검증한다.
# [한계] 실제 RabbitMQ AMQP 전송과 PostgreSQL 행 잠금은 L5 통합 및 L6 E2E 테스트가 검증한다.
"""gateway-fastapi HTTP/REST 표준 준수 L3 슬라이스 테스트."""
from __future__ import annotations

import hashlib
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from gateway_fastapi.app import create_app
from gateway_fastapi.http_standards import PROBLEM_JSON_MEDIA_TYPE
from gateway_fastapi.routes.documents import GatewayContainer
from gateway_fastapi.task_dispatcher import InMemoryTaskDispatcher
from media_contracts.document.v1 import DocumentJobState, ErrorCategory, OutputFormat, PageQualitySummary
from media_platform.db.repository import ArtifactRecord, DocumentJobRepository, create_db_engine, create_session_factory
from media_platform.settings import AuthMode, PlatformSettings
from media_platform.storage import LocalFilesystemStorage


def _build_slice_client(
    tmp_path: Path,
    *,
    max_upload_bytes: int = 1024 * 1024,
    auth_mode: AuthMode = AuthMode.OPTIONAL,
    client_api_keys: str = "",
    admin_api_keys: str = "",
    http3_alt_svc: str = 'h3=":443"; ma=86400',
) -> tuple[TestClient, GatewayContainer, InMemoryTaskDispatcher]:
    settings = PlatformSettings(
        environment="test",
        database_url=f"sqlite:///{tmp_path / 'slice.db'}",
        local_storage_dir=tmp_path / "storage",
        max_upload_bytes=max_upload_bytes,
        auth_mode=auth_mode,
        client_api_keys=client_api_keys,
        admin_api_keys=admin_api_keys,
        http3_alt_svc=http3_alt_svc,
    )
    repo = DocumentJobRepository(create_session_factory(create_db_engine(settings.database_url)))
    repo.ensure_schema()
    storage = LocalFilesystemStorage(settings.local_storage_dir)
    dispatcher = InMemoryTaskDispatcher()
    container = GatewayContainer(settings=settings, repo=repo, storage=storage, dispatcher=dispatcher)
    app = create_app(container)
    return TestClient(app), container, dispatcher


@pytest.mark.slice
def test_submit_hateoas_idempotency_conflict_and_http3_headers(tmp_path: Path) -> None:
    client, _, dispatcher = _build_slice_client(tmp_path)
    pdf_a = b"%PDF-1.7\n1 0 obj\n<< /Type /Catalog >>\nendobj\n%%EOF\n"
    pdf_b = b"%PDF-1.7\n1 0 obj\n<< /Type /Catalog /Lang (ko) >>\nendobj\n%%EOF\n"

    # /v1 하이퍼미디어 루트 및 HTTP/3 Alt-Svc 광고 확인
    root = client.get("/v1")
    assert root.status_code == 200
    assert 'h3=":443"' in root.headers["Alt-Svc"]
    assert 'rel="collection"' in root.headers["Link"]
    assert "HTTP/3" in root.json()["protocols"]

    res1 = client.post(
        "/v1/documents/jobs",
        files={"file": ("contract.pdf", pdf_a, "application/pdf")},
        headers={"Idempotency-Key": "req-key-001", "X-Trace-Id": "trace-slice-1"},
    )
    assert res1.status_code == 202
    assert res1.headers["X-Trace-Id"] == "trace-slice-1"
    assert res1.headers["X-Content-Type-Options"] == "nosniff"
    assert res1.headers["X-Frame-Options"] == "DENY"
    assert res1.headers["Referrer-Policy"] == "no-referrer"
    body1 = res1.json()
    assert res1.headers["Location"] == f"/v1/documents/jobs/{body1['job_id']}"
    assert 'rel="self"' in res1.headers["Link"]
    assert body1["links"]["self"]["href"] == f"/v1/documents/jobs/{body1['job_id']}"
    assert body1["etag"] == res1.headers["ETag"]
    assert len(dispatcher.dispatched) == 1

    # 동일 Idempotency-Key + 동일 페이로드 -> 멱등 재응답
    res2 = client.post(
        "/v1/documents/jobs",
        files={"file": ("contract.pdf", pdf_a, "application/pdf")},
        headers={"Idempotency-Key": "req-key-001"},
    )
    assert res2.status_code == 202
    assert res2.headers.get("X-Idempotent-Replay") == "true"
    assert res2.json()["job_id"] == body1["job_id"]
    assert len(dispatcher.dispatched) == 1

    # 동일 Idempotency-Key + 다른 페이로드 -> RFC 9457 422 차단(HTTP/3 0-RTT 오용 방지)
    mismatch = client.post(
        "/v1/documents/jobs",
        files={"file": ("other.pdf", pdf_b, "application/pdf")},
        headers={"Idempotency-Key": "req-key-001"},
    )
    assert mismatch.status_code == 422
    assert mismatch.headers["content-type"].startswith(PROBLEM_JSON_MEDIA_TYPE)
    assert mismatch.json()["error_code"] == "DOC_IDEMPOTENCY_PAYLOAD_MISMATCH"


@pytest.mark.slice
def test_rfc9457_validation_errors_and_ops_endpoints(tmp_path: Path) -> None:
    client, _, _ = _build_slice_client(tmp_path, max_upload_bytes=1024)

    empty_res = client.post("/v1/documents/jobs", files={"file": ("empty.pdf", b"", "application/pdf")})
    assert empty_res.status_code == 400
    assert empty_res.headers["content-type"].startswith(PROBLEM_JSON_MEDIA_TYPE)
    assert empty_res.json()["error_code"] == "DOC_EMPTY_FILE"
    assert empty_res.json()["status"] == 400

    spoof_res = client.post("/v1/documents/jobs", files={"file": ("fake.pdf", b"<html>nope</html>", "application/pdf")})
    assert spoof_res.status_code == 422
    assert spoof_res.headers["content-type"].startswith(PROBLEM_JSON_MEDIA_TYPE)
    assert spoof_res.json()["error_code"] == "DOC_INVALID_PDF_MAGIC"

    big_res = client.post(
        "/v1/documents/jobs",
        files={"file": ("huge.pdf", b"%PDF-1.7\n" + (b"x" * 2048), "application/pdf")},
    )
    assert big_res.status_code == 413
    assert big_res.json()["error_code"] == "DOC_FILE_TOO_LARGE"

    assert client.get("/healthz").status_code == 200
    ready = client.get("/readyz")
    assert ready.status_code == 200 and ready.json()["ready"] is True
    assert "document_jobs_submitted_total" in client.get("/metrics").text


@pytest.mark.slice
def test_conditional_get_304_immutable_artifacts_and_if_match_412(tmp_path: Path) -> None:
    client, container, dispatcher = _build_slice_client(tmp_path)
    pdf_bytes = b"%PDF-1.7\n1 0 obj\n<< /Type /Catalog >>\nendobj\n%%EOF\n"

    submit = client.post("/v1/documents/jobs", files={"file": ("doc.pdf", pdf_bytes, "application/pdf")})
    job_id = submit.json()["job_id"]

    # 조건부 GET(RFC 9110 If-None-Match -> 304 Not Modified)
    get_res = client.get(f"/v1/documents/jobs/{job_id}")
    assert get_res.status_code == 200
    etag = get_res.headers["ETag"]
    assert "Last-Modified" in get_res.headers
    assert get_res.headers["Cache-Control"] == "private, no-cache"

    not_modified = client.get(f"/v1/documents/jobs/{job_id}", headers={"If-None-Match": etag})
    assert not_modified.status_code == 304
    assert not_modified.content == b""

    # 성공 산출물(3NF document_artifacts) 불변 캐시 + 강한 SHA-256 ETag -> 304 검증
    pmd_bytes = b'---\npmd_version: "pmd.v1"\n---\n\n<!-- page:1 -->\nHello\n'
    pmd_key = f"documents/{job_id}/artifacts/document.pmd.md"
    container.storage.put_bytes(pmd_key, pmd_bytes)
    container.repo.transition_state(job_id, DocumentJobState.EXTRACTING)
    container.repo.record_success(
        job_id,
        engine_version="0.1.0",
        pages=[PageQualitySummary(page_number=1, passed=True)],
        artifacts=[
            ArtifactRecord(
                output_format=OutputFormat.PORTABLE_MARKDOWN,
                storage_key=pmd_key,
                media_type="text/markdown; charset=utf-8",
                sha256=hashlib.sha256(pmd_bytes).hexdigest(),
                size_bytes=len(pmd_bytes),
            )
        ],
        total_duration_ms=42.0,
        peak_rss_mb=85.0,
    )
    dl = client.get(f"/v1/documents/jobs/{job_id}/artifacts/portable_markdown")
    assert dl.status_code == 200
    assert "immutable" in dl.headers["Cache-Control"]
    assert 'rel="up"' in dl.headers["Link"]
    art_etag = dl.headers["ETag"]
    assert client.get(
        f"/v1/documents/jobs/{job_id}/artifacts/portable_markdown",
        headers={"If-None-Match": art_etag},
    ).status_code == 304

    # 완료 작업 redrive 거부(409 RFC 9457)
    conflict = client.post(f"/v1/documents/jobs/{job_id}/redrive")
    assert conflict.status_code == 409
    assert conflict.headers["content-type"].startswith(PROBLEM_JSON_MEDIA_TYPE)

    # DLQ 작업 If-Match 업데이트 손실 방지(412 -> 일치 시 200) + 실패 재현 번들 다운로드
    submit2 = client.post("/v1/documents/jobs", files={"file": ("bad.pdf", pdf_bytes, "application/pdf")})
    job_id2 = submit2.json()["job_id"]
    repro_key = f"documents/{job_id2}/repro/repro.tar.gz"
    container.storage.put_bytes(repro_key, b"fake-tar-gz-bytes")
    container.repo.record_repro_bundle(
        job_id=job_id2,
        storage_key=repro_key,
        failed_stage="extract",
        error_category=ErrorCategory.PERMANENT,
        error_code="DOC_CORRUPTED_INPUT",
    )
    container.repo.transition_state(job_id2, DocumentJobState.DEAD_LETTER)

    # RFC 8288 컬렉션 페이지네이션 Link 헤더 검증(총 2건, limit=1)
    page1 = client.get("/v1/documents/jobs?limit=1&offset=0")
    assert page1.status_code == 200
    assert page1.json()["total_count"] == 2
    assert 'rel="next"' in page1.headers["Link"]

    dlq_res = client.get(f"/v1/documents/jobs/{job_id2}")
    dlq_etag = dlq_res.headers["ETag"]
    assert "redrive" in dlq_res.json()["links"]

    repro_dl = client.get(f"/v1/documents/jobs/{job_id2}/repro-bundle")
    assert repro_dl.status_code == 200 and repro_dl.content == b"fake-tar-gz-bytes"

    # 오래된 ETag로 If-Match 요청 -> 412 Precondition Failed
    stale = client.post(f"/v1/documents/jobs/{job_id2}/redrive", headers={"If-Match": '"stale-etag"'})
    assert stale.status_code == 412
    assert stale.headers["content-type"].startswith(PROBLEM_JSON_MEDIA_TYPE)
    assert stale.json()["error_code"] == "DOC_ETAG_PRECONDITION_FAILED"

    # 최신 ETag로 If-Match 요청 -> 200 OK 및 ETag 버전 증가
    redrive_res = client.post(f"/v1/documents/jobs/{job_id2}/redrive", headers={"If-Match": dlq_etag})
    assert redrive_res.status_code == 200
    assert redrive_res.json()["state"] == "queued"
    assert redrive_res.headers["ETag"] != dlq_etag
    assert dispatcher.dispatched[-1][0] == job_id2


@pytest.mark.slice
def test_zero_trust_client_vs_admin_auth_separation(tmp_path: Path) -> None:
    client, container, _ = _build_slice_client(
        tmp_path,
        auth_mode=AuthMode.REQUIRED,
        client_api_keys="client-key-alpha",
        admin_api_keys="admin-key-omega",
    )
    pdf_bytes = b"%PDF-1.7\n1 0 obj\n<< /Type /Catalog >>\nendobj\n%%EOF\n"

    # 1) 익명 요청 -> 401 + WWW-Authenticate
    anon = client.get("/v1/documents/jobs")
    assert anon.status_code == 401
    assert "WWW-Authenticate" in anon.headers
    assert anon.headers["content-type"].startswith(PROBLEM_JSON_MEDIA_TYPE)

    # 2) 일반 클라이언트 키 -> 제출·조회 허용(202), 관리자 전용 /redrive 차단(403)
    submit = client.post(
        "/v1/documents/jobs",
        files={"file": ("auth.pdf", pdf_bytes, "application/pdf")},
        headers={"X-API-Key": "client-key-alpha"},
    )
    assert submit.status_code == 202
    job_id = submit.json()["job_id"]
    container.repo.transition_state(job_id, DocumentJobState.DEAD_LETTER)

    forbidden = client.post(
        f"/v1/documents/jobs/{job_id}/redrive",
        headers={"Authorization": "Bearer client-key-alpha"},
    )
    assert forbidden.status_code == 403
    assert forbidden.json()["error_code"] == "AUTH_ADMIN_ROLE_REQUIRED"

    # 3) 관리자 키 -> /redrive 허용(200) 및 /metrics 역할 분리 검증
    assert client.get("/metrics").status_code == 401
    assert client.get("/metrics", headers={"X-API-Key": "client-key-alpha"}).status_code == 403
    assert client.get("/metrics", headers={"X-API-Key": "admin-key-omega"}).status_code == 200

    # 4) 비관리자 클라이언트의 악성 PDF 검사 우회 시도 차단(403)
    bypass = client.post(
        "/v1/documents/jobs",
        files={"file": ("bypass.pdf", pdf_bytes, "application/pdf")},
        data={"reject_dangerous_pdf": "false"},
        headers={"X-API-Key": "client-key-alpha"},
    )
    assert bypass.status_code == 403
    assert bypass.json()["error_code"] == "DOC_UNSAFE_PDF_POLICY_LOCKED"

    # 5) Starlette 404/405도 RFC 9457 application/problem+json 반환
    missing_route = client.get("/v1/does-not-exist")
    assert missing_route.status_code == 404
    assert missing_route.headers["content-type"].startswith(PROBLEM_JSON_MEDIA_TYPE)

    allowed = client.post(
        f"/v1/documents/jobs/{job_id}/redrive",
        headers={"Authorization": "Bearer admin-key-omega"},
    )
    assert allowed.status_code == 200
    assert allowed.json()["state"] == "queued"
    container.repo.dispose()


@pytest.mark.slice
def test_public_v1_health_inline_dispatcher_and_gcs_least_privilege_healthcheck(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import subprocess
    import sys

    from gateway_fastapi.task_dispatcher import InlineSubprocessTaskDispatcher
    from media_platform.storage import GcsStorage

    client, _, _ = _build_slice_client(tmp_path)
    health_resp = client.get("/v1/health")
    assert health_resp.status_code == 200
    assert health_resp.json() == {"status": "ok"}

    spawned: list[tuple[list[str], bool]] = []

    def _fake_popen(cmd: list[str], *, close_fds: bool = False) -> object:
        spawned.append((cmd, close_fds))
        return object()

    monkeypatch.setattr(subprocess, "Popen", _fake_popen)
    task_id = InlineSubprocessTaskDispatcher().enqueue_document_job(
        job_id="doc_inline_1",
        trace_id="trace_inline_1",
    )
    assert task_id.startswith("inline-")
    assert spawned == [([sys.executable, "-m", "document_worker.inline_job_runner", "doc_inline_1", "trace_inline_1"], True)]

    class _FakeGcsClient:
        def __init__(self, *, should_fail: bool = False) -> None:
            self.should_fail = should_fail
            self.calls: list[tuple[object, int]] = []

        def list_blobs(self, bucket: object, *, max_results: int = 1) -> list[object]:
            self.calls.append((bucket, max_results))
            if self.should_fail:
                raise RuntimeError("forbidden")
            return []

    ok_gcs = GcsStorage.__new__(GcsStorage)
    ok_client = _FakeGcsClient(should_fail=False)
    ok_gcs._client = ok_client
    ok_gcs._bucket = "demo-bucket"
    assert ok_gcs.healthcheck() is True
    assert ok_client.calls == [("demo-bucket", 1)]

    bad_gcs = GcsStorage.__new__(GcsStorage)
    bad_gcs._client = _FakeGcsClient(should_fail=True)
    bad_gcs._bucket = "demo-bucket"
    assert bad_gcs.healthcheck() is False


@pytest.mark.slice
def test_sliding_window_rate_limit_enforces_429_and_exempts_health(tmp_path: Path) -> None:
    settings = PlatformSettings(
        environment="test",
        database_url=f"sqlite:///{tmp_path / 'rate.db'}",
        local_storage_dir=tmp_path / "rate_storage",
        rate_limit_requests_per_minute=2,
    )
    repo = DocumentJobRepository(create_session_factory(create_db_engine(settings.database_url)))
    repo.ensure_schema()
    container = GatewayContainer(
        settings=settings,
        repo=repo,
        storage=LocalFilesystemStorage(settings.local_storage_dir),
        dispatcher=InMemoryTaskDispatcher(),
    )
    client = TestClient(create_app(container))

    r1 = client.get("/v1/documents/jobs", headers={"X-Forwarded-For": "203.0.113.10"})
    assert r1.status_code == 200
    assert r1.headers["x-ratelimit-limit"] == "2"
    assert r1.headers["x-ratelimit-remaining"] == "1"

    r2 = client.get("/v1/documents/jobs", headers={"X-Forwarded-For": "203.0.113.10"})
    assert r2.status_code == 200
    assert r2.headers["x-ratelimit-remaining"] == "0"

    r3 = client.get("/v1/documents/jobs", headers={"X-Forwarded-For": "203.0.113.10"})
    assert r3.status_code == 429
    assert r3.headers["content-type"].startswith(PROBLEM_JSON_MEDIA_TYPE)
    assert int(r3.headers["retry-after"]) >= 1
    assert r3.json()["error_code"] == "RATE_LIMIT_EXCEEDED"

    # 다른 IP는 독립 버킷, /v1/health는 속도 제한 면제, 위조된 좌측 XFF·가짜 API 키로 우회 불가
    spoof_xff = client.get(
        "/v1/documents/jobs",
        headers={"X-Forwarded-For": "198.51.100.77, 203.0.113.10", "X-API-Key": "forged-random-key"},
    )
    assert spoof_xff.status_code == 429
    assert client.get("/v1/documents/jobs", headers={"X-Forwarded-For": "203.0.113.11"}).status_code == 200
    assert client.get("/v1/health", headers={"X-Forwarded-For": "203.0.113.10"}).status_code == 200
    container.repo.dispose()


@pytest.mark.slice
def test_frontend_static_ui_root_serves_html_with_csp_when_dist_present(tmp_path: Path) -> None:
    dist_dir = tmp_path / "dist"
    (dist_dir / "assets").mkdir(parents=True)
    (dist_dir / "index.html").write_text("<!doctype html><html><body>PDF Studio</body></html>", encoding="utf-8")
    (dist_dir / "assets" / "app.js").write_text("console.log('ok');", encoding="utf-8")

    settings = PlatformSettings(
        environment="test",
        database_url=f"sqlite:///{tmp_path / 'ui.db'}",
        local_storage_dir=tmp_path / "ui_storage",
        frontend_dist_dir=dist_dir,
    )
    repo = DocumentJobRepository(create_session_factory(create_db_engine(settings.database_url)))
    repo.ensure_schema()
    container = GatewayContainer(
        settings=settings,
        repo=repo,
        storage=LocalFilesystemStorage(settings.local_storage_dir),
        dispatcher=InMemoryTaskDispatcher(),
    )
    client = TestClient(create_app(container))

    root_resp = client.get("/")
    assert root_resp.status_code == 200
    assert "PDF Studio" in root_resp.text
    assert "default-src 'self'" in root_resp.headers["content-security-policy"]
    assert "strict-transport-security" not in root_resp.headers
    assert client.get("/assets/app.js").status_code == 200

    # HTTPS 프록시(Cloud Run / Caddy) 경유 시 RFC 6797 HSTS 헤더 및 HEAD / (RFC 9110) 검증
    https_resp = client.get("/", headers={"X-Forwarded-Proto": "https"})
    assert https_resp.status_code == 200
    assert "max-age=31536000" in https_resp.headers["strict-transport-security"]
    assert client.head("/").status_code == 200
    container.repo.dispose()

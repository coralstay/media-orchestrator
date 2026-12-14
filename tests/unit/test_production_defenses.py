# ---
# title: test_production_defenses
# description: 실무 10대 장애 방어(회로 차단기·좀비 회수·ShedLock·CleanupBudget·PDF 폭탄·로그 마스킹·관리자 감사) 검증 테스트
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-14'
# updated_date: '2026-12-14'
# ---
# [왜] 실무에서 자주 발생하는 연쇄 장애·좀비 작업·비밀 유출·감사 누락 방어 코드가 실제로 동작함을 단언으로 보증한다.
# [동작] 회로 차단기, PDF 압축 폭탄, 로그 마스킹, 분산 잠금 경합, 좀비 회수, 보존기간 정리, 관리자 감사 API를 검증한다.
# [확인] make test-unit 및 make test-slice로 검증한다.
# [한계] 다중 프로세스 PostgreSQL 잠금 경합은 tests/integration에서 별도 실측한다.
"""실무 장애 방어 메커니즘(회로 차단기·좀비 회수·ShedLock·로그 마스킹·관리자 감사) 테스트."""
from __future__ import annotations

import hashlib
import threading
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from document_core.ingestion.preflight import run_pdf_preflight
from document_core.shared.errors import InferenceBoundaryError, ResourceLimitError
from document_core.vlm.vllm_client import VllmCircuitBreaker, VllmOpenAiClient
from gateway_fastapi.app import create_app
from gateway_fastapi.routes.documents import GatewayContainer
from gateway_fastapi.task_dispatcher import InMemoryTaskDispatcher
from media_contracts.document.v1 import DocumentJobState, DocumentProcessingOptions
from media_platform.db.maintenance import CleanupBudget, DistributedLockService, MaintenanceService
from media_platform.db.models import DocumentJobRow
from media_platform.db.repository import DocumentJobRepository, NewDocumentJob, create_db_engine, create_session_factory
from media_platform.observability import redact_sensitive_event
from media_platform.settings import AuthMode, PlatformSettings
from media_platform.storage import LocalFilesystemStorage


@pytest.mark.unit
def test_vllm_circuit_breaker_opens_fails_fast_and_recovers() -> None:
    calls = {"count": 0}
    should_fail = {"flag": True}

    def _handler(_request: httpx.Request) -> httpx.Response:
        calls["count"] += 1
        if should_fail["flag"]:
            return httpx.Response(503, text="gpu overloaded")
        return httpx.Response(
            200,
            json={"choices": [{"message": {"content": "ok"}}], "usage": {"prompt_tokens": 5, "completion_tokens": 2}},
        )

    breaker = VllmCircuitBreaker(failure_threshold=2, recovery_timeout_seconds=0.15)
    client = VllmOpenAiClient(transport=httpx.MockTransport(_handler), circuit_breaker=breaker)

    # 1~2회 연속 503 -> 회로 OPEN
    for _ in range(2):
        with pytest.raises(InferenceBoundaryError) as exc_info:
            client.call_prompt("hello")
        assert exc_info.value.error_code == "VLM_HTTP_503"
    assert breaker.state == "open"
    assert calls["count"] == 2

    # 3회차: 네트워크 호출 없이 즉시 VLM_CIRCUIT_OPEN 차단(Fail-Fast)
    with pytest.raises(InferenceBoundaryError) as open_exc:
        client.call_prompt("hello")
    assert open_exc.value.error_code == "VLM_CIRCUIT_OPEN"
    assert calls["count"] == 2

    # 쿨다운 경과 -> HALF_OPEN 탐침 성공 -> CLOSED 복구
    time.sleep(0.18)
    assert breaker.state == "half_open"
    should_fail["flag"] = False
    result = client.call_prompt("hello")
    assert result.text == "ok"
    assert breaker.state == "closed"


@pytest.mark.unit
def test_preflight_blocks_pdf_decompression_bomb(tmp_path: Path) -> None:
    bomb = tmp_path / "bomb.pdf"
    bomb.write_bytes(
        b"%PDF-1.7\n1 0 obj\n<< /Filter [/FlateDecode /FlateDecode /FlateDecode /FlateDecode /FlateDecode] >>\nendobj\n%%EOF\n"
    )
    with pytest.raises(ResourceLimitError) as exc_info:
        run_pdf_preflight(bomb, DocumentProcessingOptions())
    assert exc_info.value.error_code == "DOC_PDF_DECOMPRESSION_BOMB"


@pytest.mark.unit
def test_structured_log_redacts_secrets_and_bearer_tokens() -> None:
    event = {
        "event": "auth_debug",
        "job_id": "doc_123",
        "api_key": "super-secret-client-key",
        "password": "db-password-xyz",
        "headers": {"Authorization": "Bearer secret_jwt_token_999", "X-Trace-Id": "tr-1"},
        "detail": "failed with Bearer leaked_token_abc while calling upstream",
    }
    redacted = redact_sensitive_event(None, "info", dict(event))
    assert redacted["job_id"] == "doc_123"
    assert redacted["api_key"] == "[REDACTED]"
    assert redacted["password"] == "[REDACTED]"
    assert redacted["headers"]["Authorization"] == "[REDACTED]"
    assert redacted["headers"]["X-Trace-Id"] == "tr-1"
    assert "leaked_token_abc" not in redacted["detail"]
    assert "Bearer [REDACTED]" in redacted["detail"]


@pytest.mark.unit
def test_distributed_lock_shedlock_pattern_allows_single_winner_and_reacquire_after_expiry(tmp_path: Path) -> None:
    engine = create_db_engine(f"sqlite:///{tmp_path / 'locks.db'}")
    sf = create_session_factory(engine)
    DocumentJobRepository(sf).ensure_schema()
    locks = DistributedLockService(sf)

    barrier = threading.Barrier(4)
    winners: list[str] = []
    guard = threading.Lock()
    fixed_now = datetime(2026, 12, 14, 0, 0, 0, tzinfo=UTC)

    def _compete(worker_id: str) -> None:
        barrier.wait()
        if locks.try_acquire("reap-stale-jobs", owner=worker_id, ttl_seconds=60, now=fixed_now):
            with guard:
                winners.append(worker_id)

    threads = [threading.Thread(target=_compete, args=(f"worker-{i}",)) for i in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert len(winners) == 1
    # 만료 전 재획득 거부, 만료 후 다른 워커 획득 성공
    assert not locks.try_acquire("reap-stale-jobs", owner="worker-late", ttl_seconds=60, now=fixed_now + timedelta(seconds=30))
    assert locks.try_acquire("reap-stale-jobs", owner="worker-late", ttl_seconds=60, now=fixed_now + timedelta(seconds=61))
    locks.release("reap-stale-jobs", owner="worker-late", now=fixed_now + timedelta(seconds=62))
    assert locks.try_acquire("reap-stale-jobs", owner="worker-next", ttl_seconds=60, now=fixed_now + timedelta(seconds=63))
    engine.dispose()


@pytest.mark.unit
def test_maintenance_reaps_stale_zombie_jobs_and_purges_expired_jobs_within_budget(tmp_path: Path) -> None:
    engine = create_db_engine(f"sqlite:///{tmp_path / 'maint.db'}")
    sf = create_session_factory(engine)
    repo = DocumentJobRepository(sf)
    repo.ensure_schema()

    def _seed(job_id: str, state: DocumentJobState, updated_at: datetime) -> None:
        raw = f"%PDF-1.7 {job_id} %%EOF".encode()
        sha = hashlib.sha256(raw).hexdigest()
        repo.create_job(
            NewDocumentJob(
                job_id=job_id,
                trace_id=f"tr-{job_id}",
                source_filename=f"{job_id}.pdf",
                source_sha256=sha,
                source_size_bytes=len(raw),
                input_storage_key=f"documents/blobs/{sha[:2]}/{sha}.pdf",
                options=DocumentProcessingOptions(),
                initial_state=state,
            )
        )
        with sf() as session:
            row = session.get(DocumentJobRow, job_id)
            assert row is not None
            row.updated_at = updated_at
            session.commit()

    now = datetime(2026, 12, 14, 12, 0, 0, tzinfo=UTC)
    _seed("doc_zombie_1", DocumentJobState.EXTRACTING, now - timedelta(minutes=30))
    _seed("doc_zombie_2", DocumentJobState.VLM_STAGE1, now - timedelta(minutes=25))
    _seed("doc_active_ok", DocumentJobState.EXTRACTING, now - timedelta(minutes=2))
    _seed("doc_expired_done", DocumentJobState.SUCCEEDED, now - timedelta(days=120))
    _seed("doc_recent_done", DocumentJobState.SUCCEEDED, now - timedelta(days=10))

    maint = MaintenanceService(sf, owner="reaper-1")
    # 예산 1건 제한 -> 1건만 회수하고 budget_exhausted=True
    reap1 = maint.reap_stale_running_jobs(
        stale_after_seconds=600,
        budget=CleanupBudget(max_items=1, max_duration_seconds=10.0),
        now=now,
    )
    assert reap1.lock_acquired is True
    assert reap1.processed_count == 1
    assert reap1.budget_exhausted is True
    assert reap1.affected_job_ids == ("doc_zombie_1",)

    # 2회차에서 남은 좀비 1건 회수, 정상 실행 중인 doc_active_ok는 유지
    reap2 = maint.reap_stale_running_jobs(stale_after_seconds=600, now=now)
    assert reap2.affected_job_ids == ("doc_zombie_2",)
    zombie1 = repo.get_job("doc_zombie_1")
    active = repo.get_job("doc_active_ok")
    assert zombie1 is not None and zombie1.state == DocumentJobState.DEAD_LETTER.value
    assert zombie1.error_code == "WORKER_CRASH_STALE_REAPED"
    assert active is not None and active.state == DocumentJobState.EXTRACTING.value

    # 보존기간(90일) 경과 종료 작업만 정리
    purge = maint.purge_expired_terminal_jobs(retention_days=90, now=now)
    assert purge.affected_job_ids == ("doc_expired_done",)
    assert repo.get_job("doc_expired_done") is None
    assert repo.get_job("doc_recent_done") is not None

    # 감사 로그에 좀비 회수 + 보존기간 정리 이력이 모두 남았는지 확인
    audits = repo.list_admin_audit_logs(limit=10)
    actions = {entry.action for entry in audits}
    assert {"REAP_STALE_JOB", "PURGE_EXPIRED_JOBS"} <= actions
    engine.dispose()


@pytest.mark.slice
def test_admin_redrive_records_atomic_audit_log_and_exposes_admin_audit_endpoint(tmp_path: Path) -> None:
    settings = PlatformSettings(
        environment="test",
        database_url=f"sqlite:///{tmp_path / 'audit.db'}",
        local_storage_dir=tmp_path / "storage",
        auth_mode=AuthMode.REQUIRED,
        client_api_keys="client-k1",
        admin_api_keys="admin-k1",
    )
    repo = DocumentJobRepository(create_session_factory(create_db_engine(settings.database_url)))
    repo.ensure_schema()
    container = GatewayContainer(
        settings=settings,
        repo=repo,
        storage=LocalFilesystemStorage(settings.local_storage_dir),
        dispatcher=InMemoryTaskDispatcher(),
    )
    with TestClient(create_app(container)) as client:
        pdf = b"%PDF-1.7\n1 0 obj\n<< /Type /Catalog >>\nendobj\n%%EOF\n"
        submit = client.post(
            "/v1/documents/jobs",
            files={"file": ("audit.pdf", pdf, "application/pdf")},
            headers={"X-API-Key": "client-k1"},
        )
        assert submit.status_code == 202
        job_id = submit.json()["job_id"]
        repo.transition_state(job_id, DocumentJobState.DEAD_LETTER)

        # 일반 client 키는 /admin/audit-logs 조회 차단(403)
        assert client.get("/v1/documents/admin/audit-logs", headers={"X-API-Key": "client-k1"}).status_code == 403

        # admin 키로 /redrive 실행 시 동일 트랜잭션에 감사 로그 기록
        redrive = client.post(
            f"/v1/documents/jobs/{job_id}/redrive?reason=manual+recovery",
            headers={"X-API-Key": "admin-k1"},
        )
        assert redrive.status_code == 200

        audit_resp = client.get("/v1/documents/admin/audit-logs", headers={"X-API-Key": "admin-k1"})
        assert audit_resp.status_code == 200
        items = audit_resp.json()["items"]
        assert len(items) == 1
        assert items[0]["action"] == "REDRIVE_JOB"
        assert items[0]["target_id"] == job_id
        assert items[0]["actor_principal"].startswith("admin:")
        assert items[0]["reason"] == "manual recovery"

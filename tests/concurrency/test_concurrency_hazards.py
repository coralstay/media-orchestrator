# ---
# title: test_concurrency_hazards
# description: Barrier 기반 고강도 동시성 경합 테스트(멱등성 폭주·중복 PDF·If-Match 412·워커 중복 선점·오류 카탈로그·세마포어·원자 I/O)
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-14'
# updated_date: '2026-12-14'
# ---
# [왜] 순차 단위·슬라이스 테스트는 통과해도 실제 멀티스레드·다중 워커 동시 진입에서
#   TOCTOU UniqueViolation, Idempotency-Key 이중 적재, If-Match 업데이트 손실,
#   RabbitMQ 중복 전달로 인한 이중 실행·고아 시도 행, 파일 torn-read가 발생할 수 있다.
# [동작] threading.Barrier로 12~24개 스레드를 동일 시점에 동시 출발시켜 8대 동시성 불변식을 스트레스 검증한다.
# [확인] make test-slice (.venv/bin/pytest -v tests/concurrency/test_concurrency_hazards.py)로 검증한다.
# [한계] 실제 PostgreSQL SELECT FOR UPDATE 행 잠금 및 Redis Lua 스크립트 경합은 tests/integration에서 별도 실측한다.
"""고강도 멀티스레드 동시성 경합(Race Condition · Lost Update · TOCTOU) 검증 스위트."""
from __future__ import annotations

import hashlib
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pymupdf
import pytest
from fastapi.testclient import TestClient

from document_core.shared.atomic_io import file_lock
from document_worker.job_processor import DocumentJobProcessor
from document_worker.process_isolation import RedisConcurrencyLimiter
from gateway_fastapi.app import create_app
from gateway_fastapi.routes.documents import GatewayContainer
from gateway_fastapi.task_dispatcher import InMemoryTaskDispatcher
from media_contracts.document.v1 import DocumentJobState, DocumentProcessingOptions, ErrorCategory, VlmBackend
from media_platform.db.repository import (
    DocumentJobRepository,
    NewDocumentJob,
    create_db_engine,
    create_session_factory,
)
from media_platform.settings import PlatformSettings
from media_platform.storage import LocalFilesystemStorage


def _build_env(tmp_path: Path) -> tuple[TestClient, GatewayContainer, InMemoryTaskDispatcher]:
    settings = PlatformSettings(
        environment="test",
        database_url=f"sqlite:///{tmp_path / 'concurrency.db'}",
        local_storage_dir=tmp_path / "storage",
    )
    repo = DocumentJobRepository(create_session_factory(create_db_engine(settings.database_url)))
    repo.ensure_schema()
    storage = LocalFilesystemStorage(settings.local_storage_dir)
    dispatcher = InMemoryTaskDispatcher()
    container = GatewayContainer(settings=settings, repo=repo, storage=storage, dispatcher=dispatcher)
    app = create_app(container)
    return TestClient(app), container, dispatcher


def _make_valid_pdf_bytes(text: str) -> bytes:
    doc = pymupdf.open()
    page = doc.new_page(width=595, height=842)
    page.insert_text((72, 72), text, fontsize=11)
    data = bytes(doc.tobytes())
    doc.close()
    return data


@pytest.mark.slice
def test_concurrent_same_idempotency_key_storm_dispatches_exactly_once(tmp_path: Path) -> None:
    """케이스 1: 20개 스레드가 동일 Idempotency-Key로 동시 제출해도 500 0건·작업 1건·브로커 발행 1건만 발생한다."""
    client, container, dispatcher = _build_env(tmp_path)
    pdf = b"%PDF-1.7\n1 0 obj<< /Type /Catalog >>endobj\n%%EOF\n"
    workers = 20
    barrier = threading.Barrier(workers)

    def _fire(idx: int) -> tuple[int, str]:
        barrier.wait()
        res = client.post(
            "/v1/documents/jobs",
            files={"file": (f"dup_{idx}.pdf", pdf, "application/pdf")},
            headers={"Idempotency-Key": "storm-idem-key-001"},
        )
        return res.status_code, str(res.json().get("job_id", ""))

    with ThreadPoolExecutor(max_workers=workers) as pool:
        results = list(pool.map(_fire, range(workers)))

    assert all(code == 202 for code, _ in results), f"비정상 응답 발견: {results}"
    unique_job_ids = {jid for _, jid in results}
    assert len(unique_job_ids) == 1
    assert container.repo.count_jobs() == 1
    assert len(dispatcher.dispatched) == 1


@pytest.mark.slice
def test_concurrent_idempotency_key_payload_collision_rejects_mismatches_with_422(tmp_path: Path) -> None:
    """케이스 2: 동일 Idempotency-Key에 서로 다른 PDF 2종이 동시 진입하면 승리 페이로드만 202, 불일치는 전부 422다."""
    client, container, dispatcher = _build_env(tmp_path)
    pdf_a = b"%PDF-1.7\n1 0 obj<< /Type /Catalog /Title (A) >>endobj\n%%EOF\n"
    pdf_b = b"%PDF-1.7\n1 0 obj<< /Type /Catalog /Title (B) >>endobj\n%%EOF\n"
    workers = 12
    barrier = threading.Barrier(workers)

    def _fire(idx: int) -> tuple[str, int, str]:
        tag = "A" if idx % 2 == 0 else "B"
        payload = pdf_a if tag == "A" else pdf_b
        barrier.wait()
        res = client.post(
            "/v1/documents/jobs",
            files={"file": (f"doc_{tag}.pdf", payload, "application/pdf")},
            headers={"Idempotency-Key": "storm-conflict-key"},
        )
        body = res.json()
        return tag, res.status_code, str(body.get("job_id") or body.get("error_code"))

    with ThreadPoolExecutor(max_workers=workers) as pool:
        results = list(pool.map(_fire, range(workers)))

    accepted = [r for r in results if r[1] == 202]
    rejected = [r for r in results if r[1] == 422]
    assert len(accepted) == 6
    assert len(rejected) == 6
    assert len({r[0] for r in accepted}) == 1
    assert len({r[2] for r in accepted}) == 1
    assert all(r[2] == "DOC_IDEMPOTENCY_PAYLOAD_MISMATCH" for r in rejected)
    assert container.repo.count_jobs() == 1
    assert len(dispatcher.dispatched) == 1


@pytest.mark.slice
def test_concurrent_identical_pdf_uploads_upsert_source_document_without_integrity_error(tmp_path: Path) -> None:
    """케이스 3: 20개 스레드가 동일 SHA-256 PDF를 별도 작업으로 동시 제출해도 source_documents PK 경합이 0건이다."""
    client, container, dispatcher = _build_env(tmp_path)
    same_pdf = b"%PDF-1.7\n1 0 obj<< /Type /Catalog /Info (SameBlob) >>endobj\n%%EOF\n"
    workers = 20
    barrier = threading.Barrier(workers)

    def _fire(idx: int) -> tuple[int, str]:
        barrier.wait()
        res = client.post(
            "/v1/documents/jobs",
            files={"file": (f"same_{idx}.pdf", same_pdf, "application/pdf")},
        )
        return res.status_code, str(res.json().get("job_id", ""))

    with ThreadPoolExecutor(max_workers=workers) as pool:
        results = list(pool.map(_fire, range(workers)))

    assert all(code == 202 for code, _ in results), f"업로드 실패 발견: {results}"
    assert len({jid for _, jid in results}) == workers
    assert container.repo.count_jobs() == workers
    assert len(dispatcher.dispatched) == workers


@pytest.mark.slice
def test_concurrent_if_match_redrive_storm_allows_exactly_one_winner(tmp_path: Path) -> None:
    """케이스 4: 16명 관리자가 동일 If-Match ETag로 동시 redrive 시 정확히 1건만 200, 나머지 15건은 412다."""
    client, container, dispatcher = _build_env(tmp_path)
    pdf = b"%PDF-1.7\n1 0 obj<< /Type /Catalog >>endobj\n%%EOF\n"
    submit = client.post("/v1/documents/jobs", files={"file": ("dlq.pdf", pdf, "application/pdf")})
    job_id = submit.json()["job_id"]
    container.repo.transition_state(job_id, DocumentJobState.DEAD_LETTER)
    dlq_etag = client.get(f"/v1/documents/jobs/{job_id}").headers["ETag"]
    dispatched_before = len(dispatcher.dispatched)

    workers = 16
    barrier = threading.Barrier(workers)

    def _redrive(_idx: int) -> int:
        barrier.wait()
        res = client.post(f"/v1/documents/jobs/{job_id}/redrive", headers={"If-Match": dlq_etag})
        return res.status_code

    with ThreadPoolExecutor(max_workers=workers) as pool:
        codes = list(pool.map(_redrive, range(workers)))

    assert codes.count(200) == 1, f"정확히 1건만 성공해야 합니다: {codes}"
    assert codes.count(412) == workers - 1, f"나머지는 전부 412여야 합니다: {codes}"
    assert len(dispatcher.dispatched) == dispatched_before + 1


@pytest.mark.slice
def test_concurrent_worker_duplicate_delivery_claims_and_executes_once(tmp_path: Path) -> None:
    """케이스 5: RabbitMQ 중복 전달로 8개 워커 스레드가 동일 job_id를 동시 처리해도 정확히 1번만 선점·실행된다."""
    _, container, _ = _build_env(tmp_path)
    pdf_bytes = _make_valid_pdf_bytes("Chapter 1. Concurrency Safety\nSingle atomic worker claim prevents duplicates 100.")
    job_id = "doc_concurrent_worker"
    sha = hashlib.sha256(pdf_bytes).hexdigest()
    key = f"documents/blobs/{sha[:2]}/{sha}.pdf"
    container.storage.put_bytes(key, pdf_bytes, content_type="application/pdf")
    container.repo.create_job(
        NewDocumentJob(
            job_id=job_id,
            trace_id="trace-worker-race",
            source_filename="race.pdf",
            source_sha256=sha,
            source_size_bytes=len(pdf_bytes),
            input_storage_key=key,
            options=DocumentProcessingOptions(vlm_backend=VlmBackend.NONE),
            initial_state=DocumentJobState.QUEUED,
        )
    )

    # 1) 저수준 원자적 선점 경합(12스레드)
    claim_job_id = "doc_claim_only"
    container.repo.create_job(
        NewDocumentJob(
            job_id=claim_job_id,
            trace_id="trace-claim-race",
            source_filename="claim.pdf",
            source_sha256=sha,
            source_size_bytes=len(pdf_bytes),
            input_storage_key=key,
            options=DocumentProcessingOptions(vlm_backend=VlmBackend.NONE),
            initial_state=DocumentJobState.QUEUED,
        )
    )
    claim_barrier = threading.Barrier(12)

    def _claim(idx: int) -> bool:
        claim_barrier.wait()
        return container.repo.claim_job_for_execution(claim_job_id, worker_hostname=f"worker-{idx}").claimed

    with ThreadPoolExecutor(max_workers=12) as pool:
        claim_flags = list(pool.map(_claim, range(12)))
    assert claim_flags.count(True) == 1
    assert claim_flags.count(False) == 11
    claimed_row = container.repo.get_job(claim_job_id)
    assert claimed_row is not None and claimed_row.attempt_count == 1

    # 2) 전체 DocumentJobProcessor.process_job 동시 실행 경합(6스레드)
    proc_barrier = threading.Barrier(6)

    def _run_processor(idx: int) -> DocumentJobState:
        proc = DocumentJobProcessor(
            settings=container.settings,
            repo=container.repo,
            storage=container.storage,
            worker_hostname=f"proc-worker-{idx}",
        )
        proc_barrier.wait()
        return proc.process_job(job_id=job_id, trace_id=f"trace-dup-{idx}").final_state

    with ThreadPoolExecutor(max_workers=6) as pool:
        outcomes = list(pool.map(_run_processor, range(6)))

    assert DocumentJobState.SUCCEEDED in outcomes
    final_row = container.repo.get_job(job_id)
    assert final_row is not None
    assert final_row.state == DocumentJobState.SUCCEEDED.value
    assert final_row.attempt_count == 1


@pytest.mark.slice
def test_concurrent_same_error_code_failures_upsert_error_catalog_safely(tmp_path: Path) -> None:
    """케이스 6: 16개 작업이 동일 신규 error_code로 동시 실패해도 error_catalog PK 경합이 0건이다."""
    _, container, _ = _build_env(tmp_path)
    pdf = b"%PDF-1.7\n%%EOF\n"
    sha = hashlib.sha256(pdf).hexdigest()
    key = f"documents/blobs/{sha[:2]}/{sha}.pdf"
    container.storage.put_bytes(key, pdf)

    workers = 16
    job_ids = [f"doc_err_{i}" for i in range(workers)]
    for jid in job_ids:
        container.repo.create_job(
            NewDocumentJob(
                job_id=jid,
                trace_id=f"tr-{jid}",
                source_filename="err.pdf",
                source_sha256=sha,
                source_size_bytes=len(pdf),
                input_storage_key=key,
                options=DocumentProcessingOptions(),
                initial_state=DocumentJobState.QUEUED,
            )
        )

    barrier = threading.Barrier(workers)

    def _fail(jid: str) -> str:
        barrier.wait()
        container.repo.record_repro_bundle(
            job_id=jid,
            storage_key=f"documents/{jid}/repro/bundle.tar.gz",
            failed_stage="extract",
            error_category=ErrorCategory.PERMANENT,
            error_code="DOC_CONCURRENT_SHARED_ERROR_CODE",
        )
        row = container.repo.transition_state(
            jid,
            DocumentJobState.DEAD_LETTER,
            error_category=ErrorCategory.PERMANENT,
            error_code="DOC_CONCURRENT_SHARED_ERROR_CODE",
            error_message="concurrent failure",
        )
        return row.state

    with ThreadPoolExecutor(max_workers=workers) as pool:
        states = list(pool.map(_fail, job_ids))

    assert all(st == DocumentJobState.DEAD_LETTER.value for st in states)


class _FakeAtomicRedis:
    """Redis SET NX EX 및 Lua Compare-And-Delete 원자 시맨틱을 스레드 안전하게 에뮬레이트한다."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._store: dict[str, str] = {}

    def set(self, key: str, value: str, *, nx: bool = False, ex: int | None = None) -> bool:
        del ex
        with self._lock:
            if nx and key in self._store:
                return False
            self._store[key] = value
            return True

    def eval(self, script: str, numkeys: int, key: str, expected_token: str) -> int:
        assert numkeys == 1 and "redis.call" in script
        with self._lock:
            if self._store.get(key) == expected_token:
                del self._store[key]
                return 1
            return 0

    def force_overwrite(self, key: str, new_owner_token: str) -> None:
        """임대 TTL 만료 후 다른 워커가 슬롯을 재획득한 시나리오를 시뮬레이션한다."""
        with self._lock:
            self._store[key] = new_owner_token

    def get(self, key: str) -> str | None:
        with self._lock:
            return self._store.get(key)


@pytest.mark.unit
def test_concurrency_limiter_strict_cap_and_lua_stale_token_protection() -> None:
    """케이스 7: 24스레드 동시 경합에서 동시 실행 상한(3) 엄격 준수 및 만료 토큰의 타 워커 락 오삭제 방지를 검증한다."""
    # (a) 24 스레드 vs max_concurrency=3 엄격 상호배제 검증
    limiter = RedisConcurrencyLimiter(redis_url=None, max_concurrency=3)
    in_flight = 0
    peak_in_flight = 0
    counter_lock = threading.Lock()
    barrier = threading.Barrier(24)

    def _work(_idx: int) -> None:
        nonlocal in_flight, peak_in_flight
        barrier.wait()
        with limiter.acquire(wait_timeout_seconds=10.0):
            with counter_lock:
                in_flight += 1
                peak_in_flight = max(peak_in_flight, in_flight)
            time.sleep(0.01)
            with counter_lock:
                in_flight -= 1

    with ThreadPoolExecutor(max_workers=24) as pool:
        list(pool.map(_work, range(24)))

    assert 1 <= peak_in_flight <= 3
    assert in_flight == 0

    # (b) 임대 만료 후 워커 A가 늦게 해제 호출해도 워커 B의 활성 슬롯을 절대 삭제하지 못함을 검증
    fake_redis = _FakeAtomicRedis()
    dist_limiter = RedisConcurrencyLimiter(redis_url="redis://unused", max_concurrency=1, key_prefix="test:lua")
    key = dist_limiter._try_acquire_redis_slot(fake_redis, "token-worker-A")
    assert key == "test:lua:0"
    # TTL 만료 후 Worker B가 동일 슬롯을 새로 획득했다고 가정
    fake_redis.force_overwrite(key, "token-worker-B")
    # Worker A가 지연되어 해제 시도 -> Lua Compare-And-Delete가 0 반환, Worker B 토큰 보존!
    assert dist_limiter._release_redis_slot_atomic(fake_redis, key, "token-worker-A") is False
    assert fake_redis.get(key) == "token-worker-B"
    # Worker B 본인이 해제할 때만 정상 삭제
    assert dist_limiter._release_redis_slot_atomic(fake_redis, key, "token-worker-B") is True
    assert fake_redis.get(key) is None


@pytest.mark.unit
def test_local_storage_atomic_read_write_and_posix_file_lock_mutual_exclusion(tmp_path: Path) -> None:
    """케이스 8: 동일 키 동시 읽기/쓰기 시 부분 기록(torn read) 0건 및 flock 배타 잠금 카운터 유실 0건을 검증한다."""
    storage = LocalFilesystemStorage(tmp_path / "obj")
    payload_a = b"A" * 65536
    payload_b = b"B" * 65536
    storage.put_bytes("shared/blob.bin", payload_a)

    barrier = threading.Barrier(16)
    torn_reads: list[int] = []

    def _rw(idx: int) -> None:
        barrier.wait()
        for step in range(15):
            if idx % 2 == 0:
                storage.put_bytes("shared/blob.bin", payload_a if (idx + step) % 2 == 0 else payload_b)
            else:
                data = storage.get_bytes("shared/blob.bin")
                if data not in (payload_a, payload_b):
                    torn_reads.append(len(data))

    with ThreadPoolExecutor(max_workers=16) as pool:
        list(pool.map(_rw, range(16)))
    assert torn_reads == []

    # POSIX flock 배타 잠금: 12스레드 x 5회 = 정확히 60 (유실 업데이트 0건)
    counter_path = tmp_path / "counter.txt"
    lock_path = tmp_path / "counter.lock"
    counter_path.write_text("0", encoding="utf-8")
    lock_barrier = threading.Barrier(12)

    def _inc(_idx: int) -> None:
        lock_barrier.wait()
        for _ in range(5):
            with file_lock(lock_path):
                val = int(counter_path.read_text(encoding="utf-8"))
                counter_path.write_text(str(val + 1), encoding="utf-8")

    with ThreadPoolExecutor(max_workers=12) as pool:
        list(pool.map(_inc, range(12)))
    assert int(counter_path.read_text(encoding="utf-8")) == 60

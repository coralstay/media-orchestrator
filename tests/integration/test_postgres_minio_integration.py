# ---
# title: test_postgres_minio_integration
# description: 실제 PostgreSQL(Alembic·SELECT FOR UPDATE)·MinIO·Redis 컨테이너 연동 L5 통합 테스트
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-14'
# updated_date: '2026-12-14'
# ---
# [왜] SQLite와 로컬 파일시스템 대역은 PostgreSQL의 Alembic DDL·SELECT FOR UPDATE 행 잠금,
#   MinIO S3 프로토콜, Redis SET NX EX 분산 세마포어 의미를 완벽히 대신할 수 없다.
# [동작] 실제 기동된 PostgreSQL·MinIO·Redis 컨테이너에 연결해 스키마 마이그레이션·상태 전이·객체 저장·분산 슬롯을 검증한다.
# [확인] docker-compose 기동 후 make test-integration (.venv/bin/pytest -m integration) 실행으로 검증한다.
# [한계] MEDIA_ORCH_RUN_INTEGRATION=1 환경 변수가 설정된 컨테이너 환경에서 실행한다.
"""PostgreSQL · MinIO · Redis 실제 컨테이너 연동 L5 통합 테스트."""
from __future__ import annotations

import os
import subprocess
import uuid
from pathlib import Path

import pytest

from document_worker.process_isolation import RedisConcurrencyLimiter
from media_contracts.document.v1 import DocumentJobState, DocumentProcessingOptions
from media_platform.db.repository import DocumentJobRepository, NewDocumentJob, create_db_engine, create_session_factory
from media_platform.storage import MinioStorage

REPO_ROOT = Path(__file__).resolve().parents[2]


def _require_integration_env() -> None:
    if os.environ.get("MEDIA_ORCH_RUN_INTEGRATION") != "1":
        pytest.skip("MEDIA_ORCH_RUN_INTEGRATION=1 설정 시 실제 PostgreSQL·MinIO·Redis 컨테이너에 대해 실행합니다.")


@pytest.mark.integration
def test_postgres_alembic_and_repository_roundtrip() -> None:
    _require_integration_env()
    db_url = os.environ["MEDIA_ORCH_DATABASE_URL"]
    env = os.environ.copy()
    env["MEDIA_ORCH_DATABASE_URL"] = db_url
    subprocess.run(  # noqa: S603
        [str(REPO_ROOT / ".venv/bin/alembic"), "-c", str(REPO_ROOT / "platform/alembic.ini"), "upgrade", "head"],
        check=True,
        env=env,
        cwd=str(REPO_ROOT),
    )

    repo = DocumentJobRepository(create_session_factory(create_db_engine(db_url)))
    assert repo.healthcheck()

    job_id = f"doc_it_{uuid.uuid4().hex[:12]}"
    created = repo.create_job(
        NewDocumentJob(
            job_id=job_id,
            trace_id=uuid.uuid4().hex,
            source_filename="integration.pdf",
            source_sha256="b" * 64,
            source_size_bytes=512,
            input_storage_key=f"documents/{job_id}/input/integration.pdf",
            options=DocumentProcessingOptions(),
            idempotency_key=f"idem-{job_id}",
        )
    )
    assert created.state == DocumentJobState.ACCEPTED.value

    queued = repo.transition_state(job_id, DocumentJobState.QUEUED)
    assert queued.state == DocumentJobState.QUEUED.value
    assert repo.get_by_idempotency_key(f"idem-{job_id}") is not None


@pytest.mark.integration
def test_minio_storage_and_redis_vlm_semaphore_roundtrip() -> None:
    _require_integration_env()
    storage = MinioStorage(
        endpoint=os.environ.get("MEDIA_ORCH_MINIO_ENDPOINT", "localhost:9000"),
        access_key=os.environ["MEDIA_ORCH_MINIO_ACCESS_KEY"],
        secret_key=os.environ["MEDIA_ORCH_MINIO_SECRET_KEY"],
        bucket=os.environ.get("MEDIA_ORCH_MINIO_BUCKET", "media-orchestrator"),
        secure=False,
    )
    assert storage.healthcheck()
    key = f"integration-smoke/{uuid.uuid4().hex}.pmd.md"
    payload = b"---\npmd_version: \"pmd.v1\"\n---\n"
    storage.put_bytes(key, payload, content_type="text/markdown; charset=utf-8")
    assert storage.exists(key)
    assert storage.get_bytes(key) == payload

    from document_core.shared.errors import TransientDocumentError

    limiter = RedisConcurrencyLimiter(
        redis_url=os.environ.get("MEDIA_ORCH_REDIS_URL", "redis://localhost:6379/0"),
        max_concurrency=1,
        lease_ttl_seconds=10,
        key_prefix=f"media_orch:it_slot:{uuid.uuid4().hex[:8]}",
    )
    with limiter.acquire(wait_timeout_seconds=5.0):
        with pytest.raises(TransientDocumentError) as sat_exc, limiter.acquire(wait_timeout_seconds=0.2):
            pass
        assert sat_exc.value.error_code == "VLM_CONCURRENCY_EXHAUSTED"
    reacquired = False
    with limiter.acquire(wait_timeout_seconds=2.0):
        reacquired = True
    assert reacquired


@pytest.mark.integration
def test_postgres_and_redis_real_multithread_concurrency_contention() -> None:
    """실제 PostgreSQL 17(SELECT FOR UPDATE·SAVEPOINT) 및 Redis 7(Lua Compare-And-Delete) 동시성 경합 검증."""
    import threading
    from concurrent.futures import ThreadPoolExecutor

    _require_integration_env()
    db_url = os.environ["MEDIA_ORCH_DATABASE_URL"]
    redis_url = os.environ.get("MEDIA_ORCH_REDIS_URL", "redis://localhost:6379/0")
    repo = DocumentJobRepository(create_session_factory(create_db_engine(db_url)))

    # 1) 실제 PostgreSQL: 12스레드 동시 동일 Idempotency-Key + 동일 source_sha256 경합
    idem_key = f"pg-storm-{uuid.uuid4().hex[:10]}"
    shared_sha = uuid.uuid4().hex + uuid.uuid4().hex
    pg_barrier = threading.Barrier(12)

    def _pg_create(idx: int) -> tuple[str, bool]:
        pg_barrier.wait()
        row, created = repo.create_job_idempotent(
            NewDocumentJob(
                job_id=f"doc_pg_{uuid.uuid4().hex[:12]}",
                trace_id=f"tr-{idx}",
                source_filename="pg_race.pdf",
                source_sha256=shared_sha,
                source_size_bytes=1024,
                input_storage_key=f"documents/blobs/{shared_sha[:2]}/{shared_sha}.pdf",
                options=DocumentProcessingOptions(),
                idempotency_key=idem_key,
                idempotency_request_hash="hash-same",
                initial_state=DocumentJobState.QUEUED,
            )
        )
        return row.job_id, created

    with ThreadPoolExecutor(max_workers=12) as pool:
        pg_results = list(pool.map(_pg_create, range(12)))
    assert sum(1 for _, created in pg_results if created) == 1
    winning_job_id = pg_results[0][0]
    assert all(jid == winning_job_id for jid, _ in pg_results)

    # 2) 실제 PostgreSQL SELECT FOR UPDATE: 12스레드 동시 워커 선점 -> 정확히 1건만 claimed=True
    claim_barrier = threading.Barrier(12)

    def _pg_claim(idx: int) -> bool:
        claim_barrier.wait()
        return repo.claim_job_for_execution(winning_job_id, worker_hostname=f"pg-worker-{idx}").claimed

    with ThreadPoolExecutor(max_workers=12) as pool:
        claimed_flags = list(pool.map(_pg_claim, range(12)))
    assert claimed_flags.count(True) == 1
    assert claimed_flags.count(False) == 11

    # 3) 실제 Redis 7: 12스레드 vs max_concurrency=3 엄격 상한 + Lua Compare-And-Delete 오삭제 방지
    prefix = f"media_orch:pg_lua:{uuid.uuid4().hex[:8]}"
    dist_limiter = RedisConcurrencyLimiter(redis_url=redis_url, max_concurrency=3, lease_ttl_seconds=15, key_prefix=prefix)
    in_flight = 0
    peak_in_flight = 0
    guard = threading.Lock()
    redis_barrier = threading.Barrier(12)

    def _redis_work(_idx: int) -> None:
        nonlocal in_flight, peak_in_flight
        redis_barrier.wait()
        with dist_limiter.acquire(wait_timeout_seconds=10.0):
            with guard:
                in_flight += 1
                peak_in_flight = max(peak_in_flight, in_flight)
            import time

            time.sleep(0.03)
            with guard:
                in_flight -= 1

    with ThreadPoolExecutor(max_workers=12) as pool:
        list(pool.map(_redis_work, range(12)))
    assert 1 <= peak_in_flight <= 3
    assert in_flight == 0

    # 실제 Redis 7에서 만료 후 타 워커 슬롯 오삭제 방지 Lua 스크립트 실측
    client = dist_limiter._get_redis_client()
    slot_key = dist_limiter._try_acquire_redis_slot(client, "real-worker-A")
    assert slot_key is not None
    client.set(slot_key, "real-worker-B", ex=15)
    assert dist_limiter._release_redis_slot_atomic(client, slot_key, "real-worker-A") is False
    assert client.get(slot_key) == b"real-worker-B"
    assert dist_limiter._release_redis_slot_atomic(client, slot_key, "real-worker-B") is True
    assert client.get(slot_key) is None

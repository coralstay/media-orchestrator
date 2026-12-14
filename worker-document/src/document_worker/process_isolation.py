# ---
# title: worker_isolation
# description: 하위 프로세스 격리 실행기(타임아웃·비정상 종료 시그널·구조화 예외 복원) 및 Redis vLLM 동시성 세마포어
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-14'
# updated_date: '2026-12-14'
# ---
# [왜] 문서 파서 충돌(SIGSEGV/OOM)과 무한 루프를 OS 프로세스 경계에서 차단하고,
#   GPU vLLM 서버에 다수 워커가 동시 몰려 KV 캐시가 포화되는 현상을 Redis 분산 세마포어로 제어한다.
# [동작] run_core_isolated(subprocess.run + timeout)와 RedisConcurrencyLimiter 컨텍스트 매니저를 제공한다.
# [확인] worker-document/tests/test_worker_processor.py에서 정상 격리 실행·타임아웃 차단·세마포어 한도를 검증한다.
# [한계] Redis 연결이 비활성화된 오프라인 테스트 환경에서는 로컬 스레드 세마포어로 안전 폴백한다.
"""하위 프로세스 장애 격리 실행기 및 Redis 기반 vLLM 분산 동시성 제어기."""
from __future__ import annotations

import contextlib
import json
import random
import subprocess
import sys
import threading
import time
import uuid
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from document_core.shared.errors import (
    DocumentCoreError,
    PermanentDocumentError,
    SecurityRejectedError,
    TransientDocumentError,
)
from media_contracts.document.v1 import DocumentProcessingOptions, ErrorCategory

__all__ = [
    "IsolatedExecutionResult",
    "RedisConcurrencyLimiter",
    "run_core_isolated",
]


@dataclass(frozen=True, slots=True)
class IsolatedExecutionResult:
    """격리 하위 프로세스 실행 성공 결과."""

    engine_version: str
    pages: tuple[dict[str, Any], ...]
    stages: tuple[dict[str, Any], ...]
    artifact_paths: dict[str, Path | None]


def _rebuild_core_error(payload: dict[str, Any]) -> DocumentCoreError:
    category = ErrorCategory(payload.get("error_category", ErrorCategory.PERMANENT.value))
    code = str(payload.get("error_code") or "DOC_SUBPROCESS_ERROR")
    message = str(payload.get("error_message") or "격리 하위 프로세스 실행 실패")
    stage = str(payload.get("stage") or "core_subprocess")
    page_number = payload.get("page_number")
    retry_after = payload.get("retry_after_seconds")
    if category == ErrorCategory.SECURITY_BLOCKED:
        return SecurityRejectedError(message, error_code=code, stage=stage, page_number=page_number)
    if category == ErrorCategory.TRANSIENT:
        return TransientDocumentError(
            message,
            error_code=code,
            stage=stage,
            page_number=page_number,
            retry_after_seconds=retry_after,
        )
    return PermanentDocumentError(message, error_code=code, stage=stage, page_number=page_number)


def _parse_subprocess_response(res_path: Path, completed: subprocess.CompletedProcess[str]) -> IsolatedExecutionResult:
    """하위 프로세스 결과 파일을 해석하거나 비정상 종료 시 구조화 오류를 발생시킨다."""
    if res_path.is_file():
        try:
            payload = json.loads(res_path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise PermanentDocumentError(
                f"하위 프로세스 결과 JSON이 손상되었습니다(exit={completed.returncode}): {exc}",
                error_code="WORKER_SUBPROCESS_CORRUPT_OUTPUT",
                stage="worker_isolation",
            ) from exc
        if isinstance(payload, dict) and payload.get("ok"):
            raw_artifacts = payload.get("artifacts") or {}
            return IsolatedExecutionResult(
                engine_version=str(payload["engine_version"]),
                pages=tuple(payload.get("pages") or ()),
                stages=tuple(payload.get("stages") or ()),
                artifact_paths={k: (Path(v) if v else None) for k, v in raw_artifacts.items()},
            )
        raise _rebuild_core_error(payload if isinstance(payload, dict) else {})

    stderr_tail = (completed.stderr or "").strip()[-400:]
    raise PermanentDocumentError(
        f"문서 처리 하위 프로세스가 비정상 종료했습니다(exit={completed.returncode}): {stderr_tail}",
        error_code="WORKER_SUBPROCESS_CRASHED",
        stage="worker_isolation",
    )


def run_core_isolated(  # ---- 1
    *,
    pdf_path: Path,
    work_dir: Path,
    job_id: str,
    source_filename: str,
    options: DocumentProcessingOptions,
    timeout_seconds: int,
    vllm_base_url: str,
    vllm_api_key: str = "",
) -> IsolatedExecutionResult:
    """별도 Python 하위 프로세스에서 document-core를 실행해 크래시·타임아웃을 워커로부터 격리한다."""
    output_dir = work_dir / "artifacts"
    output_dir.mkdir(parents=True, exist_ok=True)
    req_path = work_dir / "subprocess_req.json"
    res_path = work_dir / "subprocess_res.json"
    req_payload = {
        "pdf_path": str(pdf_path),
        "output_dir": str(output_dir),
        "job_id": job_id,
        "source_filename": source_filename,
        "options": options.model_dump(mode="json"),
        "vllm_base_url": vllm_base_url,
        "vllm_api_key": vllm_api_key,
    }
    req_path.write_text(json.dumps(req_payload, ensure_ascii=False), encoding="utf-8")

    try:
        completed = subprocess.run(  # noqa: S603
            [sys.executable, "-m", "document_worker.subprocess_runner", str(req_path), str(res_path)],
            capture_output=True,
            text=True,
            timeout=timeout_seconds,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        raise TransientDocumentError(
            f"문서 처리 하위 프로세스가 제한 시간({timeout_seconds}초)을 초과해 강제 종료되었습니다.",
            error_code="WORKER_SUBPROCESS_TIMEOUT",
            stage="worker_isolation",
        ) from exc

    return _parse_subprocess_response(res_path, completed)


_REDIS_COMPARE_AND_DELETE_LUA = """
if redis.call("GET", KEYS[1]) == ARGV[1] then
    return redis.call("DEL", KEYS[1])
else
    return 0
end
"""


class RedisConcurrencyLimiter:  # ---- 2
    """vLLM GPU 추론 동시성을 Redis 슬롯 임대 키 + 원자적 Lua 비교-삭제 스크립트로 제한하는 분산 세마포어."""

    def __init__(
        self,
        *,
        redis_url: str | None,
        max_concurrency: int,
        lease_ttl_seconds: int = 120,
        key_prefix: str = "media_orch:vllm_slot",
    ) -> None:
        self._redis_url = redis_url
        self._max_concurrency = max(1, max_concurrency)
        self._lease_ttl_seconds = lease_ttl_seconds
        self._key_prefix = key_prefix
        self._local_sem = threading.BoundedSemaphore(self._max_concurrency)
        self._client_lock = threading.Lock()
        self._redis_client: Any | None = None

    def _get_redis_client(self) -> Any:
        if self._redis_client is not None:
            return self._redis_client
        with self._client_lock:
            if self._redis_client is None:
                import redis

                self._redis_client = redis.Redis.from_url(
                    str(self._redis_url),
                    socket_connect_timeout=2,
                    socket_timeout=2,
                    max_connections=max(16, self._max_concurrency * 4),
                )
            return self._redis_client

    def _try_acquire_redis_slot(self, client: Any, token: str) -> str | None:
        # 슬롯 0 경합 집중(lock convoy)을 분산하기 위해 무작위 순회한다.
        slot_order = list(range(self._max_concurrency))
        random.shuffle(slot_order)
        for slot_idx in slot_order:
            key = f"{self._key_prefix}:{slot_idx}"
            if client.set(key, token, nx=True, ex=self._lease_ttl_seconds):
                return key
        return None

    def _release_redis_slot_atomic(self, client: Any, key: str, token: str) -> bool:
        """임대 만료 후 타 워커 슬롯을 오삭제하지 않도록 Redis Lua Compare-And-Delete로 원자적 해제한다."""
        deleted = client.eval(_REDIS_COMPARE_AND_DELETE_LUA, 1, key, token)
        return bool(deleted)

    @contextlib.contextmanager
    def acquire(self, wait_timeout_seconds: float = 30.0) -> Iterator[None]:
        """분산 슬롯을 획득하고 블록 종료 시 소유권 검증 후 원자적으로 반납한다."""
        if not self._redis_url:
            if not self._local_sem.acquire(timeout=wait_timeout_seconds):
                raise TransientDocumentError(
                    "로컬 추론 동시성 슬롯 대기 시간 초과",
                    error_code="VLM_CONCURRENCY_EXHAUSTED",
                    stage="vlm_semaphore",
                )
            try:
                yield
            finally:
                self._local_sem.release()
            return

        try:
            client = self._get_redis_client()
            token = uuid.uuid4().hex
            deadline = time.monotonic() + wait_timeout_seconds
            acquired_key: str | None = None
            while time.monotonic() < deadline:
                acquired_key = self._try_acquire_redis_slot(client, token)
                if acquired_key is not None:
                    break
                time.sleep(0.05)
        except Exception as exc:
            raise TransientDocumentError(
                f"Redis 동시성 세마포어 연결에 실패했습니다: {exc}",
                error_code="VLM_REDIS_UNAVAILABLE",
                stage="vlm_semaphore",
                retry_after_seconds=2.0,
            ) from exc
        if acquired_key is None:
            raise TransientDocumentError(
                f"vLLM 추론 동시성 슬롯({self._max_concurrency})이 모두 사용 중입니다.",
                error_code="VLM_CONCURRENCY_EXHAUSTED",
                stage="vlm_semaphore",
                retry_after_seconds=2.0,
            )
        try:
            yield
        finally:
            # 임대 TTL이 만료 시 자동 정리하므로 해제 통신 실패로 본 작업 결과를 덮어쓰지 않는다.
            with contextlib.suppress(Exception):
                self._release_redis_slot_atomic(client, acquired_key, token)


# ======== 노트 ========
# 1 OS 프로세스 단위 장애 격리
#   설명: subprocess.run(timeout=...)로 네이티브 MuPDF 크래시·메모리 폭주·무한루프가 부모 Celery 워커를 죽이지 못하게 차단한다.
#   관련: 『Building Secure and Reliable Systems』 Ch.6
# 2 GPU 추론 백프레셔 세마포어
#   설명: 다중 워커가 GPU vLLM 서버에 동시 요청을 폭주시킬 때 만료 TTL이 있는 Redis 슬롯 키로 KV 캐시 고갈을 막는다.

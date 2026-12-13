# ---
# title: platform_storage
# description: 로컬·MinIO(온프레미스 S3 호환)·Google Cloud Storage를 교체 주입하는 StoragePort 및 어댑터
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-14'
# updated_date: '2026-12-14'
# ---
# [왜] 고객사 온프레미스·폐쇄망(MinIO)과 구글 클라우드 플랫폼(Cloud Storage) 양쪽에서 동일한 백엔드 코드로
#   원본 PDF·정본 4종 산출물·실패 재현 번들을 저장·조회해야 하며, 객체 키 경로 탈출(CWE-22)을 막아야 한다.
#   참고: 『만들면서 배우는 클린아키텍처』 Ch.4(Ports & Adapters), CWE-22, references/oss-src/minio-py, references/oss-src/google-cloud-storage.
# [동작] StoragePort 프로토콜과 LocalFilesystemStorage, MinioStorage, GcsStorage 구현체 및 build_storage 팩토리를 제공한다.
# [확인] gateway-fastapi/tests 및 tests/integration에서 키 탈출 차단과 저장·조회·존재 확인 왕복을 검증한다.
# [한계] 100MiB 초과 초대용량 멀티파트 스트리밍 업로드는 추후 presigned URL 방식으로 확장한다.
"""스토리지 추상 포트(StoragePort) 및 Local · MinIO · Google Cloud Storage 어댑터."""
from __future__ import annotations

import io
import os
import tempfile
import threading
from pathlib import Path, PurePosixPath
from typing import Protocol, runtime_checkable

from media_platform.settings import PlatformSettings, StorageBackend

__all__ = [
    "GcsStorage",
    "LocalFilesystemStorage",
    "MinioStorage",
    "StoragePort",
    "build_storage",
    "validate_object_key",
]


def validate_object_key(key: str) -> str:  # ---- 1
    """객체 키에 절대 경로·상위 디렉터리 탈출(`..`)·제어 문자가 없는지 검증해 정규화 키를 반환한다."""
    cleaned = key.strip().lstrip("/")
    if not cleaned or "\x00" in cleaned or "\\" in cleaned:
        raise ValueError(f"유효하지 않은 스토리지 객체 키입니다: {key!r}")
    posix = PurePosixPath(cleaned)
    if posix.is_absolute() or ".." in posix.parts:
        raise ValueError(f"경로 탈출이 포함된 스토리지 객체 키입니다: {key!r}")
    return str(posix)


@runtime_checkable
class StoragePort(Protocol):
    """원본 문서·산출물·실패 재현 번들 저장용 추상 포트(PEP 544)."""

    __slots__ = ()

    def put_bytes(self, key: str, data: bytes, *, content_type: str = "application/octet-stream") -> str:
        """객체 키에 바이트를 저장하고 정규화 키를 반환한다."""
        ...

    def get_bytes(self, key: str) -> bytes:
        """객체 키에서 바이트를 읽어 반환한다. 없으면 FileNotFoundError를 발생시킨다."""
        ...

    def exists(self, key: str) -> bool:
        """객체 키 존재 여부를 반환한다."""
        ...

    def healthcheck(self) -> bool:
        """스토리지 백엔드 가용성을 점검한다."""
        ...


class LocalFilesystemStorage:  # ---- 2
    """로컬 개발·단위/슬라이스 테스트용 원자적 파일시스템 스토리지 어댑터."""

    def __init__(self, root_dir: Path) -> None:
        self._root = root_dir.resolve()
        self._root.mkdir(parents=True, exist_ok=True)

    def _resolve_safe_path(self, key: str) -> Path:
        safe_key = validate_object_key(key)
        candidate = (self._root / safe_key).resolve()
        if not candidate.is_relative_to(self._root):
            raise ValueError(f"스토리지 루트 탈출 경로입니다: {key!r}")
        return candidate

    def put_bytes(self, key: str, data: bytes, *, content_type: str = "application/octet-stream") -> str:
        _ = content_type
        safe_key = validate_object_key(key)
        target = self._resolve_safe_path(safe_key)
        target.parent.mkdir(parents=True, exist_ok=True)
        fd, raw_tmp = tempfile.mkstemp(dir=target.parent, prefix=".obj_", suffix=".tmp")
        tmp_path = Path(raw_tmp)
        try:
            with os.fdopen(fd, "wb") as stream:
                stream.write(data)
                stream.flush()
                os.fsync(stream.fileno())
            tmp_path.replace(target)
        except BaseException:
            tmp_path.unlink(missing_ok=True)
            raise
        return safe_key

    def get_bytes(self, key: str) -> bytes:
        target = self._resolve_safe_path(key)
        if not target.is_file():
            raise FileNotFoundError(f"스토리지 객체를 찾을 수 없습니다: {key}")
        return target.read_bytes()

    def exists(self, key: str) -> bool:
        return self._resolve_safe_path(key).is_file()

    def healthcheck(self) -> bool:
        return self._root.is_dir() and os.access(self._root, os.W_OK)


class MinioStorage:
    """온프레미스·폐쇄망 S3 호환 객체 스토리지(MinIO) 어댑터."""

    def __init__(
        self,
        *,
        endpoint: str,
        access_key: str,
        secret_key: str,
        bucket: str,
        secure: bool = False,
    ) -> None:
        from minio import Minio

        self._bucket = bucket
        self._client = Minio(endpoint, access_key=access_key, secret_key=secret_key, secure=secure)
        self._bucket_ready = False
        self._bucket_lock = threading.Lock()

    def _ensure_bucket(self) -> None:
        if self._bucket_ready:
            return
        from minio.error import S3Error

        with self._bucket_lock:
            if self._bucket_ready:
                return
            if not self._client.bucket_exists(self._bucket):
                try:
                    self._client.make_bucket(self._bucket)
                except S3Error as exc:
                    if exc.code not in {"BucketAlreadyOwnedByYou", "BucketAlreadyExists"}:
                        raise
            self._bucket_ready = True

    def put_bytes(self, key: str, data: bytes, *, content_type: str = "application/octet-stream") -> str:
        safe_key = validate_object_key(key)
        self._ensure_bucket()
        self._client.put_object(
            self._bucket,
            safe_key,
            io.BytesIO(data),
            length=len(data),
            content_type=content_type,
        )
        return safe_key

    def get_bytes(self, key: str) -> bytes:
        from minio.error import S3Error

        safe_key = validate_object_key(key)
        try:
            response = self._client.get_object(self._bucket, safe_key)
        except S3Error as exc:
            if exc.code in {"NoSuchKey", "NoSuchBucket"}:
                raise FileNotFoundError(f"MinIO 객체를 찾을 수 없습니다: {safe_key}") from exc
            raise
        try:
            return response.read()
        finally:
            response.close()
            response.release_conn()

    def exists(self, key: str) -> bool:
        from minio.error import S3Error

        safe_key = validate_object_key(key)
        try:
            self._client.stat_object(self._bucket, safe_key)
            return True
        except S3Error as exc:
            if exc.code in {"NoSuchKey", "NoSuchBucket"}:
                return False
            raise

    def healthcheck(self) -> bool:
        try:
            self._ensure_bucket()
            return True
        except Exception:
            return False


class GcsStorage:
    """Google Cloud Platform Cloud Storage 어댑터."""

    def __init__(self, *, bucket: str, project: str | None = None) -> None:
        from google.cloud import storage

        self._client = storage.Client(project=project or None)
        self._bucket = self._client.bucket(bucket)

    def put_bytes(self, key: str, data: bytes, *, content_type: str = "application/octet-stream") -> str:
        safe_key = validate_object_key(key)
        blob = self._bucket.blob(safe_key)
        blob.upload_from_string(data, content_type=content_type)
        return safe_key

    def get_bytes(self, key: str) -> bytes:
        from google.api_core.exceptions import NotFound

        safe_key = validate_object_key(key)
        blob = self._bucket.blob(safe_key)
        try:
            return bytes(blob.download_as_bytes())
        except NotFound as exc:
            raise FileNotFoundError(f"GCS 객체를 찾을 수 없습니다: {safe_key}") from exc

    def exists(self, key: str) -> bool:
        safe_key = validate_object_key(key)
        return bool(self._bucket.blob(safe_key).exists())

    def healthcheck(self) -> bool:
        try:
            # roles/storage.objectUser 최소 권한(storage.objects.list)만으로 버킷 접근 가능 여부를 확인한다.
            next(iter(self._client.list_blobs(self._bucket, max_results=1)), None)
            return True
        except Exception:
            return False


def build_storage(settings: PlatformSettings) -> StoragePort:
    """환경 설정에 따라 Local · MinIO · Google Cloud Storage 어댑터를 생성한다."""
    if settings.storage_backend == StorageBackend.MINIO:
        return MinioStorage(
            endpoint=settings.minio_endpoint,
            access_key=settings.minio_access_key,
            secret_key=settings.minio_secret_key,
            bucket=settings.minio_bucket,
            secure=settings.minio_secure,
        )
    if settings.storage_backend == StorageBackend.GCS:
        return GcsStorage(bucket=settings.gcs_bucket, project=settings.gcs_project or None)
    return LocalFilesystemStorage(settings.local_storage_dir)


# ======== 노트 ========
# 1 객체 키 경로 탈출 차단
#   설명: PurePosixPath 검사로 ../·절대 경로·NUL 바이트·역슬래시를 차단해 로컬·MinIO·GCS 모두 동일한 키 불변식을 보장한다.
#   관련: CWE-22
# 2 원자적 로컬 쓰기
#   설명: mkstemp + fsync + replace로 워커 강제 종료 시 반만 쓰인 산출물이 남는 사고를 막는다.

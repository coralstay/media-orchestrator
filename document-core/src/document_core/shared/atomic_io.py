# ---
# title: atomic_io
# description: POSIX 원자적 파일 쓰기·심볼릭 링크 교체·배타 파일 잠금(flock)·SHA-256 청크 해시 유틸리티
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-14'
# updated_date: '2026-12-14'
# upstream: coralstay/doctree@dd5ffdc
# ---
# [왜] 문서 변환 산출물과 실패 재현 번들을 저장할 때 부분 쓰기·동시 덮어쓰기·권한 오류를 막기 위해
#   coralstay/doctree@dd5ffdc(src/doctree/runtime_env/atomic_io.py)의 POSIX 원자 입출력 모듈을 적응 도입한다.
# [동작] 입력: 대상 경로·바이트/텍스트·FileMode → 처리: mkstemp(O_EXCL)+fsync+fchmod+replace,
#   무작위 임시 심볼릭 링크 교체, fcntl.flock 배타 잠금, 1MiB 청크 SHA-256 계산 → 출력: 대상 Path 또는 64자리 16진 해시.
# [확인] document-core/tests/test_document_core_pipeline.py 단위 테스트 통과로 검증한다.
# [한계] fcntl.flock 기반 배타 잠금은 동일 호스트 POSIX 파일시스템 프로세스 간 동기화만 보장하며 네트워크 파일시스템은 제외한다.
"""POSIX 원자적 파일 쓰기, 심볼릭 링크 교체, 배타 파일 잠금 및 SHA-256 해시 유틸리티."""
from __future__ import annotations

import contextlib
import fcntl
import hashlib
import os
import secrets
import stat
import sys
import tempfile
from collections.abc import Iterator
from enum import IntEnum
from pathlib import Path

from document_core.shared.errors import StorageBoundaryError

__all__ = [
    "FileMode",
    "PathLike",
    "atomic_replace_symlink",
    "atomic_write_bytes",
    "atomic_write_text",
    "build_temp_prefix",
    "compute_sha256",
    "enforce_secret_file_permissions",
    "file_lock",
]

PathLike = str | Path


class FileMode(IntEnum):  # ---- 1
    """원자적 파일 쓰기에 적용할 POSIX 권한 모드 열거형."""

    __slots__ = ()

    STANDARD = 0o644
    READONLY = 0o444
    EXECUTABLE = 0o755
    SECRET = 0o600


def build_temp_prefix(target_name: str) -> str:
    """255바이트 파일명 한도를 넘지 않는 프로세스 식별자 포함 임시 파일 접두사를 생성한다."""
    digest = hashlib.sha256(target_name.encode("utf-8", errors="replace")).hexdigest()[:10]
    safe_head = "".join(ch for ch in target_name[:24] if ch.isalnum() or ch in "._-") or "file"
    return f".{safe_head}.{digest}.{os.getpid()}."


def _resolve_file_mode(
    *,
    mode: FileMode | None,
    executable: bool,
    readonly: bool,
    secret: bool,
) -> int:
    active_flags = sum((bool(executable), bool(readonly), bool(secret)))
    if mode is not None:
        if active_flags:
            raise ValueError("mode 인자와 executable/readonly/secret 플래그는 동시에 지정할 수 없습니다.")
        return int(mode)
    if active_flags > 1:
        raise ValueError("executable, readonly, secret 플래그는 동시에 하나만 지정할 수 있습니다.")
    if secret:
        return int(FileMode.SECRET)
    if executable:
        return int(FileMode.EXECUTABLE)
    if readonly:
        return int(FileMode.READONLY)
    return int(FileMode.STANDARD)


def atomic_write_bytes(  # ---- 2
    target: PathLike,
    data: bytes,
    *,
    mode: FileMode | None = None,
    executable: bool = False,
    readonly: bool = False,
    secret: bool = False,
) -> Path:
    """고유 임시 파일(mkstemp O_EXCL)에 fsync 후 os.replace로 바이트를 원자적으로 기록한다."""
    resolved_mode = _resolve_file_mode(
        mode=mode,
        executable=executable,
        readonly=readonly,
        secret=secret,
    )
    path = Path(target)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, raw_temp_path = tempfile.mkstemp(
        dir=path.parent,
        prefix=build_temp_prefix(path.name),
        suffix=".tmp",
    )
    temp_path = Path(raw_temp_path)
    fd_closed = False
    try:
        with os.fdopen(fd, "wb") as temp_stream:
            fd_closed = True
            temp_stream.write(data)
            temp_stream.flush()
            os.fsync(temp_stream.fileno())
            os.fchmod(temp_stream.fileno(), resolved_mode)
        temp_path.replace(path)
    except BaseException:
        if not fd_closed:
            os.close(fd)
        temp_path.unlink(missing_ok=True)
        raise
    return path


def atomic_write_text(
    target: PathLike,
    content: str,
    *,
    mode: FileMode | None = None,
    executable: bool = False,
    readonly: bool = False,
    secret: bool = False,
) -> Path:
    """대상 파일 경로에 고유 임시 파일과 fsync+replace를 거쳐 UTF-8 텍스트를 원자적으로 기록한다."""
    return atomic_write_bytes(
        target,
        content.encode("utf-8"),
        mode=mode,
        executable=executable,
        readonly=readonly,
        secret=secret,
    )


def atomic_replace_symlink(link_path: PathLike, target: str) -> Path:  # ---- 3
    """고유 임시 심볼릭 링크를 생성한 뒤 단일 rename으로 심볼릭 링크를 원자적 교체한다."""
    link = Path(link_path)
    if link.exists() and not link.is_symlink() and link.is_dir():
        raise StorageBoundaryError(f"심볼릭 링크 위치에 일반 디렉터리가 존재합니다: {link}", stage="storage")
    link.parent.mkdir(parents=True, exist_ok=True)
    temp_link = link.parent / f"{build_temp_prefix(link.name)}{secrets.token_hex(6)}.tmp"
    try:
        temp_link.symlink_to(target)
        temp_link.replace(link)
    except BaseException:
        temp_link.unlink(missing_ok=True)
        raise
    return link


@contextlib.contextmanager
def file_lock(lock_path: PathLike) -> Iterator[Path]:  # ---- 4
    """지정 경로에 심볼릭 링크를 차단(O_NOFOLLOW)한 0600 잠금 파일로 POSIX flock 배타 잠금을 획득한다."""
    resolved_lock = Path(lock_path)
    resolved_lock.parent.mkdir(parents=True, exist_ok=True)
    open_flags = os.O_CREAT | os.O_RDWR | getattr(os, "O_NOFOLLOW", 0)
    lock_fd = os.open(resolved_lock, open_flags, int(FileMode.SECRET))
    with os.fdopen(lock_fd, "a+", encoding="utf-8") as lock_stream:
        fcntl.flock(lock_stream.fileno(), fcntl.LOCK_EX)
        try:
            yield resolved_lock
        finally:
            fcntl.flock(lock_stream.fileno(), fcntl.LOCK_UN)


def enforce_secret_file_permissions(path: PathLike, *, reject_insecure: bool = False) -> None:  # ---- 5
    """비밀 파일의 심볼릭 링크 여부 및 과도한 그룹·기타 권한(CWE-732)을 점검한다."""
    secret_path = Path(path)
    try:
        file_stat = os.lstat(secret_path)
    except FileNotFoundError:
        return
    if stat.S_ISLNK(file_stat.st_mode):
        raise PermissionError(f"비밀 파일이 심볼릭 링크입니다: {secret_path}")
    if not stat.S_ISREG(file_stat.st_mode):
        return
    perms = stat.S_IMODE(file_stat.st_mode)
    if perms & 0o077 == 0:
        return
    if reject_insecure:
        raise PermissionError(f"비밀 파일 권한이 과도합니다(0{perms:o}, 0600 필요): {secret_path}")
    print(f"[보안 경고] 비밀 파일 권한을 0{perms:o} -> 0600으로 자동 강화합니다: {secret_path}", file=sys.stderr)
    os.chmod(secret_path, int(FileMode.SECRET))


def compute_sha256(path: PathLike, chunk_size: int = 1024 * 1024) -> str:  # ---- 6
    """로컬 파일의 SHA-256 해시(64자리 소문자 16진 문자열)를 청크 단위로 계산한다."""
    if type(chunk_size) is not int or chunk_size <= 0:
        raise ValueError("chunk_size는 1 이상의 정수여야 합니다.")
    digest = hashlib.sha256()
    with Path(path).open("rb") as stream:
        while chunk := stream.read(chunk_size):
            digest.update(chunk)
    return digest.hexdigest()


# ======== 노트 ========
# 1 상호 배타 파일 권한 열거형
#   설명: 상충하는 권한 플래그 조합의 무음 무시를 막기 위해 FileMode 열거형을 도입하고 중복 플래그를 ValueError로 차단한다.
#   관련: THIRD_PARTY_NOTICES.md, CWE-732
# 2 고유 임시 파일 원자적 쓰기
#   설명: mkstemp(O_EXCL)로 프로세스 식별자 포함 임시 파일을 생성하고 fsync 후 os.replace로 교체한다.
#   관련: POSIX.1-2024 rename(2)/fsync(2), CWE-367
# 3 원자적 심볼릭 링크 교체
#   설명: 무작위 임시 심볼릭 링크를 만든 뒤 단일 rename으로 교체해 임시 파일명 경합을 차단한다.
#   관련: POSIX.1-2024 rename(2), CWE-367
# 4 배타 파일 잠금
#   설명: fcntl.flock(LOCK_EX)으로 동일 호스트 워커 간 인덱스·번들 갱신 유실을 막는다.
#   관련: POSIX flock(2)
# 5 비밀 파일 권한 검사·강화
#   설명: 심볼릭 링크 비밀 파일을 거부하고 그룹·기타 권한이 열려 있으면 0600으로 강화하거나 reject_insecure=True에서 예외를 발생시킨다.
#   관련: CWE-732
# 6 SHA-256 청크 계산
#   설명: 대용량 PDF를 1MiB씩 읽어 일정 메모리를 유지하며 type(...) is not int로 bool 전달을 차단한다.

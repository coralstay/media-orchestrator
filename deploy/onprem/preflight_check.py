#!/usr/bin/env python3
# ---
# title: onprem_preflight_check
# description: 고객사 온프레미스·폐쇄망 현장 설치 전 컨테이너 런타임·디스크·포트·권한 자동 사전 점검 도구
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-14'
# updated_date: '2026-12-14'
# ---
# [왜] 폐쇄망 고객사 현장에서 도커 미기동·디스크 부족·포트 충돌을 설치 도중에 발견하면 복구 시간이 길어진다.
#   시스템 Python 3.9+ 표준 라이브러리만으로 설치 전 환경 요구사항을 기계 점검한다(dev-toolchain decision-26).
# [동작] 입력: CLI 옵션(--min-disk-gb, --json) → 처리: Docker/Compose 확인, 디스크 여유 용량, 주요 포트 충돌 점검 →
#   출력: 점검 요약 표 또는 JSON 리포트 및 종료 코드(0=적합, 1=부적합).
# [확인] python3 deploy/onprem/preflight_check.py --json 실행으로 검증한다.
# [한계] 방화벽 내부 VLAN 라우팅과 사내 인증서 체인 검증은 현장 네트워크 담당자 확인이 필요하다.
"""고객사 온프레미스·폐쇄망 설치 사전 점검 CLI (표준 라이브러리 전용)."""
from __future__ import annotations

import argparse
import json
import shutil
import socket
import subprocess
from pathlib import Path
from typing import Any

REQUIRED_PORTS = (8000, 5432, 5672, 15672, 6379, 9000, 9001, 9090, 9093)


def _check_command(cmd: list[str]) -> tuple[bool, str]:
    binary = shutil.which(cmd[0])
    if binary is None:
        return False, f"{cmd[0]} 명령을 찾을 수 없습니다."
    res = subprocess.run(cmd, capture_output=True, text=True, timeout=10, check=False)
    if res.returncode != 0:
        return False, (res.stderr or res.stdout).strip()[:160]
    return True, (res.stdout or "ok").strip().splitlines()[0][:120]


def _check_disk_gb(target: Path, min_gb: float) -> tuple[bool, str]:
    usage = shutil.disk_usage(target)
    free_gb = usage.free / (1024**3)
    return free_gb >= min_gb, f"free={free_gb:.1f}GiB (required>={min_gb:.1f}GiB)"


def _check_port_free(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.settimeout(0.5)
        return sock.connect_ex(("127.0.0.1", port)) != 0


def run_checks(min_disk_gb: float) -> dict[str, Any]:
    """사전 점검 항목을 실행해 구조화 결과 사전을 반환한다."""
    docker_ok, docker_msg = _check_command(["docker", "info", "--format", "{{.ServerVersion}}"])
    compose_ok, compose_msg = _check_command(["docker", "compose", "version"])
    disk_ok, disk_msg = _check_disk_gb(Path.cwd(), min_disk_gb)
    busy_ports = [port for port in REQUIRED_PORTS if not _check_port_free(port)]
    checks = [
        {"name": "docker_daemon", "ok": docker_ok, "detail": docker_msg},
        {"name": "docker_compose", "ok": compose_ok, "detail": compose_msg},
        {"name": "disk_space", "ok": disk_ok, "detail": disk_msg},
        {
            "name": "service_ports",
            "ok": len(busy_ports) == 0,
            "detail": "all free" if not busy_ports else f"in-use={busy_ports}",
        },
    ]
    return {"passed": all(item["ok"] for item in checks), "checks": checks}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="온프레미스·폐쇄망 설치 사전 점검 도구")
    parser.add_argument("--min-disk-gb", type=float, default=10.0, help="최소 여유 디스크 용량(GiB)")
    parser.add_argument("--json", action="store_true", dest="as_json", help="JSON 형식으로 출력")
    args = parser.parse_args(argv)

    result = run_checks(args.min_disk_gb)
    if args.as_json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        for item in result["checks"]:
            mark = "OK" if item["ok"] else "FAIL"
            print(f"[{mark:4s}] {item['name']:16s} {item['detail']}")
    return 0 if result["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())

#!/usr/bin/env python3
# ---
# title: gpu_mig_mps_helper
# description: NVIDIA CUDA 드라이버 점검 및 MIG(Multi-Instance GPU)·MPS(Multi-Process Service) 자원 분할 설정기(기본 dry-run)
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-14'
# updated_date: '2026-12-14'
# ---
# [왜] A100/H100 온프레미스·구글 클라우드 GPU 서버에서 다중 문서 추론 인스턴스(vLLM)가 메모리를 안전하게 나눠 쓰도록
#   MIG 파티션 생성과 MPS 데몬 제한 명령을 실수 없이 표준화한다.
# [동작] 기본은 dry-run으로 실행할 nvidia-smi / nvidia-cuda-mps-control 명령을 출력하고 --apply 시에만 실행한다.
# [확인] python3 deploy/gpu/configure_mig_mps.py --mode mig --profile 1g.10gb 출력 및 Ruff 검사로 검증한다.
# [한계] 실제 GPU 커널 적용은 NVIDIA 드라이버가 설치된 리눅스 GPU 호스트에서만 동작한다(macOS에서는 dry-run만 지원).
"""NVIDIA GPU 자원 분할(MIG · MPS) 구성 도우미 CLI."""
from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys


def build_commands(mode: str, gpu_index: int, profile: str, thread_pct: int, mem_limit: str) -> list[list[str]]:
    """선택된 분할 모드(mig | mps)에 맞는 NVIDIA 관리 명령 목록을 생성한다."""
    if mode == "mig":
        return [
            ["nvidia-smi", "-i", str(gpu_index), "-mig", "1"],
            ["nvidia-smi", "mig", "-i", str(gpu_index), "-cgi", profile, "-C"],
            ["nvidia-smi", "-L"],
        ]
    return [
        ["nvidia-smi", "-i", str(gpu_index), "-c", "EXCLUSIVE_PROCESS"],
        ["nvidia-cuda-mps-control", "-d"],
        ["env", f"CUDA_MPS_ACTIVE_THREAD_PERCENTAGE={thread_pct}", f"CUDA_MPS_PINNED_DEVICE_MEM_LIMIT={gpu_index}={mem_limit}"],
    ]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="NVIDIA GPU MIG/MPS 자원 분할 구성 도우미")
    parser.add_argument("--mode", choices=["mig", "mps"], required=True)
    parser.add_argument("--gpu", type=int, default=0, help="대상 GPU 인덱스")
    parser.add_argument("--profile", default="1g.10gb,1g.10gb", help="MIG 프로필(예: 1g.10gb,2g.20gb)")
    parser.add_argument("--thread-pct", type=int, default=50, help="MPS 활성 스레드 비율(%)")
    parser.add_argument("--mem-limit", default="8G", help="MPS 프로세스당 고정 메모리 상한")
    parser.add_argument("--apply", action="store_true", help="실제 호스트에 명령 적용 (미지정 시 dry-run)")
    args = parser.parse_args(argv)

    commands = build_commands(args.mode, args.gpu, args.profile, args.thread_pct, args.mem_limit)
    payload = {
        "mode": args.mode,
        "apply": args.apply,
        "nvidia_smi_found": shutil.which("nvidia-smi") is not None,
        "commands": [" ".join(cmd) for cmd in commands],
    }
    print(json.dumps(payload, ensure_ascii=False, indent=2))
    if not args.apply:
        return 0
    if shutil.which("nvidia-smi") is None:
        print("nvidia-smi가 설치된 리눅스 GPU 호스트에서만 --apply를 실행할 수 있습니다.", file=sys.stderr)
        return 1
    for cmd in commands:
        if cmd[0] == "env":
            continue
        subprocess.run(cmd, check=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

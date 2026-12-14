#!/usr/bin/env python3
# ---
# title: onprem_bundle_airgap
# description: 폐쇄망 반입용 컨테이너 이미지 tar 내보내기·SHA-256 무결성 검증·오프라인 반입 도구
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-14'
# updated_date: '2026-12-14'
# ---
# [왜] 외부 인터넷이 차단된 고객사 폐쇄망에서는 docker pull이 불가능하므로,
#   외부에서 이미지를 tar로 묶어 SHA-256 체크섬과 함께 반입·검증 후 docker load로 적재해야 한다.
# [동작] export 서브커맨드로 이미지 묶음과 bundle-manifest.json을 생성하고, import로 SHA-256 검증 후 적재한다.
# [확인] python3 deploy/onprem/bundle_airgap.py --help 실행 및 Ruff S 검사로 검증한다.
# [한계] 이미지 아키텍처(linux/amd64 vs linux/arm64)는 고객사 서버 CPU와 동일하게 빌드해야 한다.
"""폐쇄망 오프라인 컨테이너 이미지 번들 생성·검증·적재 도구."""
from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
import sys
from pathlib import Path

DEFAULT_IMAGES = (
    "media-orchestrator:local",
    "postgres:17-alpine",
    "rabbitmq:4-management-alpine",
    "redis:7-alpine",
    "ghcr.io/coollabsio/minio:latest",
    "prom/prometheus:v3.2.1",
    "prom/alertmanager:v0.28.1",
)


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        while chunk := fh.read(1024 * 1024):
            digest.update(chunk)
    return digest.hexdigest()


def export_bundle(out_dir: Path, images: tuple[str, ...]) -> int:
    """컨테이너 이미지를 tar 아카이브로 저장하고 SHA-256 매니페스트를 생성한다."""
    out_dir.mkdir(parents=True, exist_ok=True)
    archive_path = out_dir / "media-orchestrator-images.tar"
    subprocess.run(["docker", "save", "-o", str(archive_path), *images], check=True)
    manifest = {
        "schema_version": "airgap-bundle.v1",
        "archive": archive_path.name,
        "sha256": _sha256_file(archive_path),
        "size_bytes": archive_path.stat().st_size,
        "images": list(images),
    }
    (out_dir / "bundle-manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(manifest, ensure_ascii=False, indent=2))
    return 0


def import_bundle(bundle_dir: Path) -> int:
    """SHA-256 체크섬을 대조한 뒤 폐쇄망 호스트 Docker 데몬에 이미지를 적재한다."""
    manifest_path = bundle_dir / "bundle-manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    resolved_dir = bundle_dir.resolve()
    archive_path = (resolved_dir / str(manifest["archive"])).resolve()
    if not archive_path.is_relative_to(resolved_dir):
        print(f"경로 탈출(Path Traversal)이 감지되어 반입을 차단했습니다: {manifest['archive']}", file=sys.stderr)
        return 1
    actual_sha = _sha256_file(archive_path)
    if actual_sha != manifest["sha256"]:
        print(f"체크섬 불일치! expected={manifest['sha256']} actual={actual_sha}", file=sys.stderr)
        return 1
    subprocess.run(["docker", "load", "-i", str(archive_path)], check=True)
    print(f"오프라인 이미지 {len(manifest['images'])}종 무결성 검증 및 적재 완료.")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="폐쇄망 오프라인 컨테이너 이미지 번들 도구")
    sub = parser.add_subparsers(dest="command", required=True)
    exp = sub.add_parser("export", help="이미지 tar 및 SHA-256 매니페스트 생성")
    exp.add_argument("--out", type=Path, required=True)
    imp = sub.add_parser("import", help="SHA-256 검증 후 docker load 실행")
    imp.add_argument("--bundle-dir", type=Path, required=True)
    args = parser.parse_args(argv)
    if args.command == "export":
        return export_bundle(args.out, DEFAULT_IMAGES)
    return import_bundle(args.bundle_dir)


if __name__ == "__main__":
    raise SystemExit(main())

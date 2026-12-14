---
title: weekly-copilot-reviews
description: media-orchestrator 매주 월요일 GitHub Copilot 증분 코드 리뷰 파일 기록 안내
authors: [coralstay]
license: AGPL-3.0-only
status: draft
created_date: '2026-12-14'
updated_date: '2026-12-14'
---

# 주간 GitHub Copilot 코드 리뷰 기록 (`docs/reviews/`)

이 디렉터리는 [`.github/workflows/weekly-copilot-review.yml`](../../.github/workflows/weekly-copilot-review.yml)과 [`scripts/weekly_copilot_review.py`](../../scripts/weekly_copilot_review.py)가 매주 월요일 자동 생성해 기록하는 코드 리뷰 문서를 보관합니다.

## 파일 구성

- `docs/reviews/weekly/YYYY-MM-DD.md`: 해당 주차 증분 변경분(`base_commit..head_commit`)에 대한 GitHub Copilot 코드 리뷰 원문과 메타데이터
- `docs/reviews/LATEST.md`: 가장 최근 주간 리뷰 링크와 누적 주차 목록 인덱스

## 동작 방식

1. 매주 월요일 오전 09:30 한국 표준시(`cron: "30 0 * * 1"`, 협정 세계시 00:30)에 자동 실행됩니다.
2. 직전 주간 리뷰 문서에 기록된 `head_commit`부터 현재 `HEAD`까지의 변경분만 증분 추출합니다(최초 실행 시 최근 7일 커밋 기준).
3. `docs/reviews/`, `docs/reports/`, `references/`, 잠금 파일, `*.bak`은 입력에서 제외하며, 제외 후 변경분이 0건이면 리뷰 파일을 만들지 않고 종료합니다.
4. GitHub Copilot 명령줄 도구는 읽기 전용(`--allow-tool=read`, 쓰기·셸·외부 주소·메모리 도구 차단)으로만 실행되며, 결과는 `chore/weekly-copilot-review` 브랜치의 풀 리퀘스트(Pull Request)로 열립니다.

## 사전 준비 (개인 구독 GitHub Actions 비밀값)

이 저장소는 **개인 `GitHub Copilot` 구독** 기준으로 동작합니다. GitHub 저장소 설정(`Settings > Secrets and variables > Actions`)에 아래 비밀값을 등록해야 합니다.

- 이름: `COPILOT_GITHUB_TOKEN`
- 종류: `Developer settings > Personal access tokens > Fine-grained tokens`에서 **`Copilot Requests`** 권한을 부여한 세분화 개인 접근 토큰(Fine-Grained Personal Access Token)
- 참고: 토큰 만료 전 주기적 갱신이 필요합니다. 전체 지속적 통합·배포 파이프라인과 주간 리뷰 상세 동작은 [지속적 통합·배포 및 주간 코드 리뷰 운영 가이드](../operations/CICD_AND_CODE_REVIEW_GUIDE.md)를 참고하십시오.

## 수동 실행 및 로컬 미리보기

- GitHub 웹 화면의 `Actions > weekly-copilot-review > Run workflow`에서 즉시 실행할 수 있습니다(`review_mode`로 `incremental` 또는 `full-snapshot` 선택 가능).
- 로컬에서 변경 범위와 프롬프트 크기만 미리 확인하려면 다음 명령을 실행합니다.

```bash
python3 scripts/weekly_copilot_review.py --dry-run
```

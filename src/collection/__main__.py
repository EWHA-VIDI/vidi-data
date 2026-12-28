"""python -m src.collection: 동결된 마스터 목록의 담당 샤드만 수집한다."""

import argparse
import os
import sys
import tempfile
from pathlib import Path

from botocore.exceptions import BotoCoreError, ClientError

from .collector import collect_shard
from .youtube import APIError, Budget, YouTubeClient


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--master", required=True)
    parser.add_argument(
        "--shard", required=True, choices=["shard_01", "shard_02", "shard_03"]
    )
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--work", required=True)
    parser.add_argument("--out", required=True)
    parser.add_argument(
        "--budget-file",
        required=True,
        help="같은 Google 프로젝트에서 공유하는 예산 파일",
    )
    parser.add_argument("--daily-budget", type=int, default=8000)
    parser.add_argument("--bucket", default=os.getenv("VIDI_DATA_BUCKET"))
    args = parser.parse_args()
    os.umask(0o077)
    try:
        from .pseudonyms import Pseudonymizer
    except ImportError:
        parser.exit(1, "VIDI-44 가명 처리 모듈을 먼저 머지해야 합니다.\n")
    try:
        remote = None
        if args.bucket:
            import boto3

            from .remote import RemoteShard

            remote = RemoteShard(
                boto3.client("s3"),
                args.bucket,
                args.run_id,
                args.shard,
                args.budget_file,
            )
        client = YouTubeClient(
            os.environ.get("YOUTUBE_API_KEY"),
            Budget(
                args.budget_file,
                args.daily_budget,
                persist=remote.save_budget if remote else None,
            ),
        )
        output = Path(args.out)
        if output.exists():
            output = Path(tempfile.mkdtemp(dir=output.parent)) / output.name
        complete = collect_shard(
            client,
            Pseudonymizer.from_environment(),
            master=args.master,
            shard=args.shard,
            run_id=args.run_id,
            work=args.work,
            output=output,
            remote=remote,
        )
    except (BotoCoreError, ClientError):
        parser.exit(1, "S3 연결·권한·기존 파일을 확인하세요.\n")
    except (APIError, ValueError, FileExistsError, KeyError):
        parser.exit(
            1,
            "수집 설정·입력 또는 체크포인트 검증 실패; 원본 응답·키는 출력하지 않습니다.\n",
        )
    print(f"결과 경로: {output}")
    print(
        "수집 완료"
        if complete
        else "부분 수집 저장 완료; 할당량·실패 내역 확인 후 같은 인자로 재개"
    )
    return 0 if complete else 2


if __name__ == "__main__":
    sys.exit(main())

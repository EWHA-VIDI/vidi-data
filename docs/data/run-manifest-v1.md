# run-manifest v1

담당: 김서현 · VIDI-101

분석 결과를 S3에 모두 올렸다는 표시다. 이 파일이 생기면 S3 알림이 SQS로 가고 BE가 적재를 시작한다(VIDI-114). 실행 가능한 기준은 [`resources/run-manifest-v1.schema.json`](../../resources/run-manifest-v1.schema.json)이다.

## 경로

```text
runs/<run_id>/
├── analysis/schema_v1/
│   ├── candidates.json
│   ├── rows.json
│   └── evidence/<candidateKey>.json
└── run-manifest.json        # 마지막에 올린다
```

수집기도 `runs/` 아래에 `manifest.json`을 올리므로 이름을 다르게 정했다. S3 알림은 `/run-manifest.json`으로 끝나는 키에만 온다.

## 필드

| 필드 | 뜻 |
| --- | --- |
| schemaVersion | `v1` |
| kind | `analysis`. 수집 manifest(`collection`)와 구분한다 |
| runId | 실행 ID. BE는 이 값으로 이미 적재했는지 판단한다 |
| topicId | 서비스 DB의 `topic.topic_id`. 파이프라인에는 주제 정보가 없어 올릴 때 정한다 |
| generatedAt / expiresAt | `candidates.json`의 값과 같다 |
| files[] | `path`(`runs/<run_id>/` 기준 상대 경로), `size`(바이트), `sha256`(소문자 hex) |

- 파일 내용은 [증거 JSON v1](evidence-v1.md)을 따른다.
- 올린 시각은 넣지 않는다. 같은 결과면 manifest도 같아야 끊긴 업로드를 이어 올릴 때 비교할 수 있다.

## 규칙

- 이미 있는 객체는 덮어쓰지 않는다(`IfNoneMatch: *`). 결과나 topicId를 바꾸려면 새 run_id를 쓴다.
- BE는 files의 크기와 sha256이 모두 맞을 때만 적재한다.
- 보관 기한이 지난 수집 데이터는 올리지 않는다. 합성 데이터는 기한을 보지 않는다.

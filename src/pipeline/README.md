# 분석 파이프라인 (`src/pipeline`)

수집부터 웹 화면용 증거 JSON까지 단계별로 실행한다. 노트북 `notebooks/analysis_pipeline.ipynb`에서 셀 하나가 단계 하나다. (VIDI-102)

```bash
python -m pip install -r requirements.txt
python -c 'from src.pipeline import PipelineRun; PipelineRun("run_20261229T000000Z").run()'   # 합성 데이터로 전체 실행
```

## 단계와 산출물

`<ROOT>/<run_id>/` 아래에 저장한다. ROOT 기본값은 `data/runs`이고 gitignore 대상이다.

| 단계 | 폴더 | 하는 일 | 산출물 |
| --- | --- | --- | --- |
| 수집 | `01_collect` | 합성 데이터 생성, 수집한 폴더 읽기, 수집기 실행 중 하나 | 표 3종, `source_manifest.json`, 합성이면 `labels.json` |
| 가명 처리 | `02_pseudonymize` | 가명 ID 형식, 공통 스키마 v1, 보관 기한 검사 | 표 3종, `source.json` |
| 전처리 | `03_preprocess` | 대표 제품 찾기, 제품·고민·효과 표현 가리기 | `comments.parquet` |
| 군집 생성 | `04_cluster` | 같은 제품 댓글을 틀 유사도로 묶기 | `clusters.parquet`, `similarity.npz` |
| 점수 | `05_score` | 계정·문장·시간 신호와 점수 | `candidates.parquet`, `similarity.npz` |
| 출력 | `06_output` | 상위 후보(기본 30개)의 증거 JSON | `candidates.json`, `evidence/`, `rows.json` ([형식](../../docs/data/evidence-v1.md)) |

- 원본 채널·댓글 ID는 디스크에 저장하지 않는다. 수집기와 합성 생성기가 저장 전에 가명으로 바꾸고, 가명 처리 단계는 그 결과를 검사한다.
- 작성자를 모르는 댓글은 계정을 비교할 수 없어 군집에 넣지 않는다. 영상 전체 댓글과 비교하는 기준선 비율에는 넣는다.
- 관련 표현 표 `resources/related_laws.json`은 vidi-backend의 `related-laws.json`과 같은 임시 파일이다. VIDI-105에서 확정본으로 바꾼다.

## 이어서 실행하기

- 끝난 단계에는 `_done.json`(요약, 파일별 SHA-256)이 있다. 같은 `run_id`로 다시 실행하면 파일을 확인하고 건너뛴다.
- 단계는 `.partial-*` 폴더에서 만들고 다 끝난 뒤 이름을 바꾼다. 중간에 끊긴 단계만 처음부터 다시 한다.
- 수집기는 영상별 체크포인트(`checkpoints/<shard>/`)가 있어 끝난 영상 다음부터 이어진다. `VIDI_DATA_BUCKET`이 있으면 체크포인트를 S3에도 저장한다. 수집이 끝난 결과는 `checkpoints/<shard>-collected/`에 남아, 그 뒤에 끊겨도 다시 수집하지 않는다.
- `run.json`에 처음 설정을 남긴다. 단계를 시작할 때마다 비교해 설정, 제품 사전, 법령 표가 바뀌면 멈추므로 새 `run_id`를 쓴다. 앞 단계 산출물이 바뀌어도 멈춘다. 가명 키는 넣었는지만 남기므로 키를 바꾸면 `pseudonym_key_version`도 바꾼다. 코드 변경은 알아내지 못하니 탐지 코드를 고친 뒤에도 새 `run_id`를 쓴다.
- Colab 세션이 사라지면 로컬 디스크도 지워진다. 이어서 하려면 ROOT를 세션 밖에 남는 폴더로 정한다. 실제 수집 데이터를 둘 수 있는 곳은 [저장 규칙](../../docs/data/storage.md)을 따른다.
- 단계 폴더에는 S3용 manifest를 만들지 않는다. 업로드할 때 `publish()`가 만든다.
- 보관 기한(`expires_at`)이 지나면 실행 폴더 전체를 지운다.

## S3에 올리기

`06_output`을 확인한 뒤 `publish()`로 올린다. 결과 파일을 모두 올리고 `run-manifest.json`을 마지막에 쓰면 BE 적재가 시작된다. 형식은 [run-manifest-v1.md](../../docs/data/run-manifest-v1.md)에 있다. (VIDI-101)

```python
import boto3
from src.pipeline import publish

publish(run, boto3.client("s3"), bucket, topic_id=1)  # topic_id는 서비스 DB의 topic.topic_id
```

- 이미 있는 파일은 덮어쓰지 않는다. 끊기면 다시 실행한다. 같은 내용은 건너뛰고, 다른 내용이 있으면 멈춘다.
- 보관 기한이 지난 수집 데이터는 올리지 않는다. 합성 데이터는 기한을 보지 않는다.

## 검증

```bash
python -m unittest tests.test_pipeline tests.test_publish -v
```

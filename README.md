# vidi-data
vidi 데이터 레포지토리입니다.

## 제품 사전 (`resources/product_dict.json`)

댓글에서 제품을 찾을 때 쓰는 참조 파일입니다. 필드 정의, 별칭 규칙, 구분 기준의 상세는 제품 사전 규칙 문서(Notion "데이터 수집 준비 > 02. 제품 사전 규칙과 인지도 구분")에 있습니다.

```python
import json
with open("resources/product_dict.json", encoding="utf-8") as f:
    products = json.load(f)
```

### 인지도 구분 (`awareness_tier`)

| 값 | 뜻 |
| --- | --- |
| `유명` | 수상 이력이 있거나 리뷰 수가 많아 평소 언급량이 많은 제품 |
| `중간` | 유명과 저언급 사이 |
| `저언급` | 수상 이력이 없고 리뷰 수가 적어 평소 언급량이 적은 제품 |

- 구분에 쓰는 수치 기준은 임시값이라 위 Notion 문서에서만 관리합니다.
- 저언급은 평소 언급량이 적다는 통계적 성질만 나타냅니다. 특정 브랜드·제품에 대한 의혹이 아닙니다.

### 판매 상태 (`status`)와 매칭

| 값 | 뜻 | 매칭 |
| --- | --- | --- |
| `active` | 판매 중 | 함 |
| `unknown` | 판매 여부를 확인하지 못함. 시도한 내용은 `status_note`에 있음 | 함 |
| `discontinued` | 단종. 댓글에 계속 나오므로 남김 | 함 |
| `retired` | 사전 범위에서 뺀 제품. ID 재사용을 막으려고 남김 | 안 함 |

## 댓글별 제품 매칭

Python 3.12에서 `python -m pip install -r requirements.txt` 후 `python -m src.product_matcher data/comments.parquet data/mentions.parquet`을 실행한다. 하드 링크를 지원하는 로컬 파일시스템에서 완성된 파일만 새 경로에 게시한다. 원문은 저장하지 않는다.

- comment_id별 서로 다른 제품마다 한 행을 쓴다. 제품이 없으면 brand_id와 line만 남기며 미매칭은 세 값 모두 null이다. 같은 브랜드의 제품을 찾은 경우 브랜드만 따로 세지 않는다.
- 공백·하이픈·가운뎃점을 제거하고 소문자로 비교한다. %와 +는 보존한다. 겹치면 긴 표기를 우선하고 동률은 제품, 라인, 브랜드 순이다. 라인 단독 표기는 사전에서 한 브랜드만 쓰는 리들샷·다이브인에 한해 인정한다. 나머지는 같은 댓글에 브랜드가 필요하다.
- 같은 댓글 안에서 needs_brand, name_needs_brand, needs_context를 확인한다. 단종·판매 미확인 제품을 포함하고 retired는 제외한다. 리뉴얼명도 기존 ID에 연결한다.
- `python -m unittest discover -s tests -p test_product_matcher.py`로 검증한다.

## 데이터 수집 문서

- [저장 형식·S3 공유 경로·재수집·보관 기한](docs/data/storage.md) (VIDI-43)
- [채널·댓글 ID 가명 처리](docs/data/pseudonymization.md) (VIDI-44)
- [공통 스키마 v1](docs/data/schema-v1.md) (VIDI-45)
- [댓글 수집기 실행·호출 예산·중단 후 재개](docs/data/collector.md) (VIDI-45)
- [S3 체크포인트 복구·완료본 공유](docs/data/collector.md#colab-세션-복구-vidi-60) (VIDI-60)
- [증거 JSON v1](docs/data/evidence-v1.md) (VIDI-102)

## 분석 파이프라인

`notebooks/analysis_pipeline.ipynb`에서 수집부터 증거 JSON 출력까지 단계별로 실행한다. 끊기면 같은 `run_id`로 다시 실행해 이어서 한다. 단계별 산출물과 재실행 규칙은 [src/pipeline/README.md](src/pipeline/README.md)에 있다. (VIDI-102)

## 샤드별 후보 JSON 생성 (VIDI-58)

Python 3.12에서 VIDI 단일 Google Cloud 프로젝트의 YOUTUBE_API_KEY를 환경변수로 주입한다. 세 샤드는 프로젝트 할당량을 공유한다. 검색은 하루 100회 범위에서 1과 2를 서로 다른 날에 실행한다. 한도 증액은 공식 신청 절차를 따른다. 1·2는 키워드 검색, 3은 기준선 업로드 목록을 조회한다. 공통 videos.list와 VIDI-63의 필터·중복 배정 규칙을 사용한다.

```bash
python -m src.master_list.candidates 1 --root data/run
python -m src.master_list.candidates 2 --root data/run
python -m src.master_list.candidates 3 --root data/run
python -m src.master_list.candidates publish --root data/run
```

서로 다른 환경에서는 비공개 작업 폴더에 shard_01~03의 source.json을 모은 뒤 publish한다. 원본 캐시와 검색 로그는 Git에 올리지 않고 30일 갱신·삭제 대상에 포함한다. quota 중단 시 같은 명령을 재실행한다. 새 탐색에는 새 root를 쓴다.

candidates/shard_01.json부터 shard_03.json까지는 채널 ID와 제목을 제외한 후보 목록이다. summary.json에서 최소 채널 수와 검수 건수를 확인한다. type_check와 exclude_hints가 있는 영상은 비공개 원본에서 확인하고 동결한 뒤 수집기에 --master로 넘긴다. 댓글 5천 건 이상은 뒤에 배치한다.

검증은 pytest 설치 후 `python -m pytest -q`로 실행한다.

각 source.json의 videos_fetched_at은 해당 샤드의 videos.list 첫 요청 직전 UTC 시각이다. 같은 영상은 이 시각이 가장 늦은 행 전체를 사용한다. 시각이 없으면 새 작업 폴더에서 다시 수집한다.

summary.json의 summary 배열에서 기존 집계를 확인한다. collected_at_min은 모든 샤드의 조회 시각과 검색 이력 searched_at 중 가장 이른 값이며 expires_at은 30일 뒤다. 재발행해도 기한은 늘어나지 않는다.

### 세 샤드 병합

같은 실행의 검수 완료본을 한 디렉터리 아래 `shard_01`, `shard_02`, `shard_03`으로 놓고 실행한다.

```sh
# 검수 완료된 세 샤드가 들어 있는 실제 실행 ID로 바꾼다.
RUN_ID="2026-11-23-run-001"
python -m src.collection.merge data/collected/schema_v1/"$RUN_ID" data/merged/schema_v1/"$RUN_ID"
```

작성자 채널 조회와 일시 오류 재시도는 원본 ID를 가진 수집기가 수행한다. partial인 샤드는 기존 work로 수집을 재개한 뒤 병합한다. 병합기는 각 표의 기본 키마다 최신 collected_at 행을 택한다. 동률이면 샤드 번호가 작은 행을 사용한다. 중복 영상의 선택·제외 샤드는 manifest의 video_overlaps에 기록한다. 파생본도 가장 먼저 만료되는 입력 기한 안에 처리한다.

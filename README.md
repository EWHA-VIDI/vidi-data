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

### 세 샤드 병합

같은 실행의 검수 완료본을 한 디렉터리 아래 `shard_01`, `shard_02`, `shard_03`으로 놓고 실행한다.

```sh
python -m src.collection.merge data/collected/schema_v1/"$RUN_ID" data/merged/schema_v1/"$RUN_ID"
```

작성자 채널 조회와 일시 오류 재시도는 원본 ID를 가진 수집기가 수행한다. partial인 샤드는 기존 work로 수집을 재개한 뒤 병합한다. 병합기는 각 표의 기본 키마다 최신 collected_at 행을 택한다. 동률이면 샤드 번호가 작은 행을 사용한다. 중복 영상의 선택·제외 샤드는 manifest의 video_overlaps에 기록한다. 파생본도 가장 먼저 만료되는 입력 기한 안에 처리한다.

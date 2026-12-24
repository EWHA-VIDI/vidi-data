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

# 증거 JSON v1

담당: 김미리 · VIDI-102

분석 파이프라인의 출력 단계(`06_output`)가 만드는 파일이다. BE 적재(VIDI-114)가 읽고, 후보 상세와 증거 상세 API(VIDI-115, 117, 118)가 이 값으로 응답한다.

실행 가능한 기준은 [`resources/evidence-v1.schema.json`](../../resources/evidence-v1.schema.json)이다. 파이프라인은 파일마다 이 스키마로 검사하고, 다르면 저장하지 않고 멈춘다. 필드를 바꿀 때는 스키마와 이 문서를 함께 고친다.

## 파일

| 파일 | 내용 | 채널 ID |
| --- | --- | --- |
| `candidates.json` | 실행 정보와 후보 목록 (점수순) | 없음 |
| `evidence/<candidateKey>.json` | 후보 하나의 증거 | 없음 |
| `rows.json` | DB 표에 넣을 영상·채널·댓글 행 | 가명 ID 있음. API 응답에 넣지 않는다 |

공통 규칙

- 키는 camelCase, 시각은 UTC `2026-11-18T03:00:00Z`, 점수와 비율은 0~1이다. 화면의 0~100 점수는 BE가 바꾼다.
- 아래 표에 없는 필드는 넣지 않는다. null이 될 수 있는 필드는 표에 적은 것뿐이다.
- 모든 파일에 `schemaVersion`(`v1`)과 `runId`가 있다.
- 댓글 원문이 들어 있으므로 `expiresAt`이 지나면 삭제한다 ([보관 규칙](storage.md)).

## candidates.json

| 필드 | 뜻 | BE 표 |
| --- | --- | --- |
| sourceKind | `synthetic` 또는 `youtube` | 없음 |
| generatedAt / expiresAt | 만든 시각 / 가장 이른 수집 시각 + 30일 | 없음 |
| targetVideoCount / targetCommentCount | 분석한 영상·댓글 수 | analysis_run |
| candidates[].candidateKey | 실행 안에서의 후보 번호 `C001`. DB의 cluster_id와 다르다 | 없음 |
| candidates[].rank | 점수 순위 | 없음 |
| candidates[].productId / productName | 제품 사전 ID(`P0001`)와 제품명 | suspect_cluster.product_id로 변환 |
| candidates[].suspicionScore | 의심 점수, 소수 넷째 자리 | suspect_cluster.suspicion_score |
| candidates[].accountCount / commentCount / videoCount | 군집의 계정·댓글·영상 수 | suspect_cluster |
| candidates[].commentIds | 군집에 든 댓글 가명 ID | cluster_member |
| candidates[].evidenceFile | 증거 파일의 상대 경로 | 없음 |

## evidence/&lt;candidateKey&gt;.json

`candidateKey`, `productId`, `productName`은 후보 목록과 같다.

### signals: 신호별 점수

`account`, `sentence`, `time` 세 개가 항상 있다.

| 필드 | 뜻 | BE 표 |
| --- | --- | --- |
| signalType | `CROSS_VIDEO`(계정), `TEXT_SIMILARITY`(문장), `TIME_SYNC`(시간) | cluster_signal.signal_type |
| value | 신호 점수 | cluster_signal.signal_value |
| contribution | 의심 점수에 더해진 값. 셋을 더하면 suspicionScore다 | cluster_signal.contribution |
| met | 신호 기준을 충족했는지 | 없음 |
| evidences | 수치 근거 문장 | 없음 |

### graph: 관계 그래프

| 필드 | 뜻 |
| --- | --- |
| videos[] | `label`(V1부터), `videoId`, `title`, `accountCount`. 계정 수가 많은 순, 같으면 videoId 순. 전부 담으므로 화면용 상위 6개는 BE가 자른다 |
| edges[] | `accountLabel`이 `videoLabel`에 단 댓글 수 `commentCount` |

### comments: 유사 댓글 비교

업로드 후 경과 시간순이다.

| 필드 | 뜻 |
| --- | --- |
| commentId | 댓글 가명 ID |
| accountLabel | `계정 A`부터. 군집에서 먼저 댓글을 단 순서이며 이 후보 안에서만 같다 |
| videoLabel | graph의 라벨 |
| minutesAfterUpload | 영상 업로드 후 지난 분. 공개 전에 단 댓글은 0 |
| similarity | 군집 안 다른 계정 댓글과의 가장 높은 틀 유사도, 소수 둘째 자리. 비교할 댓글이 없으면 null |
| text | 댓글 원문 |
| commonExpressions[] | 다른 계정 댓글에도 똑같이 나온 연속 두 단어 이상의 `start`, `end`. JavaScript 문자열 위치(UTF-16)이고 end 글자는 포함하지 않는다 |

### timeline: 시간 분포

| 필드 | 뜻 |
| --- | --- |
| bucketHours | 막대 하나의 폭(시간) |
| buckets[] | `fromHour`부터 bucketHours 동안의 `commentCount`. 0건인 구간은 넣지 않는다 |
| earlyWindowHours | 집중 구간 길이. 탐지 기준값 `early_hours` |
| earlyShare | 집중 구간에 달린 군집 댓글 비율. 최초 공개 영상의 게시 전 댓글은 집중 구간에 세지 않는다(`minutesAfterUpload`와 `buckets`에는 0으로 넣는다) |
| baselineEarlyShare | 이 실행의 후보에 들지 않은 같은 제품 댓글의 같은 비율. 그런 댓글이 없으면 null |

### accounts: 관련 계정

댓글 수가 많은 순이다. `accountLabel`, `accountAgeDays`(군집 첫 댓글 때 채널을 만든 지 지난 일수, 모르면 null), `commentCount`, `videoCount`.

### laws: 관련 표현과 조항

위법 여부를 판정하지 않는 참고 정보이며 점수에 쓰지 않는다.

| 필드 | 뜻 |
| --- | --- |
| matches[] | `type`(표현 유형), `count`(댓글 수), `law`, `expressions[]`(`text`, `commentId`, 서로 다른 표현 최대 5개). 댓글 수가 많은 순 |
| commonLaws[] | 모든 후보에 공통으로 보여 줄 법령 |
| law | `name`, `article`, `summary`, `url` |

## rows.json

후보 군집에 든 댓글과, 그 댓글의 영상·작성자·업로더만 담는다. 여러 후보가 같은 영상이나 채널을 쓰면 한 번만 나온다.

| 배열 | 필드 | BE 표 |
| --- | --- | --- |
| videos[] | videoId, uploaderChannelId, title, publishedAt, commentCount(null 가능), collectedAt | video |
| channels[] | channelId, publishedAt(null 가능), subscriberCount(null 가능), collectedAt | channel_account |
| comments[] | commentId, videoId, authorChannelId, parentCommentId(null 가능), text, likeCount(null 가능), publishedAt, collectedAt | comment |

## BE 적재 전에 정할 것

2026-12-29 기준 BE 스키마(vidi-backend #20)와 맞춰 본 결과다. VIDI-101, VIDI-114 담당과 정한다.

1. `similarity`, `baselineEarlyShare`, `evidences`, `met`을 넣을 컬럼이 없다. 증거 JSON을 후보별로 그대로 저장하면 API가 다시 계산하지 않아도 된다.
2. BE의 product_id는 숫자이고 여기서는 제품 사전 ID(`P0001`)다. 둘을 잇는 값이 필요하다.
3. video와 analysis_run에는 topic_id가 필수인데 파이프라인에는 주제 정보가 없다.
4. BE는 지금 기준선 비율을 product_mention에서 세는데, rows.json에는 후보에 들지 않은 댓글이 없다. 1번처럼 저장하면 필요 없다.
5. comment.like_count는 null을 받지 않는다. 좋아요 수를 모르면 0으로 넣을지 정한다.
6. `run-manifest.json`에 넣을 파일은 `candidates.json`, `rows.json`, `evidence/*.json`이다. `_done.json`과 앞 단계 폴더는 적재에 필요 없다.

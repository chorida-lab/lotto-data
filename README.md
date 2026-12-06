# 로또 6/45 결과 피드

로또 가계부 앱이 읽는 당첨 결과 JSON입니다. GitHub Actions가 매주 토요일 추첨 뒤에
결과를 가져와 `data/` 폴더에 저장하고, GitHub Pages로 공개합니다. 서버 비용은 없습니다.

## 처음 한 번 설정

1. Settings → Pages → Build and deployment → Source를 **GitHub Actions**로 선택
2. Actions 탭 → **로또 결과 업데이트** → **Run workflow** (전체 회차를 한 번에 받아 몇 분이면 끝남)
3. `https://chorida-lab.github.io/lotto-data/latest.json` 이 열리면 완료

## 주소

| 파일 | 주소 | 용도 |
|---|---|---|
| 최신 회차 | `https://chorida-lab.github.io/lotto-data/latest.json` | 앱 실행 시 최신 결과 확인 |
| 회차별 | `https://chorida-lab.github.io/lotto-data/rounds/1150.json` | 특정 회차만 필요할 때 |
| 전체 | `https://chorida-lab.github.io/lotto-data/all.json` | 처음 설치 시 한 번에 내려받기 |
| 형식 | `https://chorida-lab.github.io/lotto-data/schema.json` | JSON Schema |

## 형식 (schemaVersion 1)

```json
{
  "schemaVersion": 1,
  "updatedAt": "2024-12-14T21:31:05+09:00",
  "latestRound": 1150,
  "result": {
    "round": 1150,
    "drawDate": "2024-12-14",
    "numbers": [8, 9, 18, 35, 39, 45],
    "bonus": 25,
    "prizes": [
      { "rank": 1, "winners": 17, "amountPerWinner": 1570620309, "totalAmount": 26700545253 },
      { "rank": 2, "winners": 226, "amountPerWinner": 19690668, "totalAmount": 4450090968 },
      { "rank": 3, "winners": 3413, "amountPerWinner": 1303865, "totalAmount": 4450091245 },
      { "rank": 4, "winners": 166846, "amountPerWinner": 50000, "totalAmount": 8342300000 },
      { "rank": 5, "winners": 2626598, "amountPerWinner": 5000, "totalAmount": 13132990000 }
    ],
    "totalSales": 114152034000
  }
}
```

- `rounds/{회차}.json` 은 `result` 안의 내용에 `schemaVersion` 만 붙은 형태입니다.
- `all.json` 은 `result` 대신 `rounds` 배열(회차 오름차순)을 가집니다.
- 금액은 모두 원 단위 정수, 날짜는 한국 시간입니다.
- 형식이 바뀌면 `schemaVersion` 을 올립니다. 앱은 모르는 버전이면 업데이트를 안내하면 됩니다.

## 앱에서 읽는 순서 (권장)

1. 처음 실행: `all.json` 을 받아 로컬 DB에 저장
2. 이후: `latest.json` 만 받아 `latestRound` 가 로컬보다 크면 빠진 회차를 `rounds/{n}.json` 으로 채우기
3. Pages는 몇 분 캐시가 있으니, 토요일 밤 직후에는 결과가 조금 늦게 보일 수 있습니다

## 동작 방식

- 워크플로우: `.github/workflows/update.yml`
  - 토요일: 20:30에 시작해 20:35, 20:36, 20:37, 20:38, 20:39, 20:40, 20:45, 20:50, 21:00, 22:00에 시도하고, 받으면 멈춥니다 (당첨 발표 20:35 무렵). 22:00까지 못 받으면 실패 메일이 1통 옵니다.
  - 토요일 23:00, 24:00에 한 번씩 더 시도합니다. 받을 회차가 없으면 요청 없이 끝나고, 받을 회차가 있는데 실패하면 각각 메일이 1통 옵니다.
  - 그 외 요일: 21:30에 한 번 실행합니다. 받을 회차가 없으면 요청 없이 끝나고, 못 받은 회차가 있는데 실패하면 메일이 1통 옵니다.
  - 시도 시각은 워크플로우의 `TIMES` 로 바꿀 수 있습니다. 실행이 늦게 시작해 이미 지난 시각은 건너뛰고 바로 한 번 시도합니다.
  - 토요일에 끝내 못 받으면 일요일부터 매일 21:30에 한 번씩 다시 시도합니다. 실패 메일은 하루 최대 한 통입니다 (토요일은 22:00, 23:00, 24:00 각 1통, 최대 3통).
  - 동행복권 서버가 짧은 시간의 많은 요청을 끊기 때문에, 요청 사이 3초를 쉬고 실패하면 30초부터 길게 기다립니다.
  - 빠진 회차가 많으면(처음 채울 때) 회차 자리에 `all` 을 넣은 주소로 전체 목록을 한 번에 받습니다. 이 주소는 `LOTTO_API_ALL_URL` 변수로 바꿀 수 있습니다.
  - Actions 탭에서 **Run workflow** 로 언제든 수동 실행할 수 있습니다.
- 스크립트: `scripts/fetch_lotto.py` (파이썬 표준 라이브러리만 사용)
  - 없는 회차만 가져오고, 실패하면 재시도합니다.
  - 당첨 번호만 나오고 당첨자 수·당첨금이 모두 0인 회차(집계 전)는 저장해 두고, 다음 실행에서 다시 받아 덮어씁니다. 토요일에는 집계가 끝날 때까지 정해진 시각마다 다시 시도하고, 끝까지 집계 전이면 받지 못한 것으로 보고 메일을 보냅니다.
  - 중간에 막혀도 받은 회차까지는 저장·배포하고 다음 실행에서 이어 받습니다.

## 엔드포인트가 바뀌었을 때

동행복권의 비공식 주소를 쓰고 있어 언제든 바뀔 수 있습니다.

- 주소만 바뀐 경우: 저장소 **Settings → Secrets and variables → Actions → Variables** 에
  `LOTTO_API_URL` 을 새 주소로 추가합니다. 회차 자리에 `{round}` 를 넣으세요.
- 응답 형식까지 바뀐 경우: 스크립트의 `normalize()` 함수만 고치면 됩니다. 앱이 읽는 형식은 그대로 유지됩니다.

## 로컬에서 실행

```bash
python3 scripts/fetch_lotto.py --out data            # 빠진 회차 모두
python3 scripts/fetch_lotto.py --out data --from-round 1100   # 1100회부터만
```

## 연금복권720+ 피드

로또 피드와 같은 방식으로 `data/pension720/` 에 둡니다.

| 파일 | 주소 |
|---|---|
| 최신 회차 | `https://chorida-lab.github.io/lotto-data/pension720/latest.json` |
| 회차별 | `https://chorida-lab.github.io/lotto-data/pension720/rounds/344.json` |
| 전체 | `https://chorida-lab.github.io/lotto-data/pension720/all.json` |
| 형식 | `https://chorida-lab.github.io/lotto-data/pension720/schema.json` |

```json
{
  "schemaVersion": 1,
  "updatedAt": "2026-12-03T19:20:11+09:00",
  "latestRound": 344,
  "result": { "round": 344, "drawDate": "2026-12-03", "firstGroup": 3, "firstNumber": "418257", "bonusNumber": "377410" }
}
```

- 번호는 앞자리 0을 지키도록 문자열입니다. 당첨금은 등위마다 고정이라 담지 않습니다.
- `latest.json`, `all.json`, `rounds/{회차}.json` 의 관계와 `updatedAt` 규칙은 로또와 같습니다.
- 워크플로우: `.github/workflows/pension720.yml`
  - 목요일: 19:00에 시작해 19:05~19:10은 1분마다, 이후 19:20, 19:30, 20:00, 21:00, 22:00에 시도하고, 받으면 멈춥니다 (추첨 19:05 무렵). 22:00까지 못 받으면 메일 1통.
  - 그 외 요일: 21:40에 한 번. 동행복권이 전체 회차 목록을 한 번에 주므로, 빠진 회차와 정정된 회차를 모두 반영합니다.
  - 로또 워크플로우와 같은 동시 실행 그룹이라 둘이 겹치지 않습니다.
- 스크립트: `scripts/fetch_pension720.py` (표준 라이브러리만 사용). 주소는 `PENSION_API_URL` 변수로 바꿀 수 있습니다.
- 처음 한 번: Actions 탭 → **연금복권 결과 업데이트** → **Run workflow** 로 전체 회차를 받습니다.

```bash
python3 scripts/fetch_pension720.py --out data/pension720
```

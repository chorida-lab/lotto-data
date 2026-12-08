#!/usr/bin/env python3
"""연금복권720+ 당첨 결과를 가져와 data/pension720/ 폴더에 정적 JSON으로 저장합니다.

- 동행복권은 전체 회차 목록을 한 번의 요청으로 돌려주므로(최신 회차가 앞), 매번 목록을 받아
  새 회차와 바뀐 회차만 저장합니다.
- 비공식 엔드포인트이므로 재시도하고, 주소는 환경변수 PENSION_API_URL 로 바꿀 수 있습니다.
- 연금복권은 당첨금이 등위마다 고정이라 1등 조·번호와 보너스 번호만 저장합니다.

표준 라이브러리만 사용합니다 (pip 설치 필요 없음).
"""
import argparse
import datetime as dt
import http.cookiejar
import json
import os
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

API_URL = os.environ.get(
    "PENSION_API_URL",
    "https://www.dhlottery.co.kr/pt720/selectPstPt720WnList.do",
)
HOME_URL = os.environ.get("PENSION_HOME_URL", "https://www.dhlottery.co.kr/")
USER_AGENT = os.environ.get(
    "LOTTO_USER_AGENT",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
)
SCHEMA_VERSION = 1
KST = dt.timezone(dt.timedelta(hours=9))
FIRST_DRAW = dt.date(2020, 5, 7)  # 1회 추첨일 (목요일)
DRAW_RESULT_HOUR_KST = 19  # 목요일 이 시각 이후면 이번 주 회차를 받으러 감 (추첨은 19:05 무렵)


def expected_latest_round(now=None):
    """오늘 날짜 기준으로 결과가 나왔어야 할 최신 회차(추정치)."""
    now = now or dt.datetime.now(KST)
    weeks = (now.date() - FIRST_DRAW).days // 7
    last_draw = FIRST_DRAW + dt.timedelta(weeks=weeks)
    n = weeks + 1
    if now.date() == last_draw and now.hour < DRAW_RESULT_HOUR_KST:
        n -= 1
    return n


def make_opener():
    jar = http.cookiejar.CookieJar()
    opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))
    opener.addheaders = [
        ("User-Agent", USER_AGENT),
        ("Accept-Language", "ko-KR,ko;q=0.9"),
    ]
    return opener


def fetch_list(retries, timeout, backoff):
    """전체 회차 목록(원본 항목 리스트)을 받습니다."""
    last_err = None
    for attempt in range(1, retries + 1):
        try:
            opener = make_opener()
            # 첫 화면을 먼저 열어 쿠키를 받는다. 실패해도 목록 요청은 해 본다.
            try:
                opener.open(HOME_URL, timeout=timeout).read()
            except Exception as e:
                print(f"  ! 첫 화면 열기 실패(계속 진행): {e}", file=sys.stderr)
            req = urllib.request.Request(API_URL, headers={
                "Accept": "application/json, text/javascript, */*; q=0.01",
                "X-Requested-With": "XMLHttpRequest",
                "Referer": HOME_URL,
            })
            with opener.open(req, timeout=timeout) as resp:
                body = resp.read().decode("utf-8", errors="replace")
            if not body.lstrip().startswith("{"):
                raise ValueError(f"JSON이 아닌 응답(점검·차단 화면일 수 있음): {body[:120]!r}")
            items = ((json.loads(body) or {}).get("data") or {}).get("result")
            if not isinstance(items, list) or not items:
                raise ValueError("응답에 data.result 목록이 없음")
            return items
        except (urllib.error.URLError, TimeoutError, ValueError, ConnectionError) as e:
            last_err = e
            print(f"  ! 목록 시도 {attempt}/{retries} 실패: {e}", file=sys.stderr)
            if attempt < retries:
                time.sleep(backoff * 2 ** (attempt - 1))
    raise RuntimeError(f"{retries}회 시도 모두 실패: {last_err}")


def six_digits(value, what):
    text = str(value if value is not None else "").strip()
    if len(text) != 6 or not text.isdigit():
        raise ValueError(f"{what}가 6자리 숫자가 아님: {value!r}")
    return text


def normalize_item(item):
    """동행복권 응답 항목을 앱이 읽는 형식으로 바꿉니다. 형식이 이상하면 ValueError."""
    round_no = int(item["psltEpsd"])
    group = int(str(item["wnBndNo"]).strip())
    if not 1 <= group <= 5:
        raise ValueError(f"{round_no}회 1등 조가 이상함: {group}")
    first = six_digits(item.get("wnRnkVl"), f"{round_no}회 1등 번호")
    bonus = six_digits(item.get("bnsRnkVl"), f"{round_no}회 보너스 번호")
    ymd = str(item.get("psltRflYmd") or "").strip()
    if len(ymd) != 8 or not ymd.isdigit():
        raise ValueError(f"{round_no}회 추첨일이 이상함: {ymd!r}")
    draw_date = f"{ymd[0:4]}-{ymd[4:6]}-{ymd[6:8]}"
    expected = FIRST_DRAW + dt.timedelta(weeks=round_no - 1)
    if draw_date != expected.isoformat():
        # 회차-날짜 계산과 다르면 데이터를 의심한다 (설·추석 휴무로 밀린 적은 아직 없음).
        print(f"  ! {round_no}회 추첨일 {draw_date} 이 계산값 {expected} 과 다름", file=sys.stderr)
    return {
        "round": round_no,
        "drawDate": draw_date,
        "firstGroup": group,
        "firstNumber": first,
        "bonusNumber": bonus,
    }


def write_json(path, obj, compact=False):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    with tmp.open("w", encoding="utf-8") as f:
        if compact:
            json.dump(obj, f, ensure_ascii=False, separators=(",", ":"))
        else:
            json.dump(obj, f, ensure_ascii=False, indent=2)
        f.write("\n")
    tmp.replace(path)


def load_saved(rounds_dir):
    have = {}
    for p in rounds_dir.glob("*.json"):
        try:
            d = json.loads(p.read_text(encoding="utf-8"))
            have[int(d["round"])] = {k: v for k, v in d.items() if k != "schemaVersion"}
        except Exception as e:  # 깨진 파일은 다시 받음
            print(f"  ! {p} 읽기 실패, 다시 받습니다: {e}", file=sys.stderr)
    return have


def merge(have, items):
    """받은 목록을 저장된 회차와 합칩니다. 새로 생기거나 바뀐 회차 번호 목록을 돌려줍니다."""
    changed, bad = [], 0
    for item in items:
        try:
            rec = normalize_item(item)
        except Exception as e:
            bad += 1
            print(f"  ! 항목 하나를 건너뜀: {e}", file=sys.stderr)
            continue
        n = rec["round"]
        if have.get(n) != rec:
            if n in have:
                print(f"  * {n}회 정정: {have[n]} → {rec}")
            have[n] = rec
            changed.append(n)
    if bad:
        print(f"  이상한 항목 {bad}개")
    return sorted(changed)


def write_feed(out, have, changed):
    rounds_dir = out / "rounds"
    for n in changed:
        write_json(rounds_dir / f"{n}.json", {"schemaVersion": SCHEMA_VERSION, **have[n]})
    if have and (changed or not (out / "latest.json").exists() or not (out / "all.json").exists()):
        now = dt.datetime.now(KST).isoformat(timespec="seconds")
        latest_no = max(have)
        write_json(out / "latest.json", {
            "schemaVersion": SCHEMA_VERSION,
            "updatedAt": now,
            "latestRound": latest_no,
            "result": have[latest_no],
        })
        write_json(out / "all.json", {
            "schemaVersion": SCHEMA_VERSION,
            "updatedAt": now,
            "latestRound": latest_no,
            "rounds": [have[n] for n in sorted(have)],
        }, compact=True)


def parse_attempt_times(text, now_kst):
    """'HH:MM', 'HH:MM:SS', 'HH:MM-HH:MM/초'(그 사이를 초 간격으로)를 쉼표로 이은 값을
    오늘(KST) 시각 목록으로 바꾼다. 24시 이상은 다음 날."""
    def at(t):
        parts = [int(v) for v in t.split(":")] + [0]
        h, m, sec = parts[0], parts[1], parts[2]
        day = now_kst.date() + dt.timedelta(days=h // 24)
        return dt.datetime.combine(day, dt.time(h % 24, m, sec), KST)

    times = []
    for item in (x.strip() for x in text.split(",")):
        if not item:
            continue
        if "-" in item:
            span, _, step = item.partition("/")
            start, end = (at(v.strip()) for v in span.split("-"))
            step = dt.timedelta(seconds=int(step or 60))
            t = start
            while t <= end:
                times.append(t)
                t += step
        else:
            times.append(at(item))
    return sorted(set(times))


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--out", default="data/pension720", help="출력 폴더 (기본: data/pension720)")
    ap.add_argument("--retries", type=int, default=4)
    ap.add_argument("--backoff", type=float, default=30, help="재시도 첫 대기 초 (이후 두 배씩)")
    ap.add_argument("--timeout", type=float, default=30)
    ap.add_argument("--fail-if-missing", action="store_true",
                    help="끝났을 때 최신 회차를 못 받았으면 실패로 끝냄")
    ap.add_argument("--attempt-times", default="",
                    help="최신 회차가 없으면 이 한국 시각들에 다시 시도 (예: 19:20,19:40:30 또는 19:04-19:30/15). "
                         "이미 지난 시각은 건너뜀. 빈 값이면 한 번만 시도")
    args = ap.parse_args()

    out = Path(args.out)
    (out / "rounds").mkdir(parents=True, exist_ok=True)
    have = load_saved(out / "rounds")
    target = expected_latest_round()
    print(f"저장된 회차 {len(have)}개, 목표 {target}회")

    now_kst = dt.datetime.now(KST)
    times = [t for t in parse_attempt_times(args.attempt_times, now_kst) if t > now_kst]

    plan = [None] + times  # None = 지금 바로
    changed, error = [], None
    for k, when in enumerate(plan):
        if when is not None:
            if target in have:
                break
            wait = (when - dt.datetime.now(KST)).total_seconds()
            if wait > 0:
                time.sleep(wait)
        try:
            items = fetch_list(args.retries if k == 0 else 1, args.timeout, args.backoff)
        except Exception as e:
            error = e
            print(f"  x 시도 {k + 1}/{len(plan)} 실패: {e}", file=sys.stderr)
            continue
        error = None
        for n in merge(have, items):
            if n not in changed:
                changed.append(n)
        if target in have:
            break
        print(f"  - {target}회: 아직 결과 없음 (시도 {k + 1}/{len(plan)})")

    write_feed(out, have, sorted(changed))
    print(f"추가·정정 {len(changed)}개" + (f" ({min(changed)}~{max(changed)}회)" if changed else "")
          + f", 최신 {max(have) if have else '-'}회")
    if error and not changed:
        print(f"오류로 중단: {error}", file=sys.stderr)
        return 1
    if args.fail_if_missing and target not in have:
        print(f"{target}회를 받지 못했습니다.", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())

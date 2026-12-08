#!/usr/bin/env python3
"""로또 6/45 당첨 결과를 가져와 data/ 폴더에 정적 JSON으로 저장합니다.

- 이미 저장된 회차는 건너뛰고, 없는 회차만 추가합니다.
- 비공식 엔드포인트이므로 재시도하고, 실패해도 이미 받은 회차는 저장합니다.
- 엔드포인트는 환경변수 LOTTO_API_URL 로 바꿀 수 있습니다 ({round} 자리에 회차가 들어감).

표준 라이브러리만 사용합니다 (pip 설치 필요 없음).
"""
import argparse
import datetime as dt
import json
import os
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

API_URL = os.environ.get(
    "LOTTO_API_URL",
    "https://www.dhlottery.co.kr/lt645/selectPstLt645Info.do?srchLtEpsd={round}",
)
USER_AGENT = os.environ.get(
    "LOTTO_USER_AGENT",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
)
# 회차 자리에 숫자가 아닌 값(all)을 넣으면 전체 회차 목록이 한 번에 온다 (2026-12 확인).
# 처음 채울 때 회차별 요청을 수백 번 보내면 서버가 막기 때문에 이것을 먼저 쓴다.
API_ALL_URL = os.environ.get("LOTTO_API_ALL_URL") or API_URL.format(round="all")
BULK_THRESHOLD = 5  # 빠진 회차가 이보다 많으면 전체 목록을 먼저 시도
SCHEMA_VERSION = 1
KST = dt.timezone(dt.timedelta(hours=9))
FIRST_DRAW = dt.date(2002, 12, 7)  # 1회 추첨일 (토요일)
DRAW_RESULT_HOUR_KST = 20  # 토요일 이 시각 이후면 이번 주 회차를 받으러 감 (발표는 20:35 무렵)


class NotYetDrawn(Exception):
    """응답은 정상인데 해당 회차 데이터가 아직 없음."""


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


def is_pending(rec):
    """당첨 번호는 나왔지만 당첨자 수와 당첨금이 아직 집계되지 않은 회차인지.

    추첨 직후에는 번호만 있고 등수별 값이 모두 0으로 온다. 이런 회차는 저장은 하되
    다음 실행에서 다시 받아 덮어쓴다. 실제로 모든 등수 당첨자가 0명인 회차는 없다.
    """
    return all(int(p.get("winners") or 0) == 0 and int(p.get("amountPerWinner") or 0) == 0
               for p in rec.get("prizes") or [])


def expected_latest_round(now=None):
    """오늘 날짜 기준으로 결과가 나왔어야 할 최신 회차(추정치)."""
    now = now or dt.datetime.now(KST)
    weeks = (now.date() - FIRST_DRAW).days // 7
    last_draw = FIRST_DRAW + dt.timedelta(weeks=weeks)
    n = weeks + 1
    if now.date() == last_draw and now.hour < DRAW_RESULT_HOUR_KST:
        n -= 1
    return n


def http_get_json(url, retries, timeout, backoff):
    last_err = None
    for attempt in range(1, retries + 1):
        try:
            req = urllib.request.Request(
                url,
                headers={
                    "User-Agent": USER_AGENT,
                    "Accept": "application/json, text/javascript, */*; q=0.01",
                    "Accept-Language": "ko-KR,ko;q=0.9",
                    "X-Requested-With": "XMLHttpRequest",
                    "Referer": "https://www.dhlottery.co.kr/",
                },
            )
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                body = resp.read().decode("utf-8", errors="replace")
            try:
                return json.loads(body)
            except json.JSONDecodeError:
                # 점검 페이지나 차단 페이지(HTML)가 오는 경우
                raise ValueError(f"JSON이 아닌 응답: {body[:120]!r}")
        except (urllib.error.URLError, TimeoutError, ValueError, ConnectionError) as e:
            last_err = e
            print(f"  ! {url} 시도 {attempt}/{retries} 실패: {e}", file=sys.stderr)
            if attempt < retries:
                # 짧은 시간에 요청이 많으면 서버가 응답을 끊으므로 길게 쉰다 (30, 60, 120초...)
                time.sleep(backoff * 2 ** (attempt - 1))
    raise RuntimeError(f"{retries}회 시도 모두 실패: {last_err}")


def items_of(raw):
    return ((raw or {}).get("data") or {}).get("list") or []


def normalize(raw, round_no):
    """동행복권 응답을 앱이 읽는 형식으로 바꿉니다. 형식이 이상하면 ValueError."""
    item = next((x for x in items_of(raw) if int(x.get("ltEpsd", -1)) == round_no), None)
    if item is None:
        raise NotYetDrawn(round_no)
    return normalize_item(item, round_no)


def normalize_item(item, round_no):

    numbers = sorted(int(item[f"tm{i}WnNo"]) for i in range(1, 7))
    bonus = int(item["bnsWnNo"])
    if len(set(numbers)) != 6 or not all(1 <= n <= 45 for n in numbers + [bonus]) or bonus in numbers:
        raise ValueError(f"{round_no}회 번호가 이상함: {numbers} + {bonus}")

    ymd = str(item["ltRflYmd"])
    draw_date = f"{ymd[0:4]}-{ymd[4:6]}-{ymd[6:8]}"

    prizes = []
    for r in range(1, 6):
        prizes.append({
            "rank": r,
            "winners": int(item.get(f"rnk{r}WnNope") or 0),
            "amountPerWinner": int(item.get(f"rnk{r}WnAmt") or 0),
            "totalAmount": int(item.get(f"rnk{r}SumWnAmt") or 0),
        })

    return {
        "round": round_no,
        "drawDate": draw_date,
        "numbers": numbers,
        "bonus": bonus,
        "prizes": prizes,
        "totalSales": int(item.get("wholEpsdSumNtslAmt") or 0),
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


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--out", default="data", help="출력 폴더 (기본: data)")
    ap.add_argument("--from-round", type=int, default=1, help="처음 채울 때 시작 회차 (기본: 1)")
    ap.add_argument("--to-round", type=int, default=0, help="마지막 회차 (기본: 날짜로 추정)")
    ap.add_argument("--max-per-run", type=int, default=150, help="한 번에 가져올 최대 회차 수")
    ap.add_argument("--delay", type=float, default=3, help="요청 사이 대기 초")
    ap.add_argument("--retries", type=int, default=4)
    ap.add_argument("--backoff", type=float, default=30, help="재시도 첫 대기 초 (이후 두 배씩)")
    ap.add_argument("--timeout", type=float, default=15)
    ap.add_argument("--fail-if-missing", action="store_true",
                    help="끝났을 때 최신 회차를 못 받았으면 (아직 발표 전이어도) 실패로 끝냄")
    ap.add_argument("--attempt-times", default="",
                    help="최신 회차를 이 한국 시각들에 시도 (예: 21:36,21:37:30 또는 20:34-21:00/15). "
                         "이미 지난 시각은 건너뛰고 바로 한 번 시도. 빈 값이면 바로 한 번만 시도")
    ap.add_argument("--stop-when-numbers", action="store_true",
                    help="최신 회차 번호가 나오면 당첨금 집계를 기다리지 않고 멈춤 "
                         "(--fail-if-missing은 번호가 없을 때만 실패)")
    args = ap.parse_args()
    now_kst = dt.datetime.now(KST)
    attempt_times = parse_attempt_times(args.attempt_times, now_kst)

    out = Path(args.out)
    rounds_dir = out / "rounds"
    rounds_dir.mkdir(parents=True, exist_ok=True)

    have = {}
    for p in rounds_dir.glob("*.json"):
        try:
            d = json.loads(p.read_text(encoding="utf-8"))
            have[int(d["round"])] = d
        except Exception as e:  # 깨진 파일은 다시 받음
            print(f"  ! {p} 읽기 실패, 다시 받습니다: {e}", file=sys.stderr)

    # 집계 전에 저장된 회차는 다시 받을 대상에 넣는다.
    pending = {n for n, d in have.items() if is_pending(d)}
    if pending:
        print(f"집계 전 회차 {len(pending)}개를 다시 받습니다: {sorted(pending)}")

    def need(n):
        return n not in have or n in pending

    target = args.to_round or expected_latest_round()
    # 최신 회차부터 거꾸로 받는다. 처음 채우는 중에도 latest.json 이 바로 최신 회차를 가리키게 하기 위해서.
    missing = sorted((n for n in range(args.from_round, target + 1) if need(n)), reverse=True)[: args.max_per_run]
    print(f"저장된 회차 {len(have)}개, 목표 {target}회, 가져올 회차 {len(missing)}개")

    added, error = [], None

    def save(n, rec):
        old = have.get(n)
        if old is not None and {k: v for k, v in old.items() if k != "schemaVersion"} == rec:
            return  # 바뀐 것 없음 (집계 전 그대로 등)
        write_json(rounds_dir / f"{n}.json", {"schemaVersion": SCHEMA_VERSION, **rec})
        have[n] = rec
        added.append(n)
        if is_pending(rec):
            pending.add(n)
        else:
            pending.discard(n)

    all_missing = [n for n in range(args.from_round, target + 1) if need(n)]
    if len(all_missing) > BULK_THRESHOLD:
        print(f"빠진 회차가 {len(all_missing)}개라 전체 목록을 한 번에 받습니다: {API_ALL_URL}")
        try:
            raw = http_get_json(API_ALL_URL, args.retries, max(args.timeout, 60), args.backoff)
            bad = 0
            for item in items_of(raw):
                try:
                    n = int(item["ltEpsd"])
                    if not need(n) or n < args.from_round:
                        continue
                    save(n, normalize_item(item, n))
                except Exception as e:
                    bad += 1
                    print(f"  ! 전체 목록의 항목 하나를 건너뜀: {e}", file=sys.stderr)
            print(f"  전체 목록에서 {len(added)}개 추가, 이상한 항목 {bad}개")
        except Exception as e:
            print(f"  ! 전체 목록 받기 실패, 회차별로 받습니다: {e}", file=sys.stderr)
        missing = sorted((n for n in all_missing if need(n)), reverse=True)[: args.max_per_run]

    # 최신 회차는 정해진 한국 시각들에 시도한다 (예: 토 21:36 ~ 21:50).
    if attempt_times and missing and missing[0] == target:
        missing = missing[1:]
        last_err = None
        future = [t for t in attempt_times if t > now_kst]
        plan = ([None] if len(future) < len(attempt_times) else []) + future  # None = 지금 바로
        print("시도 예정: " + ", ".join("지금" if t is None else t.strftime("%H:%M:%S") for t in plan))
        for k, when in enumerate(plan):
            if when is not None:
                wait = (when - dt.datetime.now(KST)).total_seconds()
                if wait > 0:
                    time.sleep(wait)
            try:
                raw = http_get_json(API_URL.format(round=target), 1, args.timeout, 0)
                rec = normalize(raw, target)
            except NotYetDrawn:
                last_err = None
                print(f"  - {target}회: 아직 결과 없음 (시도 {k + 1}/{len(plan)})")
                continue
            except Exception as e:
                last_err = e
                print(f"  ! {target}회 시도 {k + 1}/{len(plan)} 실패: {e}", file=sys.stderr)
                continue
            save(target, rec)
            last_err = None
            if is_pending(rec) and args.stop_when_numbers:
                print(f"  ~ {target}회 번호만 나옴, 여기서 멈춤 (집계는 다음 작업에서 확인)")
                break
            if is_pending(rec):
                # 번호는 저장해 두고, 당첨금 집계가 끝날 때까지 다음 시각에 다시 시도한다.
                print(f"  ~ {target}회 번호만 나옴, 당첨금 집계 전 (시도 {k + 1}/{len(plan)})")
                continue
            print(f"  + {target}회 {rec['drawDate']} {rec['numbers']} + {rec['bonus']}")
            break
        if last_err:
            error = last_err
        if missing:
            time.sleep(args.delay)

    for i, n in enumerate(missing):
        try:
            raw = http_get_json(API_URL.format(round=n), args.retries, args.timeout, args.backoff)
            rec = normalize(raw, n)
        except NotYetDrawn:
            print(f"  - {n}회: 아직 결과 없음, 건너뜁니다")
            continue
        except Exception as e:
            error = e
            print(f"  x {n}회 실패: {e}", file=sys.stderr)
            break
        save(n, rec)
        print(f"  {'~' if is_pending(rec) else '+'} {n}회 {rec['drawDate']} {rec['numbers']} + {rec['bonus']}"
              + (" (당첨금 집계 전)" if is_pending(rec) else ""))
        if i < len(missing) - 1:
            time.sleep(args.delay)

    if have and (added or not (out / "latest.json").exists() or not (out / "all.json").exists()):
        now = dt.datetime.now(KST).isoformat(timespec="seconds")
        latest_no = max(have)
        latest = {k: v for k, v in have[latest_no].items() if k != "schemaVersion"}
        write_json(out / "latest.json", {
            "schemaVersion": SCHEMA_VERSION,
            "updatedAt": now,
            "latestRound": latest_no,
            "result": latest,
        })
        write_json(out / "all.json", {
            "schemaVersion": SCHEMA_VERSION,
            "updatedAt": now,
            "latestRound": latest_no,
            "rounds": [{k: v for k, v in have[n].items() if k != "schemaVersion"} for n in sorted(have)],
        }, compact=True)

    remaining = len([n for n in range(args.from_round, target + 1) if need(n)])
    print(f"추가 {len(added)}개" + (f" ({min(added)}~{max(added)}회)" if added else "") + f", 남은 회차 {remaining}개")
    if error:
        print(f"오류로 중단: {error}", file=sys.stderr)
        # 이번에 조금이라도 받았다면 다음 실행에서 이어서 받으면 되므로 실패로 보지 않는다.
        # 하나도 못 받았으면 실패로 표시해 메일 알림이 가게 한다.
        if not args.fail_if_missing:
            return 0 if added else 1
    if args.fail_if_missing and (target not in have if args.stop_when_numbers else need(target)):
        print(f"{target}회를 받지 못했습니다" + (" (당첨금 집계 전)." if target in have else "."), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())

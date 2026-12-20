"""지난 수집 시각 참고표 만들기 (2026-12-20, 이슈 #5) — 조회 전용, DB 를 고치지 않는다.

왜: 옵션(option_daily)·추정치(eps_snapshot) 스냅샷은 v34 전까지 '몇 시에 받았는지'가 DB 에 없다. 실행 로그는 보존 기간이 지나면
  사라지므로, Actions 실행 목록(실행 시작 시각)을 세션 날짜와 맞춰 표로 남긴다. v34 부터는 수집기가 직접 적는다
  (us_options.db snapshot_log.started_utc · us_analyst.db run_log.started_utc) — 이 표는 그 전 구간용이다.

만드는 법(외부 조회는 실행 목록 1회):
    gh run list --repo sj951027/us-screener --workflow collect-data.yml --limit 400 \
        --json databaseId,createdAt,event,conclusion > runs.json
    python research/collect_times_20261220.py runs.json <정본을 푼 us-screener-data 폴더> research/collect_times_20261220.csv

세션 날짜 = 실행 시작 시각(미국 동부)에서 그때의 경계 시각을 뺀 날짜. 경계는 코드 이력에서 읽었다:
  - ~2026-09-19 실행: 0시(us_options_collector.et_today 가 미국 동부 달력 날짜 그대로 — 커밋 3365434)
  - 2026-09-22 실행부터: 06시 (v11, 커밋 1e5b3bf 09-20)
  - 2026-10-03 실행부터: 09시 (v22, 워크플로 커밋 2eddf05 10-03 00:34 KST)
읽는 법:
  - opt_log / eps = 그 세션 날짜가 정본의 snapshot_log / eps_snapshot 에 있는가(1/0). 0 이면 그 실행은 스냅샷을 건너뛰었거나(휴장·세션 불일치) 못 받았다.
  - 같은 세션에 실행이 여럿이면: 옵션은 스냅샷을 받은 **마지막** 실행의 값으로 덮였고(INSERT OR REPLACE), 추정치는 **처음** 받은 실행의 값이다(이미 있으면 건너뜀).
    어느 실행이 실제로 받았는지는 이 표만으로는 확정되지 않는다 — n_runs 가 2 이상인 세션은 로그가 남아 있을 때 확인한다.
  - start_utc 는 **실행 시작 시각**이지 스텝 시작 시각이 아니다. 옵션 스텝은 실행 시작 약 11분 뒤, 추정치 스텝은 약 24분 뒤에 시작했다
    (2026-12-19 실행 1회 — 정본 DB 파일 수정 시각과 기록된 소요 시간으로 역산. 주간 SEC 벌크가 낀 날은 더 늦다).
"""
import csv
import datetime as dt
import json
import sqlite3
import sys
from pathlib import Path
from zoneinfo import ZoneInfo

ET, UTC = ZoneInfo("America/New_York"), dt.timezone.utc
FIRST_RUN = dt.datetime(2026, 8, 31, tzinfo=UTC)   # 옵션 스냅샷 첫 적재(v05, 08-30 커밋) 뒤의 실행부터
ROLLOVER = [(dt.datetime(2026, 10, 3, tzinfo=UTC), 9), (dt.datetime(2026, 9, 20, 15, tzinfo=UTC), 6), (FIRST_RUN, 0)]   # (이 시각 뒤 실행, 경계 시)


def rollover_h(t):
    return next(h for since, h in ROLLOVER if t >= since)


def main(runs_json, data_dir, out_csv):
    runs = json.loads(Path(runs_json).read_text(encoding="utf-8"))
    d = Path(data_dir)
    o = sqlite3.connect(f"file:{(d / 'us_options.db').as_posix()}?mode=ro", uri=True)
    a = sqlite3.connect(f"file:{(d / 'us_analyst.db').as_posix()}?mode=ro", uri=True)
    opt = {x for (x,) in o.execute("SELECT date FROM snapshot_log")}
    eps = {x for (x,) in a.execute("SELECT DISTINCT date FROM eps_snapshot")}
    rows = []
    for r in sorted(runs, key=lambda x: x["createdAt"]):
        t = dt.datetime.strptime(r["createdAt"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC)
        if t < FIRST_RUN:
            continue
        h = rollover_h(t)
        et = t.astimezone(ET)
        s = (et - dt.timedelta(hours=h)).strftime("%Y%m%d")
        rows.append({"session": s, "run_id": r["databaseId"], "start_utc": t.strftime("%Y-%m-%dT%H:%M:%SZ"),
                     "start_et": et.strftime("%Y-%m-%d %H:%M"), "event": r["event"], "conclusion": r.get("conclusion") or "",
                     "rollover_h": h, "opt_log": int(s in opt), "eps": int(s in eps)})
    n = {}
    for x in rows:
        n[x["session"]] = n.get(x["session"], 0) + 1
    for x in rows:
        x["n_runs"] = n[x["session"]]
    with open(out_csv, "w", encoding="utf-8", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=list(rows[0]), lineterminator="\n")
        w.writeheader()
        w.writerows(rows)
    mapped = {x["session"] for x in rows}
    print(f"실행 {len(rows)}개 → {out_csv}")
    print(f"옵션 로그 세션 {len(opt)}개 중 실행이 대응된 세션 {len(opt & mapped)}개 · 대응 안 된 세션 {sorted(opt - mapped)}")
    print(f"추정치 세션 {len(eps)}개 중 실행이 대응된 세션 {len(eps & mapped)}개 · 대응 안 된 세션 {sorted(eps - mapped)}")
    print(f"실행이 둘 이상 대응된 세션: {sorted(s for s, k in n.items() if k > 1)}")


if __name__ == "__main__":
    if len(sys.argv) != 4:
        print(__doc__)
        sys.exit(2)
    main(*sys.argv[1:])

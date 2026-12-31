# -*- coding: utf-8 -*-
"""보고서의 실측 숫자를 다시 만드는 스크립트(읽기 전용 · 네트워크 0).
사용: python measure.py <정본 us-screener-data> [<주간 백업 us-screener-data>] [<실행 로그 폴더>] → out_measure.txt
  주간 백업 = Release us-data-weekly.tar.gz(12-26 게시 = 12-25 실행 직후 상태). 로그 폴더 = `gh run view <id> --log` 를 collect-us-data_*.log 로 저장한 것."""
import csv
import re
import sqlite3
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.dont_write_bytecode = True
sys.path.insert(0, str(ROOT))
sys.stdout.reconfigure(encoding="utf-8", errors="replace")
LINES = []


def say(*a):
    s = " ".join(str(x) for x in a)
    print(s, flush=True)
    LINES.append(s)


def ro(folder, name):
    return sqlite3.connect(f"file:{Path(folder).as_posix()}/{name}?mode=ro", uri=True)


def latest_gap(data):
    """① us_latest.csv 에 없는 종목을 상장 목록 → 이름 필터 → 봉 → 가드 → 252거래일 이력 순으로 가른다."""
    import pandas as pd
    from us_ohlcv_collector import name_excluded
    px, seed = ro(data, "us_ohlcv.db"), ro(data, "us_seed.db")
    with open(ROOT / "docs" / "data" / "us_latest.csv", encoding="utf-8-sig", newline="") as fh:
        rows = list(csv.DictReader(fh))
    D, page = rows[0]["date"], {r["symbol"] for r in rows}
    ld = seed.execute("SELECT MAX(date) FROM listing_daily").fetchone()[0]
    L = seed.execute("SELECT symbol, name, etf FROM listing_daily WHERE date=?", (ld,)).fetchall()
    y = lambda s: s.replace(".", "-").replace("$", "-P")
    etf, non = {y(s) for s, _, e in L if e == "Y"}, [(y(s), n) for s, n, e in L if e != "Y"]
    uni = {s: n for s, n in non if not name_excluded(n)}
    say(f"① us_latest.csv {D} · 상장 목록 {ld}: 목록 {len(L):,} = ETF {len(etf):,} + 비ETF {len(non):,} → 이름 제외(워런트·유닛·라이츠 등) {len(non) - len(uni):,} → 수집 대상 {len(uni):,} → 페이지 {len(page):,}")
    say(f"   페이지에 섞인 ETF {len(page & etf)} · 페이지에 있으나 목록에 없는 종목 {len(page - set(uni))} · ETF 칸이 Y/N 이 아닌 행 {seed.execute('''SELECT COUNT(*) FROM listing_daily WHERE COALESCE(etf,'') NOT IN ('Y','N')''').fetchone()[0]}")
    td = [d for (d,) in px.execute("SELECT date FROM daily_ohlcv WHERE symbol='AAPL' AND date<=? ORDER BY date DESC LIMIT 253", (D,))]
    q = pd.read_sql("SELECT symbol, date, close, adj_close, volume FROM daily_ohlcv WHERE date>=?", px, params=(td[-1],))
    last = q.groupby("symbol").date.agg(["min", "max"])
    never = sorted(s for s in uni if s not in last.index)
    today = set(q[q.date == D].symbol)
    late = sorted(s for s in uni if s in last.index and s not in today)
    say(f"   한 해 안에 봉이 하나도 없는 대상 {never} · 당일 봉 없음 {len(late)}(하이픈 코드 {sum('-' in s for s in late)}, 그 밖 {[s for s in late if '-' not in s]})")
    t = q[q.date == D].set_index("symbol")
    w = q[q.date.isin(td[:20])]
    amt = (w.close * w.volume).groupby(w.symbol).mean()
    cand = [s for s in uni if s in today and s not in page and t.close[s] >= 5 and amt[s] >= 1e6]
    old = set(q[q.date == td[252]].symbol)
    short, rest = [s for s in cand if s not in old], [s for s in cand if s in old]
    r = q[q.symbol.isin(rest) & q.date.isin(td[:21])].sort_values("date").groupby("symbol").adj_close.apply(lambda x: x.pct_change().std(ddof=1))
    say(f"   가격 $5·거래대금 $1M 은 넘는데 페이지에 없음 {len(cand)} = 252거래일 전 봉 없음(신규 상장·코드 변경) {len(short)} + 가격이 거의 안 움직임(20일 변동 < 0.3%) {int((r < 0.003).sum())} + 그 밖 {len(rest) - int((r < 0.003).sum())}")
    with open(ROOT / "research" / "ticker_change_pairs_20261226.csv", encoding="utf-8-sig", newline="") as fh:
        new = {y(r_["new"]) for r_ in csv.DictReader(fh)}
    ch = sorted((s for s in short if s in new), key=lambda s: -amt[s])
    say(f"   그중 코드 변경으로 확인된 짝(12-26 목록)의 새 코드 {len(ch)}: {', '.join(ch)}")
    say("   252일 이력 부족 가운데 거래대금 상위: " + ", ".join(f"{s}({last['min'][s]}~, ${amt[s] / 1e6:,.0f}M)" for s in sorted(short, key=lambda s: -amt[s])[:12]))
    none = [(int(r_["rank"]), r_["symbol"]) for r_ in rows if not r_["sector"]]
    say(f"   페이지에서 섹터 빈칸 {len(none)}종목(상위 200 안 {[x for x in none if x[0] <= 200]}) · 시총 빈칸 {sum(not r_['mktcap_busd'] for r_ in rows)}")


def industry(data):
    """② 업종 캐시가 멈춘 날과, 빈 업종을 채웠을 때(추정 분류) us_mus_v1_ind 상위 50 이 달라지는 날."""
    import pandas as pd
    c = ro(data, "us_ohlcv.db")
    say("② 업종 캐시 월별 신규", c.execute("SELECT substr(updated,1,6), COUNT(*) FROM sector_cache GROUP BY 1").fetchall(), "· 마지막", c.execute("SELECT MAX(updated) FROM sector_cache").fetchone()[0])
    D = c.execute("SELECT MAX(date) FROM score_daily WHERE model='us_mus_v0'").fetchone()[0]
    say(f"   {D} 점수 종목 중 업종 없음", c.execute("SELECT SUM(industry IS NULL), COUNT(*) FROM score_daily WHERE model='us_mus_v0' AND date=?", (D,)).fetchone(),
        "· 순위순", c.execute("SELECT symbol, rank FROM score_daily WHERE model='us_mus_v0' AND date=? AND industry IS NULL ORDER BY rank LIMIT 10", (D,)).fetchall())
    mid = dict.fromkeys(["INSW", "PAA", "MPLX", "ET", "WES", "CQP", "DKL", "NGL"], "Oil & Gas Midstream") | {"BTSG": "Medical Care Facilities"}   # 손으로 넣은 추정 분류

    def top50(F):
        f = F.dropna(subset=["industry"])
        g = f.groupby("industry").mom12.agg(["mean", "count"])
        g = g[g["count"] >= 10]
        s = f[f.industry.isin(g[g["mean"] >= g["mean"].quantile(.8)].index)]
        return set((s.mom12.rank(pct=True) + s.upratio63.rank(pct=True).fillna(.5) + s.size_amt.rank(pct=True).fillna(.5)).sort_values(ascending=False).head(50).index)
    out = []
    for (d,) in c.execute("SELECT DISTINCT date FROM score_daily WHERE model='us_mus_v1_ind' ORDER BY date").fetchall():
        F = pd.read_sql("SELECT symbol, mom12, upratio63, size_amt, industry FROM score_daily WHERE model='us_mus_v0' AND date=?", c, params=(d,)).set_index("symbol")
        G = F.copy()
        for s, v in mid.items():
            if s in G.index and pd.isna(G.at[s, "industry"]):
                G.at[s, "industry"] = v
        real = {s for (s,) in c.execute("SELECT symbol FROM score_daily WHERE model='us_mus_v1_ind' AND date=?", (d,))}
        a, b = top50(F), top50(G)
        out.append((d, len(a ^ real) // 2, sorted(b - a)))
    say(f"   [추정] 업종을 채우면 상위 50 구성이 달라지는 날 {sum(bool(x[2]) for x in out)}/{len(out)} · 그중 INSW 만 새로 드는 날 {sum(x[2] == ['INSW'] for x in out)} · 채우기 전 재계산이 저장 기록과 같은 날 {sum(x[1] == 0 for x in out)}, 1종목 다름 {sum(x[1] == 1 for x in out)}")


def dropped(data, week):
    """③ 지수 구성 종목이 점수에서 빠진 날과, 주간 백업으로 본 그때의 빈 봉."""
    c, s = ro(data, "us_ohlcv.db"), ro(data, "us_seed.db")
    mem = {x.replace(".", "-") for (x,) in s.execute("SELECT DISTINCT symbol FROM index_membership WHERE date=(SELECT MAX(date) FROM index_membership)")}
    ds = [d for (d,) in c.execute("SELECT DISTINCT date FROM score_daily WHERE model='us_mus_v0' ORDER BY date")]
    R = {d: dict(c.execute("SELECT symbol, rank FROM score_daily WHERE model='us_mus_v0' AND date=?", (d,))) for d in ds}
    say("③ S&P500·NDX100 종목이 직전 5세션 안엔 점수가 있었는데 그날은 없음(11-01 뒤 · PTC 는 변동 가드라 뺌):")
    for i, d in enumerate(ds):
        if d >= "20261101":
            had = {}
            for e in ds[max(0, i - 5):i]:
                had.update(R[e])
            m = sorted((x for x in (mem & set(had)) - set(R[d]) if x != "PTC"), key=had.get)
            if m:
                say(f"   {d}", ", ".join(f"{x}({had[x]}위)" for x in m))
    al = [d for (d,) in c.execute("SELECT date FROM daily_ohlcv WHERE symbol='AAPL' AND date>='20251101' ORDER BY date")]
    say("   SNDK 점수 없는 날", [d for d in ds if d >= "20261101" and "SNDK" not in R[d]], "· 21거래일 전 =", {d: al[al.index(d) - 21] for d in ("20261222", "20261223")})
    if week:
        w = ro(week, "us_ohlcv.db")
        have = {d for (d,) in w.execute("SELECT date FROM daily_ohlcv WHERE symbol='SNDK' AND date>='20251101'")}
        say("   12-25 실행 직후 DB 에서 SNDK 의 빈 봉", [d for d in al if d <= "20261224" and d not in have], "· 지금은",
            [d for d in al if not c.execute("SELECT 1 FROM daily_ohlcv WHERE symbol='SNDK' AND date=?", (d,)).fetchone()])


def estimates(data):
    """④ 추정치 스냅샷의 세션별 변화."""
    c = ro(data, "us_analyst.db")
    ds = [d for (d,) in c.execute("SELECT DISTINCT date FROM eps_snapshot ORDER BY date")]
    out = []
    for p, d in zip(ds, ds[1:]):
        n, a, b = c.execute("""SELECT COUNT(*), SUM(a.eps_cur IS NOT b.eps_cur), SUM(a.up7 IS NOT b.up7 OR a.up30 IS NOT b.up30 OR a.down7 IS NOT b.down7 OR a.down30 IS NOT b.down30)
                               FROM eps_snapshot a JOIN eps_snapshot b ON b.date=? AND b.symbol=a.symbol AND b.period=a.period WHERE a.date=?""", (p, d)).fetchone()
        out.append((d, n, a / n, b / n))
    say("④ 추정치: 앞 세션 대비 현재 추정이 바뀐 행(낮은 순)", [(d, round(a, 3)) for d, n, a, _ in sorted(out, key=lambda x: x[2]) if n >= 1000][:8], "· 중앙값", round(sorted(x[2] for x in out)[len(out) // 2], 3))
    say("   최근 12세션 [현재 추정 / 상향·하향 건수]", " ".join(f"{d[4:]}:{a:.2f}/{b:.2f}" for d, _, a, b in out[-12:]))
    n, s = c.execute("SELECT COUNT(*), SUM(a.up7 IS b.up7 AND a.down7 IS b.down7) FROM eps_snapshot a JOIN eps_snapshot b ON b.date='20261214' AND b.symbol=a.symbol AND b.period=a.period WHERE a.date='20261229'").fetchone()
    say(f"   '최근 7일' 상향·하향 건수가 12-14 와 12-29 에 같은 행 {s:,}/{n:,}")


def options(data):
    """⑤ 옵션 완주율 0.80~0.95 세션과 그날 모델 상위 50 결손."""
    o, c = ro(data, "us_options.db"), ro(data, "us_ohlcv.db")
    band, empty = [], 0
    for d, p, k in o.execute("SELECT date, planned, done FROM snapshot_log ORDER BY date").fetchall():
        if p and k is not None and .8 <= k / p < .95:
            have = {s for (s,) in o.execute("SELECT DISTINCT symbol FROM option_daily WHERE date=?", (d,))}
            top = [s for (s,) in c.execute("SELECT symbol FROM score_daily WHERE model='us_mus_v0' AND date=? AND rank<=50", (d,))]
            band.append(d)
            empty += not (set(top) & have)
    say(f"⑤ 옵션 완주율 0.80~0.95 인 세션 {len(band)}(마지막 {band[-1]}) · 그중 모델 상위 50 이 전부 없는 세션 {empty}")


def logs(folder):
    """⑥ 실행 로그의 징후 표."""
    say("⑥ 수집 실행 로그: 날짜 · 실행 · HTTP 401 줄 · 429 줄 · 섹터 캐시 · 당일 수집 줄 · 크럼 대기")
    for f in sorted(Path(folder).glob("collect-us-data_*.log")):
        t = f.read_text(encoding="utf-8", errors="replace")
        g = lambda p: (re.findall(p, t) or ["-"])[-1]
        say(f"   {f.stem[16:26]} {f.stem[27:]} · 401 {t.count('HTTP Error 401')} · 429 {len(re.findall(r'^.*429.*$', t, re.M))} · {g(r'섹터 캐시 [0-9,]+[(][+][0-9]+[)]')} · {g(r'최신일 [0-9]+ 수집 [0-9,/]+심볼 — 정상') if '— 정상' in t else '부분 수집'} · {g(r'야후 크럼 확보 — 새 세션 [0-9]+회째 · 대기 [0-9]+초')}")


def main():
    data = sys.argv[1]
    week = next((a for a in sys.argv[2:] if (Path(a) / "us_ohlcv.db").exists()), None)
    log = next((a for a in sys.argv[2:] if any(Path(a).glob("collect-us-data_*.log"))), None)
    latest_gap(data)
    industry(data)
    dropped(data, week)
    estimates(data)
    options(data)
    if log:
        logs(log)
    (HERE / "out_measure.txt").write_text("\n".join(LINES) + "\n", encoding="utf-8", newline="\n")


if __name__ == "__main__":
    main()

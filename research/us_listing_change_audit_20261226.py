# -*- coding: utf-8 -*-
"""이슈 #21 · #20 읽기 전용 실측 — ① 사라진 종목의 마지막 봉 ② 종목코드 변경 짝 (2026-12-26)

정본은 mode=ro 로만 연다. 야후는 조회만 하고 결과를 --cache 폴더에 둔다(저장소에는 표만 남긴다).
    python research/us_listing_change_audit_20261226.py --data <정본 폴더> --cache <임시 폴더> --fetch gone   # 사라진 종목(짧은 창)
    python research/us_listing_change_audit_20261226.py --data <정본 폴더> --cache <임시 폴더> --fetch new    # 새 종목(전체 이력)
    python research/us_listing_change_audit_20261226.py --data <정본 폴더> --cache <임시 폴더>                # 표 만들기(네트워크 0)

용어: D = listing_events 의 날짜(세션 라벨). 목록은 D 세션이 끝난 뒤(다음 날 새벽 ET)에 찍으므로, D 에 사라진 종목도 D 에 거래됐을 수 있다.
      P = D 직전 거래일. 수집기는 D 의 실행부터 그 종목을 요청하지 않는다.
"""
import argparse
import datetime as dt
import pathlib
import re
import sqlite3
import sys
import time

import numpy as np
import pandas as pd

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from us_calendar import index_dates_for, trading_dates  # noqa: E402
from us_ohlcv_collector import name_excluded  # noqa: E402

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
TAG = "20261226"
CHUNK = 50
MATCH_DAYS = 20      # 가격으로 짝을 맞출 때 겹쳐 보는 옛 코드의 마지막 봉 수
# 같은 증권인가: 두 종가가 사실상 똑같거나(MATCH_EXACT), 분할 배수만큼 일정하게 다르다(MATCH_SPLIT — 이때는 옛 코드가 실제로 움직인 종목만).
#   비율이 0.5% 안에서 일정하면 된다고 처음에 두었더니 $10 부근에 붙은 인수목적회사 · 인수 확정 종목끼리 132쌍이 잘못 짝지어졌다.
MATCH_EXACT, MATCH_SPLIT, MIN_VOL = 1e-5, 5e-4, 0.003   # MIN_VOL = 점수 가드의 무변동 컷과 같은 값
#   저가주는 야후의 센트 반올림 때문에 위 기준에서 떨어진다 → 비율이 MATCH_ROUND 안이면서 일간 수익률이 사실상 같으면(상관 MATCH_CORR 이상) 같은 증권.
#   CIK 가 같고 하루 안에 바뀐 쌍은 분할일이 창 안에 껴 비율이 두 단계일 수 있어, 마지막 7봉이 거의 똑같거나(MATCH_SPLIT) 15% 이내로 벗어난 봉뿐이면 인정한다.
MATCH_ROUND, MATCH_CORR = 5e-3, 0.99


def yf_sym(s):
    return s.replace(".", "-").replace("$", "-P")


def norm_name(n):
    """회사명만 남긴다 — 증권 종류 설명과 법인 꼬리말 제거."""
    n = (n or "").upper()
    n = re.split(r"\s+-\s+|\bCOMMON\b|\bORDINARY\b|\bCLASS [A-Z]\b|\bAMERICAN DEPOSITARY\b|\bDEPOSITARY\b|\bADS\b|\bCAPITAL STOCK\b", n)[0]
    n = re.sub(r"[^A-Z0-9 ]", " ", n)
    n = re.sub(r"\b(INC|CORP|CORPORATION|LTD|LIMITED|PLC|CO|COMPANY|HOLDINGS?|GROUP|LLC|LP|SA|NV|AG|THE|NEW|TRUST)\b", " ", n)
    return " ".join(n.split())


class Store:
    def __init__(self, data):
        self.data = pathlib.Path(data)

    def con(self, name):
        return sqlite3.connect(f"file:{(self.data / name).as_posix()}?mode=ro", uri=True)


def load_events(st):
    """수집 대상이 되는 종목(ETF·워런트·유닛·라이츠 제외)의 상장 목록 이벤트 + 목록상 이름."""
    s = st.con("us_seed.db")
    ev = pd.read_sql("SELECT date, symbol, event, exchange FROM listing_events ORDER BY date", s)
    ls = pd.read_sql("SELECT symbol, MAX(date) last_listed, MIN(date) first_listed FROM listing_daily GROUP BY symbol", s)
    nm = pd.read_sql("SELECT l.symbol, l.name, l.etf FROM listing_daily l JOIN (SELECT symbol, MAX(date) d FROM listing_daily GROUP BY symbol) m "
                     "ON l.symbol=m.symbol AND l.date=m.d", s)
    last_label = s.execute("SELECT MAX(date) FROM listing_daily").fetchone()[0]
    s.close()
    ev = ev.merge(nm, on="symbol", how="left").merge(ls, on="symbol", how="left")
    ev["target"] = (ev["etf"] != "Y") & ~ev["name"].map(name_excluded) & ev["symbol"].map(str.isascii)
    ev["ysym"] = ev["symbol"].map(yf_sym)
    return ev, last_label


def fetch(st, cache, which):
    import yfinance as yf
    ev, _ = load_events(st)
    ev = ev[ev.target]
    kind = "DISAPPEARED" if which == "gone" else "NEW"
    e = ev[ev.event == kind].sort_values("date").drop_duplicates("ysym", keep="last")
    out, t0 = [], time.time()
    groups = [e.iloc[i:i + CHUNK] for i in range(0, len(e), CHUNK)]
    for k, g in enumerate(groups):
        if which == "gone":   # 사라진 날 앞 20일 ~ 뒤 20일
            a = dt.datetime.strptime(g.date.min(), "%Y%m%d") - dt.timedelta(days=20)
            b = dt.datetime.strptime(g.date.max(), "%Y%m%d") + dt.timedelta(days=20)
            kw = dict(start=a.strftime("%Y-%m-%d"), end=b.strftime("%Y-%m-%d"))
        else:
            kw = dict(start="2023-07-01")
        df = yf.download(list(g.ysym), interval="1d", auto_adjust=False, group_by="ticker", threads=True, progress=False, **kw)
        for y in g.ysym:
            try:
                sub = df[y].dropna(subset=["Close"])
            except KeyError:
                continue
            if len(sub):
                out.append(pd.DataFrame({"ysym": y, "date": sub.index.strftime("%Y%m%d"), "close": sub["Close"].values, "adj_close": sub["Adj Close"].values, "volume": sub["Volume"].values}))
        print(f"  {k + 1}/{len(groups)} 배치 · 시세 있는 종목 {len(out)} · {time.time() - t0:.0f}s", flush=True)
        time.sleep(1.0)
    pd.concat(out).to_pickle(cache / f"yf_{which}.pkl")
    print(f"{which}: 요청 {len(e)}종목 · 시세 받은 종목 {len(out)} · 배치 {len(groups)}개 · {time.time() - t0:.0f}초")


def load_prices(st, symbols, cache):
    f = cache / "db_px.pkl"          # 정본 조회는 한 번만(판이 바뀌면 --cache 폴더를 새로)
    if f.exists():
        return pd.read_pickle(f)
    c = st.con("us_ohlcv.db")
    td, _ = trading_dates(c, index_dates=index_dates_for(st.data / "us_ohlcv.db"))
    parts = []
    symbols = sorted(set(symbols))
    for i in range(0, len(symbols), 800):
        b = symbols[i:i + 800]
        parts.append(pd.read_sql(f"SELECT symbol ysym, date, close, volume FROM daily_ohlcv WHERE symbol IN ({','.join('?' * len(b))})", c, params=b))
    px = pd.concat(parts)
    sc = pd.read_sql("SELECT symbol ysym, date, rank FROM score_daily WHERE model='us_mus_v0'", c)
    c.close()
    pd.to_pickle((td, px, sc), f)
    return td, px, sc


def table_gone(st, cache, ev, td, px, sc):
    e = ev[ev.target & (ev.event == "DISAPPEARED")].sort_values("date").drop_duplicates("ysym", keep="last")
    y = pd.read_pickle(cache / "yf_gone.pkl")
    ydays = {k: dict(zip(g.date, zip(g.close, g.volume))) for k, g in y.groupby("ysym")}
    pdays = {k: set(g.date) for k, g in px.groupby("ysym")}
    pclose = {k: dict(zip(g.date, g.close)) for k, g in px.groupby("ysym")}
    scg = {k: g for k, g in sc.groupby("ysym")}
    tda = np.array(td)
    rows = []
    for r in e.itertuples():
        before = tda[tda < r.date]
        if not len(before):
            continue
        P = before[-1]
        on_D = r.date in set(td)
        have, yy = pdays.get(r.ysym, set()), ydays.get(r.ysym, {})
        g = scg.get(r.ysym)
        lo = before[-60] if len(before) >= 60 else before[0]
        inuniv = g is not None and bool(((g.date >= lo) & (g.date <= P)).any())
        best = int(g[(g.date >= lo) & (g.date <= P)]["rank"].min()) if inuniv else None

        def state(d):
            """그 날 봉: DB 에 있음 / 야후에만 있음(거래량 유무) / 둘 다 없음 / 야후에 종목 자체가 없음."""
            if d in have:
                return "db"
            if d in yy:
                return "yahoo_traded" if yy[d][1] and yy[d][1] > 0 else "yahoo_zero_vol"
            return "none" if yy else "no_symbol"
        after = [d for d in yy if d > r.date and yy[d][1] and yy[d][1] > 0]
        common = sorted(set(pclose.get(r.ysym, {})) & set(yy))[-5:]
        ratio = [yy[d][0] / pclose[r.ysym][d] for d in common if pclose[r.ysym][d]]
        rows.append(dict(symbol=r.symbol, event_date=r.date, prev_session=P, name=r.name, relisted=r.last_listed >= r.date,
                         in_universe_60d=inuniv, best_rank_60d=best, last_db_bar=max(have) if have else None,
                         bar_P=state(P), bar_D=state(r.date) if on_D else "not_session",
                         yahoo_last_bar=max(yy) if yy else None, traded_bars_after_D=len(after),
                         yahoo_vs_db=round(float(np.median(ratio)), 4) if ratio else None))
    t = pd.DataFrame(rows)
    t.to_csv(ROOT / "research" / f"listing_gone_lastbar_{TAG}.csv", index=False, encoding="utf-8-sig")
    print(f"\n=== ① 사라진 종목의 마지막 봉 (수집 대상 {len(t)}종목 · 이벤트 {t.event_date.min()}~{t.event_date.max()}) ===")
    for label, u in (("전체", t), ("직전 60거래일 안에 점수 유니버스", t[t.in_universe_60d])):
        print(f"\n[{label}] {len(u)}종목 · 그중 지금 목록에 다시 있음 {int(u.relisted.sum())}")
        print("  P(사라지기 직전 거래일) 봉:", u.bar_P.value_counts().to_dict())
        print("  D(사라진 날) 봉           :", u.bar_D.value_counts().to_dict())
        print("  D 뒤에도 거래량 있는 봉을 야후가 주는 종목:", int((u.traded_bars_after_D > 0).sum()))
        miss = u[~u.bar_P.eq("db")]
        print(f"  P 봉이 DB 에 없는 {len(miss)}종목의 야후 상태:", miss.bar_P.value_counts().to_dict())
    print("\n[사라진 지 며칠 된 종목을 야후가 아직 주나 — 기준일 = 조회일 20261226]")
    t["age_days"] = [(dt.datetime(2026, 12, 26) - dt.datetime.strptime(d, "%Y%m%d")).days for d in t.event_date]
    t["bucket"] = pd.cut(t.age_days, [-1, 7, 14, 30, 60, 200], labels=["0~7일", "8~14일", "15~30일", "31~60일", "61일~"])
    print(t.groupby("bucket", observed=True).agg(n=("symbol", "size"), yahoo_has=("yahoo_last_bar", lambda s: int(s.notna().sum())), P_in_db=("bar_P", lambda s: int((s == "db").sum())),
                                                 P_yahoo_only=("bar_P", lambda s: int(s.str.startswith("yahoo").sum())), D_traded_missing=("bar_D", lambda s: int((s == "yahoo_traded").sum())),
                                                 D_in_db=("bar_D", lambda s: int((s == "db").sum())), still_trading=("traded_bars_after_D", lambda s: int((s > 0).sum()))).to_string())
    return t


def table_new(st, cache, ev, td, px, sc):
    f = st.con("us_fundamentals.db")
    ct = pd.read_sql("SELECT cik, ticker, updated FROM cik_ticker", f)
    f.close()
    cik_of = ct.groupby("ticker").cik.agg(lambda s: set(s)).to_dict()
    y = pd.read_pickle(cache / "yf_new.pkl")
    yser = {k: g.set_index("date").close for k, g in y.groupby("ysym")}
    pser = {k: g.set_index("date").close.sort_index() for k, g in px.groupby("ysym")}
    scg = {k: g for k, g in sc.groupby("ysym")}
    tg = ev[ev.target]
    new = tg[tg.event == "NEW"].sort_values("date").drop_duplicates("ysym", keep="last")
    gone = tg[tg.event == "DISAPPEARED"].sort_values("date").drop_duplicates("ysym", keep="last")
    tda = np.array(td)

    def price_match(old, newc, same_day_cik=False):
        """옛 코드의 마지막 MATCH_DAYS 봉이 새 코드의 야후 이력과 같은 비율로 겹치나."""
        a, b = pser.get(old), yser.get(newc)
        if a is None or b is None:
            return None
        k = a.index[-MATCH_DAYS:].intersection(b.index)
        if len(k) < 10:
            return None
        r = b[k] / a[k]
        if a[k].round(4).nunique() < 5:
            return None                      # 거의 안 움직인 종목 — 가격으로는 가를 수 없다
        if ((r - 1).abs() <= MATCH_EXACT).mean() >= 0.9:
            return True
        moving = a[k].pct_change().std() >= MIN_VOL
        if ((r / r.median() - 1).abs() <= MATCH_SPLIT).mean() >= 0.9 and moving:
            return True
        near = k[((r / r.median() - 1).abs() <= MATCH_ROUND).values]
        if len(near) >= 0.9 * len(k) and moving and a[near].pct_change().corr(b[near].pct_change()) >= MATCH_CORR:
            return True
        if same_day_cik:
            tail = r.iloc[-7:]
            return bool(((tail / tail.median() - 1).abs() <= MATCH_SPLIT).all() and a[k].iloc[-7:].nunique() >= 4
                        or ((r / r.median() - 1).abs() <= MATCH_SPLIT).mean() >= 0.85)
        return False

    # 새 코드의 이력 모양
    prof = []
    for r in new.itertuples():
        s, d = yser.get(r.ysym), pser.get(r.ysym)
        before = tda[tda < r.date]
        P = before[-1] if len(before) else r.date
        pre = s.index[s.index < P] if s is not None else []
        gap = None
        if s is not None and len(s) > 1:
            ix = np.searchsorted(tda, s.index.values)
            gap = int(np.max(np.diff(ix)))
        prof.append(dict(symbol=r.symbol, ysym=r.ysym, name=r.name, new_date=r.date, listed_now=r.last_listed == ev.last_listed.max(),
                         db_first=d.index[0] if d is not None and len(d) else None, db_rows=0 if d is None else len(d),
                         yahoo_first=s.index[0] if s is not None else None, yahoo_rows=0 if s is None else len(s),
                         yahoo_bars_before_listing=len(pre), max_gap_sessions=gap,
                         db_has_bar_before_listing=bool(d is not None and len(d) and d.index[0] < P)))
    prof = pd.DataFrame(prof)
    prof.to_csv(ROOT / "research" / f"listing_new_history_{TAG}.csv", index=False, encoding="utf-8-sig")
    print(f"\n=== ② 새로 나타난 종목 (수집 대상 {len(prof)}종목) ===")
    print("  하루 수집 대상 새 종목 수: 중앙", new.groupby("date").size().median(), "· 최대", int(new.groupby("date").size().max()))
    has = prof[prof.yahoo_rows > 0]
    pre = has[has.yahoo_bars_before_listing > 0]
    print(f"  야후 이력 있음 {len(has)} · 그중 상장 목록 등장 전 봉이 있음 {len(pre)} (252봉 이상 {int((pre.yahoo_bars_before_listing >= 252).sum())})")
    print(f"  위 {len(pre)}종목 중 DB 에는 등장 7일 전부터만 있는 것(이력 60봉 넘게 모자람): {int((pre.yahoo_rows - pre.db_rows > 60).sum())}")
    print(f"  야후 이력 안쪽에 6거래일 이상 빈 곳: {int((has.max_gap_sessions > 5).sum())} · 60거래일 이상: {int((has.max_gap_sessions >= 60).sum())}")

    # 전체 이력을 붙여도 되는가: ① 첫 수집 때 야후가 이미 새 코드로 과거를 줬나 ② 등장일 경계에서 값이 튀나(다른 회사 이력 의심)
    ti = {d: i for i, d in enumerate(td)}
    q = pre[pre.yahoo_bars_before_listing >= 20].copy()
    q["db_lead"] = [None if not a or b not in ti and not (tda < b).any() else int(np.searchsorted(tda, b)) - int(np.searchsorted(tda, a)) for a, b in zip(q.db_first, q.new_date)]
    lack0 = q[(q.yahoo_rows - q.db_rows) > 60]
    print(f"  과거 20봉 이상인 새 코드 {len(q)} 중 DB 이력이 짧은 {len(lack0)}: DB 첫 봉이 등장일보다 몇 거래일 앞인가 —", lack0.db_lead.value_counts().sort_index().to_dict())
    jump = []
    for r in q.itertuples():
        s = yser[r.ysym].sort_index()
        k = int(np.searchsorted(s.index.values, r.new_date))
        w = s.iloc[max(0, k - 2):k + 2]
        m = float(np.exp(np.abs(np.log(w / w.shift(1))).max())) if len(w) > 1 else np.nan
        jump.append(m)
    q["jump_at_listing"] = np.round(jump, 2)
    print(f"  등장일 앞뒤 1.5배 넘게 뛴 새 코드 {int((q.jump_at_listing > 1.5).sum())}:", ", ".join(f"{a}({b})" for a, b in zip(q[q.jump_at_listing > 1.5].symbol, q[q.jump_at_listing > 1.5].jump_at_listing)))

    # 짝 찾기: CIK · 이름 · 가격
    gone = gone.assign(nn=gone.name.map(norm_name))
    new = new.assign(nn=new.name.map(norm_name))
    pairs = []
    for n in new.itertuples():
        nc = cik_of.get(n.ysym, set())
        for o in gone.itertuples():
            if o.ysym == n.ysym:
                continue
            days = (dt.datetime.strptime(n.date, "%Y%m%d") - dt.datetime.strptime(o.date, "%Y%m%d")).days
            by_cik = bool(nc & cik_of.get(o.ysym, set()))
            by_name = bool(n.nn) and n.nn == o.nn
            if abs(days) > 14:
                continue
            pm = price_match(o.ysym, n.ysym, by_cik and abs(days) <= 1)
            if not (by_cik or by_name or pm):
                continue
            g = scg.get(o.ysym)
            g2 = scg.get(n.ysym)
            p = prof[prof.ysym == n.ysym].iloc[0]
            pairs.append(dict(old=o.symbol, new=n.symbol, gone_date=o.date, new_date=n.date, old_name=o.name, new_name=n.name,
                              by_cik=by_cik, by_name=by_name, by_price=pm, old_score_days=0 if g is None else len(g),
                              old_best_rank=None if g is None else int(g["rank"].min()), old_last_rank=None if g is None else int(g.sort_values("date")["rank"].iloc[-1]),
                              new_db_first=p.db_first, new_db_rows=p.db_rows, new_yahoo_first=p.yahoo_first, new_yahoo_rows=p.yahoo_rows,
                              yahoo_bars_before_listing=p.yahoo_bars_before_listing, new_score_days=0 if g2 is None else len(g2)))
    pr = pd.DataFrame(pairs)
    pr["confirmed"] = [bool(p) or (p is None and (c or n)) for p, c, n in zip(pr.by_price, pr.by_cik, pr.by_name)]
    pr = pr.sort_values(["old_best_rank", "gone_date"], na_position="last")
    pr.to_csv(ROOT / "research" / f"ticker_change_pairs_{TAG}.csv", index=False, encoding="utf-8-sig")
    print(f"\n=== ② 종목코드 변경 짝 후보 {len(pr)} (사라짐·등장 간격 14일 이내 · CIK 또는 이름 또는 가격 일치) ===")
    print(pr.groupby(["by_cik", "by_name", pr.by_price.map(lambda v: "가를 수 없음" if v is None else str(v))]).size().to_string())
    ok = pr[pr.confirmed].copy()
    one = ok.drop_duplicates("new")
    short = one[(one.new_yahoo_rows - one.new_db_rows) > 60]
    print(f"  같은 증권으로 확인 {len(ok)}짝(새 코드 {len(one)}개) · 옛 코드 점수 기록 있음 {int((ok.old_score_days > 0).sum())} · 옛 코드 최고 순위 200 안 {int((ok.old_best_rank <= 200).sum())}")
    print(f"  새 코드 {len(one)}개 중 DB 이력이 야후보다 60봉 넘게 짧은 것 {len(short)} · 점수 기록이 하나라도 있는 새 코드 {int((one.new_score_days > 0).sum())}")
    px_last = px.sort_values("date").groupby("ysym").tail(20)
    g = px_last.assign(amt=px_last.close * px_last.volume).groupby("ysym").agg(close=("close", "last"), amt=("amt", "mean"), last=("date", "last"))
    guard = {k for k, v in g.iterrows() if v.close >= 5 and v.amt >= 1e6 and v["last"] == td[-1]}
    q["paired"] = q.ysym.isin({yf_sym(s) for s in ok.new})
    print(f"  과거 20봉 이상인 새 코드 {len(q)} 중 옛 코드와 짝이 확인된 것 {int(q.paired.sum())} · 짝 없음 {int((~q.paired).sum())}:")
    print("    " + " / ".join(f"{a}:{b[:32]}({c}봉)" for a, b, c in zip(q[~q.paired].symbol, q[~q.paired].name, q[~q.paired].yahoo_bars_before_listing)))
    lack = prof[(prof.yahoo_rows - prof.db_rows > 60) & (prof.yahoo_rows >= 253)]
    print(f"  [짝과 무관] 야후에는 253봉 이상인데 DB 이력이 60봉 넘게 짧은 새 코드 {len(lack)} · 그중 지금 $5 · $1M 통과 {int(lack.ysym.isin(guard).sum())}: "
          + ", ".join(lack[lack.ysym.isin(guard)].symbol))
    cols = ["old", "new", "gone_date", "new_date", "new_name", "by_cik", "by_name", "by_price", "old_score_days", "old_best_rank", "old_last_rank", "new_db_first", "new_db_rows", "new_yahoo_rows", "new_score_days"]
    with pd.option_context("display.width", 250, "display.max_rows", 80, "display.max_columns", 30):
        print(ok[ok.old_score_days > 0][cols].assign(new_name=lambda d: d.new_name.str[:28]).to_string(index=False))

    # 같은 종목코드 · 다른 CIK
    multi = {t: c for t, c in cik_of.items() if len(c) > 1}
    allsc = sc.groupby("ysym").agg(days=("date", "size"), best=("rank", "min"))
    mm = []
    for t, c in sorted(multi.items()):
        up = ct[ct.ticker == t].sort_values("updated")
        mm.append(dict(ticker=t, ciks=" · ".join(f"{a}({b})" for a, b in zip(up.cik, up.updated)),
                       score_days=int(allsc.days.get(t, 0)), best_rank=int(allsc.best[t]) if t in allsc.index else None))
    mm = pd.DataFrame(mm).sort_values("best_rank", na_position="last")
    mm.to_csv(ROOT / "research" / f"ticker_multi_cik_{TAG}.csv", index=False, encoding="utf-8-sig")
    print(f"\n=== ② 같은 종목코드에 CIK 둘 이상 {len(mm)}종목 (점수 기록 있음 {int((mm.score_days > 0).sum())}) ===")
    print(mm[mm.score_days > 0].to_string(index=False))
    return prof, pr


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", required=True)
    ap.add_argument("--cache", required=True)
    ap.add_argument("--fetch", choices=["gone", "new"])
    a = ap.parse_args()
    st, cache = Store(a.data), pathlib.Path(a.cache)
    if a.fetch:
        fetch(st, cache, a.fetch)
        return
    ev, last_label = load_events(st)
    tg = ev[ev.target]
    print(f"정본 상장 목록 최신 라벨 {last_label} · 이벤트 전체 {len(ev)} · 수집 대상 {tg.event.value_counts().to_dict()}")
    td, px, sc = load_prices(st, tg.ysym, cache)
    print(f"시세 최신 거래일 {td[-1]}")
    table_gone(st, cache, ev, td, px, sc)
    table_new(st, cache, ev, td, px, sc)


if __name__ == "__main__":
    main()

# -*- coding: utf-8 -*-
"""v49 검증 — 정본 사본에서 변경 전후 대조(네트워크 0 · 정본은 읽기만). 이슈 #20 · #21 · #22
    --part A  us_ohlcv_collector.main() 을 v48 코드와 v49 코드로 한 번씩, 같은 가짜 응답으로 돌려 표를 비교(사본에 쓴다)
    --part B  유예 수집을 최근 세션에 차례로 되감아 돌리고 ① 그날 순위를 유예 봉이 있을 때와 없을 때로 각각 계산해 견주고 ② 넣은 봉이 바로 앞 봉과 가격 기준이 맞는지 본다
    --part C  '새 종목 전체 이력'을 2026-07-13 부터 적용했다면 순위가 얼마나 달라졌나(앞으로의 영향 크기)
    --part D  상장 목록 급감 검증을 지난 스냅샷 전부에 대입
    --part E  최근 7일에 나타난 새 종목의 행을 사본에서 지우고 main() 을 돌려, 새 종목은 전체 이력을 받고 다른 종목은 유예 봉 말고 바뀌지 않는지
야후 응답은 us_listing_change_audit_20261226.py --fetch gone|new 가 --cache 에 남긴 것을 쓴다."""
import argparse
import contextlib
import importlib.util
import io
import pathlib
import shutil
import sqlite3
import subprocess
import sys
import time
from unittest import mock

import numpy as np
import pandas as pd

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
BASE = "5b4acb2"   # v48 까지의 커밋


def load(path, name):
    spec = importlib.util.spec_from_file_location(name, path)
    m = importlib.util.module_from_spec(spec)
    sys.modules[name] = m
    spec.loader.exec_module(m)
    return m


def yahoo(cache):
    y = pd.concat([pd.read_pickle(cache / "yf_gone.pkl"), pd.read_pickle(cache / "yf_new.pkl")]).drop_duplicates(["ysym", "date"])
    return {k: g.sort_values("date") for k, g in y.groupby("ysym")}


def frame(g):
    ix = pd.to_datetime(g.date)
    return pd.DataFrame({"Open": g.close.values, "High": g.close.values, "Low": g.close.values, "Close": g.close.values, "Adj Close": g.adj_close.values,
                         "Volume": g.volume.values, "Dividends": 0.0, "Stock Splits": 0.0}, index=ix)


def part_e(data, cache, work):
    m0 = load(ROOT / "us_ohlcv_collector.py", "ohlcv_e0")
    with mock.patch.object(m0, "SEED_DB", data / "us_seed.db"):
        new = m0.listing_changes(m0.load_symbols())[2]
    part_a(data, cache, work, wipe=sorted(new))


def part_a(data, cache, work, wipe=()):
    """세션 라벨 20261225 상태 그대로 한 번 더 돈다: 유예 대상은 최근 7일에 사라진 종목, 새 종목은 이미 행이 있어 0개여야 한다. wipe = 사본에서 행을 지울 종목(--part E)."""
    y = yahoo(cache)
    old_src = subprocess.run(["git", "show", f"{BASE}:us_ohlcv_collector.py"], cwd=ROOT, capture_output=True, check=True).stdout
    shutil.copy(data / "us_seed.db", work / "us_seed.db")
    res = {}
    for tag in ("v48", "v49"):
        d = work / tag
        d.mkdir(exist_ok=True)
        shutil.copy(data / "us_ohlcv.db", d / "us_ohlcv.db")
        if wipe:
            c = sqlite3.connect(d / "us_ohlcv.db")
            c.executemany("DELETE FROM daily_ohlcv WHERE symbol=?", [(s,) for s in wipe])
            c.commit()
            c.close()
        src = d / "us_ohlcv_collector_x.py"
        src.write_bytes(old_src if tag == "v48" else (ROOT / "us_ohlcv_collector.py").read_bytes())
        m = load(src, f"ohlcv_{tag}")
        asked = []

        def fake(symbols, start=None, period=None, actions=False):
            asked.append((len(symbols), start or period))
            lo = start.replace("-", "") if start else "20261216"      # period=7d
            parts = {s: frame(y[s][y[s].date >= lo]) for s in symbols if s in y}
            parts = {k: v for k, v in parts.items() if len(v)}
            return pd.concat(parts, axis=1) if parts else pd.DataFrame(columns=pd.MultiIndex.from_tuples([("_", "Close")]))
        buf, t0 = io.StringIO(), time.time()
        with mock.patch.multiple(m, OHLCV_DB=d / "us_ohlcv.db", SEED_DB=work / "us_seed.db", DATA_DIR=d, SLEEP_BETWEEN=0, fetch_chunk=fake), \
                mock.patch.object(sys, "argv", ["x"]), contextlib.redirect_stdout(buf):
            m.main()
        con = sqlite3.connect(d / "us_ohlcv.db")
        px = {r[0]: r[1:] for r in con.execute("SELECT symbol, COUNT(*), TOTAL(close), TOTAL(adj_close), TOTAL(volume), TOTAL(open), MIN(date), MAX(date) FROM daily_ohlcv GROUP BY symbol")}
        other = {t: con.execute(f"SELECT * FROM {t} ORDER BY 1,2,3").fetchall() for t in ("event_checked", "split_events")}
        other["cliff_checked"] = con.execute("SELECT * FROM cliff_checked ORDER BY 1,2").fetchall()
        other["adjust_queue"] = con.execute("SELECT symbol, reason, detail, attempts FROM adjust_queue ORDER BY 1").fetchall()
        other["score_daily"] = con.execute("SELECT model, date, COUNT(*), TOTAL(score), TOTAL(rank) FROM score_daily GROUP BY 1,2").fetchall()
        con.close()
        res[tag] = (px, other, asked)
        print(f"[{tag}] {time.time() - t0:.0f}초 · 요청 묶음 {len(asked)}")
        print("   " + "\n   ".join(l for l in buf.getvalue().splitlines() if any(k in l for k in ("유예", "새 종목", "증분 완료", "[재조정]", "누적:", "⚠️"))))
    (p0, o0, a0), (p1, o1, a1) = res["v48"], res["v49"]
    diff = sorted(s for s in set(p0) | set(p1) if p0.get(s) != p1.get(s))
    print(f"daily_ohlcv: 종목별 합계가 다른 종목 {len(diff)} · 행 증가 {sum(v[0] for v in p1.values()) - sum(v[0] for v in p0.values())}")
    if wipe:
        full = [s for s in wipe if s in y and p1.get(s, (0,))[0] == len(y[s])]
        print(f"행을 지운 새 종목 {len(wipe)}: v48 뒤 " + ", ".join(f"{s} {p0.get(s, (0,))[0]}행" for s in wipe))
        print("                       v49 뒤 " + ", ".join(f"{s} {p1.get(s, (0,))[0]}행" for s in wipe) + f" · 야후 이력 전부를 받은 종목 {len(full)}")
        diff = [s for s in diff if s not in wipe]
        print(f"새 종목 말고 달라진 종목 {len(diff)}:")
    for s in diff:
        print(f"   {s}: {p0[s][0]}행 ~{p0[s][-1]} → {p1[s][0]}행 ~{p1[s][-1]}")
    for t in o0:
        strip = (lambda rows: [r[:-1] for r in rows]) if t == "split_events" else (lambda rows: rows)      # checked_utc 는 실행 시각
        print(f"{t}: {'0-diff' if strip(o0[t]) == strip(o1[t]) else '다름'} ({len(o1[t]):,})")
    print("증분 요청(앞 묶음들)은 같은가:", a1[:len(a0) - 1] == a0[:len(a0) - 1], "· 늘어난 요청 묶음", len(a1) - len(a0))


class Panel:
    """점수식(us_page_data 와 같음)을 행렬로. 저장된 score_daily 와 맞는지 part_c 에서 먼저 확인한다."""

    def __init__(self, data, cache):
        f = cache / "panel.pkl"
        if f.exists():
            self.C, self.R0, self.V, self.score = pd.read_pickle(f)
        else:
            c = sqlite3.connect(f"file:{(data / 'us_ohlcv.db').as_posix()}?mode=ro", uri=True)
            px = pd.read_sql("SELECT symbol, date, close, adj_close, volume FROM daily_ohlcv WHERE date>='20250601'", c)
            self.score = pd.read_sql("SELECT date, symbol, rank, score FROM score_daily WHERE model='us_mus_v0'", c)
            c.close()
            n = px.groupby("date").size()
            px = px[px.date.isin(n[n >= .1 * n.max()].index)]
            self.C, self.R0, self.V = (px.pivot(index="symbol", columns="date", values=k).sort_index(axis=1) for k in ("adj_close", "close", "volume"))
            pd.to_pickle((self.C, self.R0, self.V, self.score), f)
        self.days = list(self.C.columns)

    def rank(self, day, drop=()):
        i = self.days.index(day)
        ds = self.days
        C = self.C.drop(index=list(drop), errors="ignore")
        R0, V = self.R0.loc[C.index], self.V.loc[C.index]
        R = C[ds[i - 63:i + 1]].pct_change(axis=1, fill_method=None).iloc[:, 1:]
        w = R[ds[i - 20:i + 1]]
        n = w.notna().sum(axis=1)
        amt = (R0[ds[i - 19:i + 1]] * V[ds[i - 19:i + 1]]).mean(axis=1)
        ok = (w.std(axis=1, ddof=1) >= .003) & ((w == 0).sum(axis=1) / n.where(n > 0) <= .5) & (R0[day] >= 5) & (amt >= 1e6)
        F = pd.DataFrame({"m": C[ds[i - 21]] / C[ds[i - 252]] - 1, "u": (R > 0).sum(axis=1) / R.notna().sum(axis=1), "s": np.log10(amt.where(amt > 0))})[ok]
        rk = F.rank(pct=True)
        return (rk.m + rk.u.fillna(.5) + rk.s.fillna(.5)).where(rk.m.notna()).dropna().sort_values(ascending=False, kind="stable")


def part_b(data, cache, work):
    m = load(ROOT / "us_ohlcv_collector.py", "ohlcv_b")
    P, y = Panel(data, cache), yahoo(cache)
    seed = sqlite3.connect(f"file:{(data / 'us_seed.db').as_posix()}?mode=ro", uri=True)
    labels = [d for d in P.days if d >= "20261201"]
    f = work / "b.db"
    f.unlink(missing_ok=True)
    con = sqlite3.connect(f)
    for d in m.DDL:
        con.execute(d)
    con.execute("CREATE TABLE score_daily(model TEXT, date TEXT, symbol TEXT)")
    con.executemany("INSERT INTO score_daily VALUES (?,?,'x')", [(m.SCORE_MODEL, d) for d in P.days if d < labels[0]])
    tot = moved = 0
    touched, jumps = set(), []
    CG, RG, VG = P.C.copy(), P.R0.copy(), P.V.copy()      # 유예로 들어온 봉까지 넣은 행렬
    for t in labels:
        # 그 세션의 실행 시점: 목록 라벨 t, 최근 7일 안에 사라진 종목
        last = seed.execute("SELECT MAX(date) FROM listing_daily WHERE date<=?", (t,)).fetchone()[0]
        cut = (pd.Timestamp(last) - pd.Timedelta(days=m.GRACE_DAYS)).strftime("%Y%m%d")
        listed = {s for (s,) in seed.execute("SELECT symbol FROM listing_daily WHERE date=?", (last,))}
        gone = {}
        for s, d8 in seed.execute("SELECT symbol, MAX(date) FROM listing_events WHERE event='DISAPPEARED' AND date BETWEEN ? AND ? GROUP BY symbol", (cut, last)):
            name, etf = seed.execute("SELECT name, etf FROM listing_daily WHERE symbol=? AND date<? ORDER BY date DESC LIMIT 1", (s, d8)).fetchone()
            if s not in listed and etf != "Y" and not m.name_excluded(name):
                gone[s.replace(".", "-").replace("$", "-P")] = d8
        for s in gone:      # 그 시점까지 DB 에 있던 봉(유예로 넣은 것은 그대로 둔다)
            if s in P.C.index:
                q = P.C.loc[s, :t].dropna()
                con.executemany("INSERT OR IGNORE INTO daily_ohlcv VALUES (?,?,1,1,1,?,?,?)",
                                [(s, d, float(P.R0.at[s, d]), float(v), 1) for d, v in q.items() if d <= t])
        win = [d for d in P.days if d <= t][-7:]

        def fake(symbols, **k):
            parts = {s: frame(y[s][y[s].date.isin(win)]) for s in symbols if s in y}
            parts = {k_: v for k_, v in parts.items() if len(v)}
            return pd.concat(parts, axis=1) if parts else pd.DataFrame(columns=pd.MultiIndex.from_tuples([("_", "Close")]))
        n0 = {(s, d) for s, d in con.execute("SELECT symbol, date FROM daily_ohlcv")}
        with mock.patch.multiple(m, fetch_chunk=fake, SLEEP_BETWEEN=0):
            ask, n_new, n_last = m.collect_grace(con, gone, {"period": "7d"}, f"{t[:4]}-{t[4:6]}-{t[6:]}T08:00:00")
        queued = [s for (s,) in con.execute("SELECT symbol FROM adjust_queue")]
        con.execute("DELETE FROM adjust_queue")            # 전체 재수집은 여기서 흉내 내지 않는다(야후 캐시가 앞 이력을 안 갖고 있다)
        new = sorted({(s, d) for s, d in con.execute("SELECT symbol, date FROM daily_ohlcv")} - n0)
        for s, d in new:
            c_, a_, v_ = con.execute("SELECT close, adj_close, volume FROM daily_ohlcv WHERE symbol=? AND date=?", (s, d)).fetchone()
            prev = con.execute("SELECT close FROM daily_ohlcv WHERE symbol=? AND date<? ORDER BY date DESC LIMIT 1", (s, d)).fetchone()
            yy = y[s][y[s].date < d]
            if prev and len(yy):       # 저장된 앞 봉 대비 등락과 야후 자체 등락이 같은가
                jumps.append((s, d, c_ / prev[0] - 1, c_ / yy.close.iloc[-1] - 1))
            if s in CG.index and d in CG.columns:
                CG.at[s, d], RG.at[s, d], VG.at[s, d] = a_, c_, v_
        Q = object.__new__(Panel)
        Q.C, Q.R0, Q.V, Q.days = CG, RG, VG, P.days
        a_rank, b_rank = P.rank(t), Q.rank(t)              # 그날 점수: 유예 봉 없이 / 지금까지 들어온 유예 봉과 함께
        moved += not a_rank.equals(b_rank)
        touched |= {s for s, _ in new}
        tot += n_new
        con.execute("INSERT INTO score_daily VALUES (?,?,'x')", (m.SCORE_MODEL, t))
        print(f"  {t}: 유예 대상 {len(gone):2d} · 요청 {ask:2d} · 신규 {n_new:2d}행 · 사라진 날 봉까지 {n_last:2d} — " + ", ".join(f"{s}@{d[4:]}" for s, d in new[:9])
              + (f" · 전체 재수집으로 돌린 종목 {', '.join(queued)}" if queued else ""))
    off = [(s, d, round(a, 3), round(b, 3)) for s, d, a, b in jumps if abs(a - b) > .01]
    print(f"합계 {tot}행 · {len(touched)}종목 / 유예 봉 때문에 그날 순위(종목·점수)가 달라진 세션 {moved}/{len(labels)}")
    print(f"넣은 봉 {len(jumps)}개의 전일비를 야후 자체 이력의 전일비와 대조: 1%p 넘게 다른 것 {len(off)} {off}")


def part_c(data, cache, work):
    P, y = Panel(data, cache), yahoo(cache)
    # 식 확인: 저장된 기록이 온전한 날에서 같은 순위가 나오나
    for d in ("20261215", "20261222"):
        st = P.score[P.score.date == d].set_index("symbol").score
        r = P.rank(d)
        k = st.index.intersection(r.index)
        print(f"  식 확인 {d}: 저장 {len(st)} · 재계산 {len(r)} · 공통 {len(k)} · 공통 종목 점수 차 0.01 넘는 것 {int(((st[k] - r[k]).abs() > .01).sum())}")
    seed = sqlite3.connect(f"file:{(data / 'us_seed.db').as_posix()}?mode=ro", uri=True)
    ev = {s.replace(".", "-").replace("$", "-P"): d for s, d in seed.execute("SELECT symbol, MIN(date) FROM listing_events WHERE event='NEW' GROUP BY symbol")}
    prof = pd.read_csv(ROOT / "research" / "listing_new_history_20261226.csv", dtype=str)
    base = P.days
    C2, R2, V2 = P.C.copy(), P.R0.copy(), P.V.copy()
    added = []
    for s in prof.ysym:
        if s not in y or s not in C2.index:
            continue
        g = y[s].set_index("date").reindex(base)
        m = C2.loc[s].isna() & g.adj_close.notna()
        if m.any():
            C2.loc[s, m.values], R2.loc[s, m.values], V2.loc[s, m.values] = g.adj_close[m].values, g.close[m].values, g.volume[m].values
            added.append(s)
    Q = object.__new__(Panel)
    Q.C, Q.R0, Q.V, Q.days = C2, R2, V2, base
    rows, top = [], []
    days = [d for d in base if d >= "20260714"]
    for d in days:
        fut = [s for s in added if ev.get(s, "0") > d]            # 아직 나타나지 않은 종목은 둘 다에서 뺀다
        a, b = P.rank(d, fut), Q.rank(d, fut)
        ra, rb = pd.Series(range(1, len(a) + 1), a.index), pd.Series(range(1, len(b) + 1), b.index)
        extra = b.index.difference(a.index)
        rows += [(d, s, int(rb[s])) for s in extra]
        top.append((d, len(a), len(extra), len(set(a.index[:50]) - set(b.index[:50])), len(set(a.index[:200]) - set(b.index[:200]))))
    t = pd.DataFrame(top, columns=["date", "n", "extra", "top50_changed", "top200_changed"])
    e = pd.DataFrame(rows, columns=["date", "symbol", "rank"])
    best = e.groupby("symbol")["rank"].agg(["min", "size"]).sort_values("min")
    print(f"  {len(days)}세션 · 이력을 붙이면 새로 순위에 드는 종목 {e.symbol.nunique()}개 · 종목·날 {len(e):,}(하루 최대 {t.extra.max()}, 마지막 날 {t.extra.iloc[-1]} / 유니버스 {t.n.iloc[-1]:,})")
    print(f"  상위 50 구성이 바뀌는 날 {int((t.top50_changed > 0).sum())} · 상위 200 구성이 바뀌는 날 {int((t.top200_changed > 0).sum())}(하루 최대 {t.top200_changed.max()}종목)")
    print("  최고 순위(날 수): " + " · ".join(f"{s} {r['min']}({r['size']})" for s, r in best.head(20).iterrows()))


def part_d(data, cache, work):
    m = load(ROOT / "us_seed_collector.py", "seed_d")
    c = sqlite3.connect(f"file:{(data / 'us_seed.db').as_posix()}?mode=ro", uri=True)
    days = [d for (d,) in c.execute("SELECT DISTINCT date FROM listing_daily ORDER BY date")]
    prev, blocked, half = None, 0, 0
    for d in days:
        now = dict(c.execute("SELECT symbol, exchange FROM listing_daily WHERE date=?", (d,)))
        if prev:
            blocked += bool(m.gone_check(prev, now))
            cut = {s for i, s in enumerate(sorted(x for x, e in now.items() if e != "NASDAQ")) if i % 20 == 0}   # otherlisted 5% 만 빠진 가짜 파일
            half += bool(m.gone_check(prev, {k: v for k, v in now.items() if k not in cut}))
        prev = now
    print(f"  스냅샷 {len(days)}일: 실제 파일이 막힌 날 {blocked} · 한 파일에서 5% 를 뺀 가짜 파일이 막힌 날 {half}/{len(days) - 1}")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", required=True)
    ap.add_argument("--cache", required=True)
    ap.add_argument("--work", required=True, help="사본을 만들 임시 폴더")
    ap.add_argument("--part", choices=list("ABCDE"), required=True)
    a = ap.parse_args()
    w = pathlib.Path(a.work)
    w.mkdir(parents=True, exist_ok=True)
    print(f"=== {a.part} ===")
    globals()[f"part_{a.part.lower()}"](pathlib.Path(a.data), pathlib.Path(a.cache), w)

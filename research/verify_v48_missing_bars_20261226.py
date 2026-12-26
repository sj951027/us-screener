"""v48(이슈 #23) 정본 대조 — 읽기 전용. 정본은 조회만 하고, 재현용 작은 DB 는 --work 폴더에 만든다.
  python research/verify_v48_missing_bars_20261226.py --part A --db <us_ohlcv.db>              # 전 기간의 '직전 유니버스 중 당일 봉 없음' 분포
  python research/verify_v48_missing_bars_20261226.py --part B --db <us_ohlcv.db> --work <폴더> --days 20261214,20261223  python research/verify_v48_missing_bars_20261226.py --part C --db <us_ohlcv.db> --days 20261214,20261216          # 결손이 순위 50 · 200 의 구성과 동일가중 비교군에 준 영향

B 는 그날 첫 적재 시점의 봉 상태를 되살린 작은 DB 로 v47 과 v48 의 build_message() 를 돌려 줄 단위로 비교한다.

그때 없던 봉은 저장돼 있지 않으므로 되짚는다: 지금 봉으로 재면 그날 유니버스에 들어가는데 그날 점수 기록에는 없는 종목 = 그때 봉이 없던 종목.
  한계 — 가드 경계 종목과, 나중에 분할돼 지금의 조정가로만 $5 가드를 통과하는 종목(JAGX · VWAV 등)이 하루 최대 12개 안팎 섞인다(대부분 하이픈 없는 종목코드).
  이웃한 온전한 날에도 잡히는 종목을 빼면 09-25 는 1.00 → 0.85%, 08-12 · 10-05 는 0.3% 이하다. C 의 비교군 차이는 그래서 하이픈 종목만 센 값도 같이 찍는다.
  그 전에 한 번도 점수 기록에 없던 종목은 뺀다: 나중에 과거 이력이 채워진 종목(v40 에서 되살아난 51종목 · 종목코드가 바뀐 MSGK · CYPH 등)은 그때 DB 에 봉이 없어
  실행 시점의 '직전 유니버스'에도 없었다. 그래서 첫 기록일은 잴 수 없고, 처음 유니버스에 든 날 곧바로 봉이 빠진 종목은 세지 못한다."""
import argparse
import importlib.util
import re
import sqlite3
import subprocess
import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.stdout.reconfigure(encoding="utf-8", errors="replace")
FRAC, RANK = 0.005, 200


def load(db):
    con = sqlite3.connect(f"file:{Path(db).as_posix()}?mode=ro", uri=True)
    px = pd.read_sql("SELECT symbol,date,close,adj_close,volume FROM daily_ohlcv NOT INDEXED WHERE date>='20250601' AND close>0", con)
    sd = pd.read_sql("SELECT model,date,symbol,rank,score,industry FROM score_daily", con)
    con.close()
    return px, sd


class Panel:
    def __init__(self, px):
        n = px.groupby("date").size()
        self.ds = [d for d in n.index if n[d] >= .1 * n.max()]      # 휴장일 잔행 제외
        px = px[px.date.isin(set(self.ds))]
        self.C, self.K, self.V = (px.pivot(index="symbol", columns="date", values=v) for v in ("adj_close", "close", "volume"))
        self.R, self.A, self.memo = self.C.pct_change(axis=1, fill_method=None), self.K * self.V, {}

    def rank(self, d, without=None):
        """운영 점수식과 같은 순위(높은 순) — us_notify_test 와 따로 적은 것이라 서로의 검산이 된다."""
        if without or d not in self.memo:
            i, ds = self.ds.index(d), self.ds
            w, w63, amt = self.R[ds[i - 20:i + 1]], self.R[ds[i - 62:i + 1]], self.A[ds[i - 19:i + 1]].mean(axis=1)
            n = w.notna().sum(axis=1)
            ok = (w.std(axis=1, ddof=1) >= .003) & ((w == 0).sum(axis=1) / n.where(n > 0) <= .5) & (self.K[d] >= 5) & (amt >= 1e6)
            if without:      # 백분위의 모집단에서도 빠진다(봉이 없으면 가드를 못 지나므로 운영과 같다)
                ok &= ~ok.index.isin(without)
            m, u, z = ((self.C[ds[i - 21]] / self.C[ds[i - 252]] - 1)[ok], ((w63 > 0).sum(axis=1) / w63.notna().sum(axis=1))[ok],
                       np.log10(amt[ok]))
            s = m.rank(pct=True) + u.rank(pct=True).fillna(.5) + z.rank(pct=True).fillna(.5)
            out = list(s[m.notna()].sort_values(ascending=False).index)
            if without:
                return out
            self.memo[d] = out
        return self.memo[d]


def at_the_time(p, sd, d):
    """(직전 유니버스 순위, 그때 당일 봉이 없던 종목 집합, 그때 DB 에 이력이 없던 종목 집합)."""
    v0 = sd[sd.model == "us_mus_v0"]
    known, stored = set(v0.symbol[v0.date < d]), set(v0.symbol[v0.date == d])
    full = p.rank(p.ds[p.ds.index(d) - 1])
    late = set(p.rank(d)) - stored
    never = set(p.K.index[p.K[d].isna()])
    return [s for s in full if s in known], late | never, (set(full) | late) - known - stored


def part_a(p, sd):
    days = [d for d in sorted(sd.date[sd.model == "us_mus_v0"].unique()) if d in p.ds and p.ds.index(d) > 252][1:]
    rows = []
    for d in days:
        prev, miss, _ = at_the_time(p, sd, d)
        g = [(k, s) for k, s in enumerate(prev, 1) if s in miss]
        never = [s for _, s in g if pd.isna(p.K.at[s, d])]
        rows.append((d, len(prev), len(g), 100 * len(g) / len(prev), sum("-" in s for _, s in g), len(never),
                     " ".join(f"{s}({k})" for k, s in g if k <= RANK)))
    t = pd.DataFrame(rows, columns=["세션", "직전유니버스", "봉없음", "비율%", "하이픈", "지금도없음", "직전200안"]).set_index("세션")
    hit = t[t["비율%"] >= 100 * FRAC]
    rest = t[t["비율%"] < 100 * FRAC]["비율%"]
    print(f"세션 {len(t)}일({days[0]}~{days[-1]}) · {FRAC:.1%} 이상 {len(hit)}일")
    print(hit.round(2).to_string())
    print(f"그 밖 {len(rest)}일: 중앙 {rest.median():.2f}% · 최대 {rest.max():.2f}% / 걸린 날 최소 {hit['비율%'].min():.2f}%")
    print("직전 200위 안 종목이 빠진 날:", t[t["직전200안"] != ""]["직전200안"].to_dict())


def part_c(p, sd, days):
    """같은(지금) 봉으로 결손 종목을 넣고 뺀 순위 · 저장된 순위 · 20거래일 뒤 동일가중 수익을 비교. 그때 이력이 없던 종목은 양쪽에서 뺀다."""
    swap = lambda a, b, k: (len(set(a[:k]) - set(b[:k])), sorted(set(a[:k]) - set(b[:k])), sorted(set(b[:k]) - set(a[:k])))
    for d in days:
        _, miss, nohist = at_the_time(p, sd, d)
        full = p.rank(d, nohist | {""})
        gone = set(full) & miss
        thin = p.rank(d, nohist | gone)
        v0 = sd[(sd.model == "us_mus_v0") & (sd.date == d)].sort_values("rank").symbol.tolist()
        line = f"{d} 결손 {len(gone)}(하이픈 {sum('-' in s for s in gone)})"
        for k in (50, 200):
            n, a, b = swap(full, thin, k)
            line += f" · {k}위: 결손만 {n}{f' (채우면 {a} / 빠지면 {b})' if n else ''}, 저장 대비 {swap(full, v0, k)[0]}, 자리 이동 {sum(x != y for x, y in zip(full[:k], thin[:k]))}칸"
        i = p.ds.index(d)
        if i + 20 < len(p.ds):
            r = p.C[p.ds[i + 20]] / p.C[d] - 1
            hy = {s for s in gone if "-" in s}
            line += " · 20일 동일가중 차(포함 − 제외) %p: " + " / ".join(
                f"{n} {100 * (r.reindex(sorted(set(thin) | g)).mean() - r.reindex(sorted(thin)).mean()):+.3f}" for n, g in (("전체", gone), ("하이픈만", hy)))
        print(line)


def module(name, source):
    spec = importlib.util.spec_from_loader(name, loader=None)
    m = importlib.util.module_from_spec(spec)
    m.__file__ = str(ROOT / "us_notify_test.py")
    exec(compile(source, name, "exec"), m.__dict__)
    return m


def part_b(p, px, sd, days, work, base):
    old = module("notify_old", subprocess.run(["git", "show", f"{base}:us_notify_test.py"], cwd=ROOT, capture_output=True, check=True).stdout.decode("utf-8"))
    new = module("notify_new", (ROOT / "us_notify_test.py").read_text(encoding="utf-8"))
    bad = 0
    for d in days:
        prev, miss, nohist = at_the_time(p, sd, d)
        lo = p.ds[p.ds.index(d) - 262]
        q = px[(px.date >= lo) & (px.date <= d) & ~((px.date == d) & px.symbol.isin(miss))]
        q = q[~q.symbol.isin(nohist)]
        work.mkdir(parents=True, exist_ok=True)
        db = work / f"replay_{d}.db"
        db.unlink(missing_ok=True)
        c = sqlite3.connect(db)
        q.to_sql("daily_ohlcv", c, index=False)
        sd[(sd.date <= d) & (sd.date >= p.ds[p.ds.index(d) - 12])].to_sql("score_daily", c, index=False)   # IC 줄은 최근 기록만으로 비교
        c.execute("CREATE INDEX i ON score_daily(model, date)")
        c.commit()
        c.close()
        msgs = []
        for m in (old, new):
            m.OHLCV_DB, m.SEED_DB, m.DATA_DIR = db, work / "absent.db", work
            m.index_dates_for = lambda *_, d=d: {x for x in p.ds if x <= d}
            msgs.append(m.build_message())
        (a, da, pa), (b, db_, pb) = msgs
        a, b = a.splitlines(), b.splitlines()
        diff = [(x, y) for x, y in zip(a, b) if x != y]
        g = [(k, s) for k, s in enumerate(prev, 1) if s in miss]
        want_note = f" · 당일 봉 없음 {len(g):,}종목({len(g) / len(prev):.1%})" if len(g) / len(prev) >= FRAC else ""
        want_top = [s for k, s in g if k <= RANK]
        health = [(x, y) for x, y in diff if x.startswith("🗄")]
        head = [(x, y) for x, y in diff if y.startswith("⚠️ <b>점검 필요") or x.startswith("✅")]
        ok = (da == db_ == d and not pa and not pb and len(a) == len(b) and len(diff) == len(health) + len(head)
              and (health == [(health[0][0], health[0][0] + want_note)] if want_note else not health)
              and (len(head) == 1 and re.findall(r"([A-Z][A-Z0-9-]*)\(\d+위\)", head[0][1]) == want_top[:new.TOP_N] if want_top else not head))
        bad += not ok
        print(f"{'✅' if ok else '❌'} {d}: 전체 {len(a)}줄 중 다른 줄 {len(diff)} · 독립 계산 봉 없음 {len(g)}/{len(prev)} · 직전 200위 안 {want_top}")
        for _, y in diff:
            print("     ", y[-230:])
        db.unlink()
    print("대조", "통과" if not bad else f"실패 {bad}일")
    return bad


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--part", choices="ABC", required=True)
    ap.add_argument("--db", required=True)
    ap.add_argument("--work", type=Path)
    ap.add_argument("--days", default="")
    ap.add_argument("--base", default="05a9ef8", help="비교 기준 커밋(v47)")
    a = ap.parse_args()
    px_, sd_ = load(a.db)
    pan = Panel(px_)
    if a.part == "A":
        part_a(pan, sd_)
    elif a.part == "C":
        part_c(pan, sd_, a.days.split(","))
    else:
        sys.exit(1 if part_b(pan, px_, sd_, a.days.split(","), a.work, a.base) else 0)

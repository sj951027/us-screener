# -*- coding: utf-8 -*-
"""
us_anchor_batch_recheck_20261226.py — 이슈 #18 후속: 앵커가 치우친 과거 스캔을 같은 정의 그대로, 앵커 범위만 바꿔 1회 재집계 (읽기 전용)
=====================================================================================================================
새 특징·새 임계값·새 조합을 보는 스캔이 아니다. 저장소의 원 스크립트를 디스크에서 고치지 않고 읽어 와 메모리에서만 아래 네 곳을 바꿔 실행한다
(바꾸는 문자열은 정확히 정해진 횟수만큼 나와야 하고, 아니면 멈춘다).
  1) DB 경로와 출력 폴더   2) 앵커 목록(날짜로 지정)   3) 가드에 규칙 ④ 조건 추가   4) 95% 유의한 팩터만 돌리는 조건부 짝비교 → 원 스캔이 돌린 팩터를 그대로
공매도 × 가격 1단계(DESIGN_us_options_revision_alpha_20261224.md §8-1 의 1번, '하지 않는다')는 대상이 아니다 — 09-11 · 09-16 의 svr 스캔 정의만 다시 잰다.

■ 잠금 — 수익 수치를 보기 전에 고정(2026-12-26). 실행 뒤 이 절을 고치지 않는다.
  자료       정본 12-24 판(us_ohlcv.db sha256 1e9710d1…56063, 시세 ~20261223 — 같은 날 앞선 E1 재집계와 같은 파일).
  자료 상태  원 스캔 때로 맞출 수 있는 것은 맞춘다: 시세 날짜 목록의 시작·끝 · 내부자 공시 ≤ 2026-03-31(8~9월 스캔) · 09-06 스캔은 2024q1 이후 플래그 0(프록시 상태) ·
             09-11 공매도 스캔은 적재 ≤ 20250702 · 큰 승자 스캔은 9-16 판 스크립트(git 1e5b3bf, 분기 매출 수정 전 식).
             못 맞추는 것: 그 뒤 재수집된 가격 · 공시 추가분 · 등급 이력 추가분 · 업종 분류. 그래서 '원 범위'도 같은 판으로 다시 잰다.
  범위       ORIG = 원 스캔의 앵커 그대로(규칙 미적용)
             C0801 = 같은 격자에서 앵커 ≥ 20240801 + 규칙 ①(날짜 목록 ≥ 20230713 · 휴장일 잔행 제외) + 규칙 ④(새 코드의 등장일 전 앵커 제외)
             C0715 = 위와 같고 앵커 ≥ 20240715(실측 경계 — 참고)
             G1101 = 위와 같고 앵커 ≥ 20231101(63일 가드만 쓰는 프레임)
             C0801n = C0801 에서 규칙 ④ 만 뺀 것(④ 의 몫을 보기 위해 — 참고)
             끝 앵커는 원 스캔 그대로. 다른 경계는 시험하지 않는다.
  판정 범위  mom12 · us_mus_v0 점수 · 52주 고점 · 200일선이 들어가는 값과 그런 특징을 함께 비교한 스캔 = C0801.
             63일 가드만 쓰는 프레임(이벤트 스캔 본 프레임·통제 검증, 공매도 IC·십분위) = G1101(C0801 은 참고로 나란히).
  상태       B+ / B− = Bonferroni CI 가 0 을 벗어남 · + / − = 95% CI 만 0 을 벗어남 · 0 = 95% CI 가 0 을 포함.
  판정       (발표값의 상태, ORIG 의 상태, 판정 범위의 상태)
             유지       = 셋이 같다
             앵커로 바뀜 = 발표 = ORIG 인데 판정 범위에서 다르다
             자료 판 차이 = 발표 ≠ ORIG 이고 ORIG = 판정 범위
             둘 다      = 그 밖
             문장이 '0 포함/무신호/기움'만 말하면 상태가 0 인 채 부호가 바뀐 것은 '유지'로 두고 부호를 적는다.
             상태가 바뀌어도 그 스캔의 처리(채택 안 함·보류·탈락)가 뒤집히는지는 따로 적는다.
  통계       원 스크립트의 부트스트랩(블록·횟수·난수 시드) 그대로. 앵커 수가 달라 난수열은 달라진다.
  당시 판 대조  앵커별 값이 CSV 로 저장된 스캔은 그 CSV 에서 앞 앵커만 뺀 평균도 낸다(자료 판의 영향 없이 앵커만의 효과). CI 는 같은 블록 부트스트랩.
  '유지'는 같은 개발자료에서 표본 정의를 고쳐도 모양이 같다는 뜻이고, 검증이 아니다. 표본이 줄면 '0 포함'은 저절로 충족되기 쉽다.

■ 잠금 뒤 고친 것(2026-12-26, 코드 검토 지적 — C0801·C0715·G1101 의 수익 수치를 열어 보기 전. 범위·판정 기준은 그대로)
  a) 재무·실적 공시(xbrl_facts · earnings_events)도 스캔의 시세 끝 날짜까지로 자른다 — 원 스크립트의 동률 정렬이 뒤에 쌓인 행 수에 따라 다른 회계기간 값을 집는다.
  b) 큰 승자 스캔 ipo1y 의 경계(ds[60])는 원 날짜 목록의 60번째 날로 고정 — 목록을 자르면 정의가 밀린다.   c) 직교 후속의 이상치 확인은 원래처럼 새 난수로 시작.
  d) 규칙 3(첫 앵커 보유율 90% 미만이면 중단)과, 가격 기준을 넘는 종목 가운데 규칙 ④ 로 빠진 수를 출력에 추가.

    python research/us_anchor_batch_recheck_20261226.py cache --data-dir <정본 폴더> --work-dir <임시 폴더>
    python research/us_anchor_batch_recheck_20261226.py run   --data-dir … --work-dir … --scan sec --var ORIG
"""
import argparse
import contextlib
import io
import os
import re
import sqlite3
import subprocess
import sys
import time
import warnings
from pathlib import Path

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
BACKFILL0 = "20230713"
VARS = {"ORIG": (None, False), "C0801": ("20240801", True), "C0715": ("20240715", True), "G1101": ("20231101", True), "C0801n": ("20240801", False)}
ANCH252 = "anchors = [i for i in range(252, len(ds) - 20, 5)]"
GUARD = "(RC[t] >= 5)"

# scan: 스크립트 · 첫 앵커(252번째 또는 지정 번째 날짜) · 시세 끝 · 자료 상태
SCANS = {
    "scan2":     dict(files=["us_factor_scan2_20260819.py"], first="20240715", k=252, hi="20260818"),
    "scan2_fu":  dict(files=["us_scan2_followup.py"], first="20240715", k=252, hi="20260818"),
    "h1":        dict(files=["us_h1_scan_20260822.py"], first="20240715", k=252, hi="20260820"),
    "sec":       dict(files=["us_sec_scan_20260830.py"], first="20240610", k=252, hi="20260828", ins="2026-03-31"),
    "sec_fu":    dict(files=["us_sec_scan_followup.py"], first="20240610", k=252, hi="20260828"),
    "sue":       dict(files=["us_sue_scan_20260830.py"], first="20240610", k=252, hi="20260828"),
    "quality":   dict(files=["us_quality_scan_20260830.py"], first="20240610", k=252, hi="20260828"),
    "orth":      dict(files=["us_orth_scan_20260906.py"], first="20240506", k=252, hi="20260904", ins="2026-03-31", proxy=True),
    "orth_fu":   dict(files=["us_orth_scan_followup.py"], first="20240506", k=252, hi="20260904", ins="2026-03-31", proxy=True),
    "nsi":       dict(files=["us_nsi_scan_20260906.py"], first="20240506", k=252, hi="20260904"),
    "arch":      dict(files=["us_arch_scan_20260906.py"], first="20240506", k=252, hi="20260904", ins="2026-03-31", proxy=True),
    "arch_fu":   dict(files=["us_arch_scan_followup.py"], first="20240506", k=252, hi="20260904", ins="2026-03-31", proxy=True),
    "orth_re":   dict(files=["us_orth_scan_20260906.py"], first="20240409", k=252, hi="20260910", ins="2026-03-31"),
    "sv0911":    dict(files=["us_shortvol_scan_20260911.py"], first="20240409", k=252, hi="20260910", sv="20250702"),
    "sv0916":    dict(files=["us_shortvol_scan_20260911.py"], first="20240325", k=252, hi="20260915", sv="20260915"),
    "bigwin":    dict(files=["us_bigwin_scan_20260916.py", "us_bigwin_followup_20260916.py"], first="20240617", k=252, hi="20260915", ins="2026-03-31", rev="1e5b3bf"),
    "event":     dict(files=["us_event_scan_20261128.py"], first="20230207", k=63, hi="20261125"),
    "event_fu":  dict(files=["us_event_scan_followup_20261128.py"], first="20230207", k=63, hi="20261125"),
    "event_rv":  dict(files=["us_event_scan_review_20261128.py"], first="20230207", k=63, hi="20261125"),
}


def cache(D, work):
    """시세를 한 번만 읽어 행렬로 둔다(원 스크립트의 pivot 과 같은 값)."""
    con = sqlite3.connect(f"file:{(D / 'us_ohlcv.db').as_posix()}?mode=ro", uri=True)
    syms = [r[0] for r in con.execute("SELECT DISTINCT symbol FROM daily_ohlcv ORDER BY symbol")]
    dates = [r[0] for r in con.execute("SELECT DISTINCT date FROM daily_ohlcv ORDER BY date")]
    si, di = {s: i for i, s in enumerate(syms)}, {d: i for i, d in enumerate(dates)}
    A = np.full((3, len(syms), len(dates)), np.nan)
    cur = con.execute("SELECT symbol, date, adj_close, close, volume FROM daily_ohlcv")
    while True:
        r = cur.fetchmany(400_000)
        if not r:
            break
        s, d = np.fromiter((si[x[0]] for x in r), int, len(r)), np.fromiter((di[x[1]] for x in r), int, len(r))
        for k in range(3):
            A[k, s, d] = np.array([np.nan if x[2 + k] is None else x[2 + k] for x in r], float)
    np.savez(work / "px.npz", A=A, syms=np.array(syms), dates=np.array(dates))
    print("시세 캐시", A.shape, dates[0], dates[-1])


class Px:
    """원 스크립트의 df.pivot(...) 자리에 들어가는 시세 묶음."""

    def __init__(self, work, lo, hi, drop_residue):
        z = np.load(work / "px.npz")
        A, syms, dates = z["A"], z["syms"].astype(object), z["dates"].astype(object)
        cnt = np.isfinite(A[0]).sum(0)
        keep = np.array([lo <= d <= hi for d in dates]) & (cnt > 0)
        if drop_residue:
            keep &= cnt >= 0.1 * cnt.max()
        A = A[:, :, keep]
        row = np.isfinite(A).any(axis=(0, 2))
        self.m = {c: pd.DataFrame(A[k][row], index=pd.Index(syms[row], name="symbol"), columns=pd.Index(dates[keep], name="date"))
                  for k, c in enumerate(("adj_close", "close", "volume"))}

    def pivot(self, index, columns, values):
        return self.m[values].copy()


def date_list(work, S):
    """원 스캔의 날짜 목록: 첫 앵커가 k 번째가 되게 시작을 정하고 hi 에서 끝낸다."""
    z = np.load(work / "px.npz")
    dates, cnt = [str(d) for d in z["dates"]], None
    i = dates.index(S["first"])
    return dates[i - S["k"]], S["hi"]


def run(D, work, scan, var, outroot):
    S, (cut, r4) = SCANS[scan], VARS[var]
    out = outroot / scan / var
    out.mkdir(parents=True, exist_ok=True)
    lo, hi = date_list(work, S)
    orig_px = Px(work, lo, hi, drop_residue=scan in ("bigwin", "event", "event_fu", "event_rv"))   # 원 스크립트에 10% 필터가 있던 것만
    ods = list(orig_px.m["close"].columns)
    px = orig_px if cut is None else Px(work, max(lo, BACKFILL0), hi, drop_residue=True)
    seed = sqlite3.connect(f"file:{(D / 'us_seed.db').as_posix()}?mode=ro", uri=True)
    first = pd.read_sql_query("SELECT symbol, MIN(date) f FROM listing_daily GROUP BY symbol", seed).set_index("symbol")["f"]
    snap0 = first.min()
    late = first[first > snap0].reindex(px.m["close"].index)
    info = {}

    def R4(t):
        """규칙 ④: 상장 목록 첫 등장이 첫 스냅샷보다 뒤인 종목은 그 날짜 전 앵커에서 뺀다."""
        if not r4:
            return pd.Series(True, index=late.index)
        bad = (late > t).fillna(False)
        info.setdefault("r4", []).append(int((bad & (px.m["close"][t] >= 5)).sum()))
        return ~bad

    def coverage(t, win):
        """규칙 3: 63일 이력 조건을 걸기 전 종목(종가 ≥ $5 · 20일 평균 거래대금 ≥ $1M) 중 창 시작일에 가격이 있는 비율."""
        cc, vv, aa = px.m["close"], px.m["volume"], px.m["adj_close"]
        i = cc.columns.get_loc(t)
        u = (cc[t] >= 5) & ((cc.iloc[:, i - 19:i + 1] * vv.iloc[:, i - 19:i + 1]).mean(axis=1) >= 1e6)
        return float(aa.iloc[:, i - win][u].notna().mean()), int(u.sum())

    def grid(ds, start, end, step):
        """원 스캔의 앵커 날짜(원 날짜 목록에서 range(start, end, step)) → 지금 날짜 목록의 위치."""
        dd = [ods[i] for i in range(start, end, step)]
        pos = {d: k for k, d in enumerate(ds)}
        keep = [d for d in dd if cut is None or d >= cut]
        info.setdefault("anchors", (len(dd), dd[0], dd[-1], len(keep), keep[0], keep[-1], sum(d < "20240715" for d in dd), sum(d < "20231005" for d in dd)))
        win = 62 if S["k"] == 63 or (scan.startswith("sv") and keep[0] < "20240715") else 252
        if pos[keep[0]] >= win:
            info["cov"] = (win, *coverage(keep[0], win))
            if cut is not None and info["cov"][1] < 0.9:
                raise SystemExit(f"[{scan}/{var}] 첫 앵커 {keep[0]} 의 {win}일 창 보유율 {info['cov'][1]:.1%} < 90% — 규칙 3 으로 멈춤")
        return [pos[d] for d in keep]

    n = len(ods)
    real = pd.read_sql_query

    def read(sql, con, *a, **k):
        q = " ".join(sql.split())
        low = q.lower()
        if "from daily_ohlcv" in low and "count(" not in low:
            return px
        if "from short_volume_daily" in low and "sv" in S:
            q = re.sub(r"(?i)from short_volume_daily where", f"from short_volume_daily where date <= '{S['sv']}' and", q)
        if "from short_interest" in low:
            glob = "settlement_date glob '[0-9][0-9][0-9][0-9][0-9][0-9][0-9][0-9]'"     # 형식 불량 행(백로그) 제외 — 원 스캔 때는 없던 행
            q = re.sub(r"(?i) where ", f" where {glob} and ", q) if " where " in low else q + f" where {glob}"
        r = real(q, con, *a, **k)
        if "from xbrl_facts" in low or "from earnings_events" in low:
            r = r[r["filed"] <= f"{hi[:4]}-{hi[4:6]}-{hi[6:]}"].reset_index(drop=True)
        if "from insider_tx" in low:
            if "ins" in S:
                r = r[r["filed"] <= S["ins"]].reset_index(drop=True)
            if S.get("proxy"):
                c = [x for x in ("is_officer", "is_director", "is_tenpct") if x in r]
                r.loc[r["quarter"] >= "2024q1", c] = 0
            info["insider_rows"] = len(r)
        return r

    def sub(src, old, new, count=1):
        got = src.count(old)
        if got != count:
            raise SystemExit(f"[{scan}] 바꿀 문자열이 {got}번 나온다(기대 {count}): {old[:70]}")
        return src.replace(old, new)

    def load(name):
        if S.get("rev") and "followup" not in name:
            t = subprocess.run(["git", "show", f"{S['rev']}:research/{name}"], cwd=HERE, capture_output=True, check=True).stdout.decode("utf-8")
            return t.replace("\r\n", "\n")
        return (HERE / name).read_text(encoding="utf-8")

    def patch(name, src):
        src = src.replace("/tmp/us-screener-data/", D.as_posix() + "/").replace("us-screener-data/", D.as_posix() + "/")
        src = src.replace("/tmp/work/research/", "").replace('"research/us_h1', '"us_h1')
        if name == "us_h1_scan_20260822.py":
            src = sub(src, "anchors=list(range(start,len(ds)-1))", "anchors=__grid__(ds, __ods__.index('20240715'), __n__ - 1, 1)")
            return sub(src, "okm=(RC[t]>=5)&", "okm=(RC[t]>=5)&__R4__(t)&")
        if name == "us_scan2_followup.py":
            src = sub(src, "anchors=[i for i in range(252,len(ds)-20,5)]", "anchors=__grid__(ds, 252, __n__ - 20, 5)")
            return sub(src, "ok=(RC[t]>=5)&", "ok=(RC[t]>=5)&__R4__(t)&")
        if name == "us_orth_scan_followup.py":
            src = sub(src, "anchors = [i for i in range(252, len(ds) - 40, 5)]", "anchors = __grid__(ds, 252, __n__ - 40, 5)")
            v = (HERE / "us_orth_scan_verify.py").read_text(encoding="utf-8").split("exec(head)\n")[1]      # 이상치 의존도 확인(같은 캐시를 쓴다)
            src += '\nprint("\\n== V. 이상치 의존도")\nRNG = np.random.default_rng(20260906)\n' + v
        elif name == "us_arch_scan_followup.py":
            head = (HERE / "us_arch_scan_20260906.py").read_text(encoding="utf-8").split("MODELS = {")[0]
            tail = src.split("exec(head)\n")[1]
            src = head.replace("us-screener-data/", D.as_posix() + "/") + "\n" + sub(tail, "anchors=[i for i in range(252,len(ds)-20,5)]", "anchors=__grid__(ds, 252, __n__ - 20, 5)")
        elif name == "us_shortvol_scan_20260911.py":
            src = sub(src, "anchors_ic = list(range(i_first, i_last + 1, 5))", "anchors_ic = __grid__(ds, *__sv__(sv_dates), 5)")
        elif name.startswith("us_event_scan"):
            src = sub(src, "anchors = list(range(63, len(ds) - H, STEP))", "anchors = __grid__(ds, 63, __n__ - H, STEP)")
        elif name == "us_bigwin_followup_20260916.py":
            return src
        else:
            src = sub(src, ANCH252, "anchors = __grid__(ds, 252, __n__ - 20, 5)")
        src = sub(src, GUARD, GUARD + " & __R4__(t)")
        # 조건부 짝비교: 원 스캔에서 돌린 팩터를 그대로 돌린다(범위에 따라 항목이 사라지지 않게)
        if name == "us_sec_scan_20260830.py":
            src = sub(src, "if not (np.isfinite(lo) and (lo > 0 or hi < 0)): continue", "if f not in ('pead_ann','ep','bm','cfoy'): continue")
        if name == "us_quality_scan_20260830.py":
            src = sub(src, "if not (np.isfinite(lo) and (lo > 0 or hi < 0) and np.sign(mic) == sgn): continue", "if f not in ('cfo_at','roa','snbm'): continue")
        if name == "us_factor_scan2_20260819.py":
            src = sub(src, "for (f, n, m, lo, hi, lob, hib, c) in rows1 if (lo > 0 or hi < 0)]", "for (f, n, m, lo, hi, lob, hib, c) in rows1 if f in ('vol_cv','upratio126','dd252','dd63','dtc_chg','rv63')]")
        if name == "us_bigwin_scan_20260916.py":
            src = sub(src, "(first_date.reindex(idx) > ds[60])", "(first_date.reindex(idx) > __ods__[60])")
            src = src.split("# ═════════════════════════ F5.")[0]            # 실기록 구간(F5)은 과거 앵커와 무관 — 돌리지 않는다
        return src

    def sv_range(sv_dates):
        last = max(i for i in range(n) if ods[i] <= sv_dates[-1]) - 20
        return max(80, ods.index("20230501") + 21), last + 1

    buf = io.StringIO()
    cwd = os.getcwd()
    os.chdir(out)
    pd.read_sql = pd.read_sql_query = read
    warnings.filterwarnings("ignore")
    argv = sys.argv
    t0 = time.time()
    try:
        for name in S["files"]:
            g = {"__name__": "__main__", "__file__": str(out / name), "__grid__": grid, "__R4__": R4, "__ods__": ods, "__n__": n, "__sv__": sv_range}
            sys.argv = [name, "--data-dir", str(D)]
            code = compile(patch(name, load(name)), name, "exec")
            with contextlib.redirect_stdout(buf):
                exec(code, g)
    finally:
        os.chdir(cwd)
        sys.argv = argv
        pd.read_sql = pd.read_sql_query = real
        (out / "stdout.txt").write_text(buf.getvalue(), encoding="utf-8")
    a = info["anchors"]
    ds = list(px.m["close"].columns)
    r4n, cv = info.get("r4", [0]), info.get("cov", (0, np.nan, 0))
    print(f"{scan:9s}{var:7s} 앵커 {a[3]}개 {a[4]}→{a[5]} (원 {a[0]} {a[1]}→{a[2]} · <20240715 {a[6]} · <20231005 {a[7]}) · 날짜 {ds[0]}→{ds[-1]} {len(ds)}일 · 첫 앵커 {cv[0]}일 창 보유율 {cv[1]:.1%}(n {cv[2]:,}) · ④ 로 빠진 종목(종가 ≥ $5) 앵커 평균 {np.mean(r4n):.1f} 최대 {max(r4n)}"
          f" · 내부자 {info.get('insider_rows', '-')} · {time.time() - t0:.0f}초", flush=True)


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["cache", "run"])
    ap.add_argument("--data-dir", required=True)
    ap.add_argument("--work-dir", required=True)
    ap.add_argument("--scan")
    ap.add_argument("--var")
    a = ap.parse_args()
    Dd, Wd = Path(a.data_dir).resolve(), Path(a.work_dir).resolve()
    Wd.mkdir(parents=True, exist_ok=True)
    if a.cmd == "cache":
        cache(Dd, Wd)
    else:
        for s in a.scan.split(","):
            for v in a.var.split(","):
                run(Dd, Wd, s, v, Wd / "out")

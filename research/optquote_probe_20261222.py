"""
optquote_probe_20261222.py — 이슈 #11 1단계: 몇 종목의 옵션 호가·IV·미결제약정을 지금 시각에 조회해 CSV 로 남기고, 앞서 남긴 CSV 와 비교한다.

조회만 한다(야후 · 종목당 요청 3회 안팎). 수집기·정본 DB 는 건드리지 않는다. 결과는 research/optquote_probe/ 에 쌓인다.
왜: 옵션 스냅샷의 IV·스큐가 '다음 날이 거래일인 새벽'에 받은 세션에서 거의 전부 비거나 가짜 값이다(이슈 #11). 원인 추정은
  개장 전 호가(bid·ask) 0. 저녁(미국 동부 19:40~22:26)에 받은 세션은 99~100% 였다 — 같은 종목·같은 만기를 새벽과 저녁에 나란히 본다.
  미결제약정이 저녁과 새벽에 같은 값인지도 같이 본다(저녁 분리 수집에서 새벽 실행을 건너뛸지 병합할지의 근거).

사용:
  python research/optquote_probe_20261222.py --label dawn_tue          # 조회 → research/optquote_probe/<UTC시각>_<label>.csv
  python research/optquote_probe_20261222.py --label eve_tue --compare research/optquote_probe/<앞 파일>.csv
  python research/optquote_probe_20261222.py --label x --expiry-from research/optquote_probe/<앞 파일>.csv   # 앞 파일과 같은 만기를 조회
"""
import argparse
import csv
import datetime as dt
import sys
from pathlib import Path

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

SYMS = ["AAPL", "MSFT", "NVDA", "XOM", "JPM", "OKTA"]   # 대형 5 + 12-22 관측 순위 1위(한 종목으로 단정하지 않기 위해 여럿)
OUT = Path(__file__).resolve().parent / "optquote_probe"
COLS = ["utc", "symbol", "expiry", "side", "strike", "bid", "ask", "lastPrice", "impliedVolatility", "openInterest", "volume", "lastTradeDate", "spot"]
DTE_MIN, DTE_MAX = 5, 75    # 수집기(us_options_collector)와 같은 만기 창
IV_REAL = 0.08              # 이슈 #11 댓글(12-22)의 '실질 채움' 기준 — 정상 세션의 풋 IV 최솟값 0.15 안팎과 가짜 값(1/64 의 배수) 사이
NEAR = 5                    # 현물가에 가까운 행사가 몇 개를 '근처'로 볼지(요약용)


def fetch(expiries=None):
    import yfinance as yf
    now = dt.datetime.now(dt.timezone.utc)
    stamp = now.strftime("%Y-%m-%dT%H:%M:%SZ")
    rows = []
    for s in SYMS:
        try:
            t = yf.Ticker(s)
            e = (expiries or {}).get(s) or next(x for x in t.options if DTE_MIN <= (dt.date.fromisoformat(x) - now.date()).days <= DTE_MAX)
            ch, spot = t.option_chain(e), float(t.fast_info["lastPrice"])
            for side, df in (("call", ch.calls), ("put", ch.puts)):
                for _, r in df.iterrows():
                    rows.append([stamp, s, e, side, float(r["strike"]), r.get("bid"), r.get("ask"), r.get("lastPrice"), r.get("impliedVolatility"),
                                 r.get("openInterest"), r.get("volume"), str(r.get("lastTradeDate"))[:19], spot])
        except Exception as ex:
            print(f"  ⚠️ {s}: {type(ex).__name__} {str(ex)[:120]}")
    return stamp, rows


def num(v):
    try:
        v = float(v)
        return v if v == v else 0.0
    except (TypeError, ValueError):
        return 0.0


def load(path):
    with open(path, encoding="utf-8", newline="") as fh:
        return [dict(zip(COLS, r)) for r in list(csv.reader(fh))[1:]]


def summarize(rows, title):
    print(f"== {title} ==")
    print("  종목 만기 쪽 | 행 | bid>0 | ask>0 | IV≥0.08 | OI>0 | 현물가 근처 5개: bid>0 · IV 중앙")
    out = {}
    keys = sorted({(r["symbol"], r["expiry"], r["side"]) for r in rows})
    for k in keys:
        g = [r for r in rows if (r["symbol"], r["expiry"], r["side"]) == k]
        spot = num(g[0]["spot"])
        near = sorted(g, key=lambda r: abs(num(r["strike"]) - spot))[:NEAR]
        ivs = sorted(num(r["impliedVolatility"]) for r in near)
        st = dict(n=len(g), bid=sum(num(r["bid"]) > 0 for r in g), ask=sum(num(r["ask"]) > 0 for r in g),
                  iv=sum(num(r["impliedVolatility"]) >= IV_REAL for r in g), oi=sum(num(r["openInterest"]) > 0 for r in g),
                  near_bid=sum(num(r["bid"]) > 0 for r in near), near_iv=ivs[len(ivs) // 2] if ivs else 0.0,
                  oi_sum=sum(num(r["openInterest"]) for r in g), vol_sum=sum(num(r["volume"]) for r in g), spot=spot)
        out[k] = st
        print(f"  {k[0]:5s} {k[1]} {k[2]:4s} | {st['n']:3d} | {st['bid']:3d} | {st['ask']:3d} | {st['iv']:3d} | {st['oi']:3d} | {st['near_bid']}/{len(near)} · {st['near_iv']:.4f}")
    return out


def compare(new_rows, old_rows, new_name, old_name):
    print(f"== 비교: 지금({new_name}) vs 앞({old_name}) — 같은 (종목 · 만기 · 쪽 · 행사가)만 ==")
    old = {(r["symbol"], r["expiry"], r["side"], num(r["strike"])): r for r in old_rows}
    by = {}
    for r in new_rows:
        o = old.get((r["symbol"], r["expiry"], r["side"], num(r["strike"])))
        if o is not None:
            by.setdefault((r["symbol"], r["expiry"], r["side"]), []).append((r, o))
    if not by:
        print("  겹치는 행이 없다(만기가 다르다 — --expiry-from 으로 같은 만기를 조회).")
        return
    print("  종목 만기 쪽 | 겹친 행 | OI 같은 행 | OI 합 앞→지금 | 거래량 합 앞→지금 | bid>0 앞→지금 | IV≥0.08 앞→지금 | lastPrice 같은 행")
    tot = dict(n=0, oi_same=0)
    for k in sorted(by):
        pairs = by[k]
        oi_same = sum(num(a["openInterest"]) == num(b["openInterest"]) for a, b in pairs)
        tot["n"] += len(pairs)
        tot["oi_same"] += oi_same
        print(f"  {k[0]:5s} {k[1]} {k[2]:4s} | {len(pairs):3d} | {oi_same:3d} | {sum(num(b['openInterest']) for _, b in pairs):,.0f} → {sum(num(a['openInterest']) for a, _ in pairs):,.0f}"
              f" | {sum(num(b['volume']) for _, b in pairs):,.0f} → {sum(num(a['volume']) for a, _ in pairs):,.0f}"
              f" | {sum(num(b['bid']) > 0 for _, b in pairs)} → {sum(num(a['bid']) > 0 for a, _ in pairs)}"
              f" | {sum(num(b['impliedVolatility']) >= IV_REAL for _, b in pairs)} → {sum(num(a['impliedVolatility']) >= IV_REAL for a, _ in pairs)}"
              f" | {sum(num(a['lastPrice']) == num(b['lastPrice']) for a, b in pairs)}")
    print(f"  합계: 겹친 {tot['n']}행 중 미결제약정이 같은 행 {tot['oi_same']} ({tot['oi_same'] / tot['n']:.0%})")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--label", required=True)
    ap.add_argument("--compare", default="", help="앞서 남긴 CSV — 같은 (종목·만기·쪽·행사가)의 값을 나란히")
    ap.add_argument("--expiry-from", default="", help="이 CSV 와 같은 만기를 조회(없으면 수집기와 같은 규칙으로 첫 만기)")
    a = ap.parse_args()
    src = a.expiry_from or a.compare
    expiries = {r["symbol"]: r["expiry"] for r in load(src)} if src else None
    stamp, rows = fetch(expiries)
    et = dt.datetime.now(dt.timezone.utc) - dt.timedelta(hours=5)   # 겨울(EST) 기준 표시용 — 서머타임 기간에는 1시간 다르다
    print(f"조회 시각 {stamp} (미국 동부 겨울 시각 {et.strftime('%a %H:%M')}) · 종목 {len({r[1] for r in rows})}/{len(SYMS)} · 행 {len(rows)}")
    if not rows:
        print("❌ 받은 행이 없다")
        return 1
    OUT.mkdir(exist_ok=True)
    path = OUT / f"{stamp.replace(':', '').replace('-', '')}_{a.label}.csv"
    with open(path, "w", encoding="utf-8", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(COLS)
        w.writerows(rows)
    print(f"→ {path}")
    new_rows = [dict(zip(COLS, [str(v) for v in r])) for r in rows]
    summarize(new_rows, f"지금({a.label})")
    if a.compare:
        old_rows = load(a.compare)
        summarize(old_rows, f"앞({Path(a.compare).name})")
        compare(new_rows, old_rows, a.label, Path(a.compare).name)
    return 0


if __name__ == "__main__":
    sys.exit(main())

# -*- coding: utf-8 -*-
"""m00_fetch_check.py — 오늘 야후에서 18계열을 새로 받아 고정 판(us_macro_10y.db)과 일별 등락을 대조한다. 받은 값은 측정에 쓰지 않고 저장하지 않는다(조회만)."""
from concurrent.futures import ThreadPoolExecutor
import numpy as np
import pandas as pd
import yfinance as yf
import lib_data as L

T = L.ETFS + ["SPY", "HYG", "IEF", "^VIX", "^TNX"]
M = L.macro().rename(columns={"VIX": "^VIX", "TNX": "^TNX"})

def one(t):
    try:
        d = yf.Ticker(t).history(period="max", auto_adjust=False, timeout=20)
        if not len(d):
            return f"{t:5s} 빈 응답 — 미측정"
        s = pd.Series(d["Close" if t[0] == "^" else "Adj Close"].to_numpy(float), index=d.index.strftime("%Y%m%d"))
        a, b = M[t].dropna(), s.reindex(M[t].dropna().index)
        x = (a - b).abs() if t[0] == "^" else (a.pct_change(fill_method=None) - b.pct_change(fill_method=None)).abs() * 100
        return f"{t:5s} 새로 받은 {len(s)}행 {s.index[0]}~{s.index[-1]} · 고정 판과 겹침 {b.notna().sum()}/{len(a)} · 차이(ETF 일등락 %p, 지수 포인트) 최대 {np.nanmax(x):.4f} · 0.01 초과 {int((x > .01).sum())}일 {list(x[x > .01].index[:6])}"
    except Exception as e:
        return f"{t:5s} 실패 {type(e).__name__} {str(e)[:80]} — 미측정"

with ThreadPoolExecutor(4) as ex:
    r = list(ex.map(one, T))
print("\n".join(r))
(L.OUT / "fetch_check.txt").write_text("\n".join(r) + "\n", encoding="utf-8", newline="\n")

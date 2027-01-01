# -*- coding: utf-8 -*-
"""q01_fetch.py — 2023Q3 ~ 2026Q4 분기 색인 14개만 받는다(원문은 받지 않는다). 상한 14회 · 초당 2회 이하 · 받은 것은 다시 묻지 않는다.
앞 시제품이 이미 받은 3개(2024Q4 · 2026Q3 · 2026Q4)를 work/idx/ 에 두면 요청은 11회다. 사용: python q01_fetch.py"""
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.dont_write_bytecode = True
sys.path.insert(0, str(HERE.parent / "delisting_form25_probe_20270101"))
import form25 as F                        # noqa: E402
from sec_polite import Polite             # noqa: E402

QUARTERS = [(y, q) for y in range(2023, 2027) for q in range(1, 5) if (y, q) >= (2023, 3)]

if __name__ == "__main__":
    assert len(QUARTERS) == 14
    sec = Polite(HERE / "work", cap=14)
    for y, q in QUARTERS:
        p = sec.get(f"/Archives/edgar/full-index/{y}/QTR{q}/form.gz", f"idx/form_{y}Q{q}.gz")
        rows = F.read_index(p) if p else []
        print(f"{y}Q{q}", "없음" if not p else f"{p.stat().st_size / 1e6:.1f}MB · Form 25 {len({r['accn'] for r in rows if r['form'] in F.FORM25})} · Form 15 {len({r['accn'] for r in rows if r['form'] in F.FORM15})}")
    print("이 폴더의 요청", sec.used())

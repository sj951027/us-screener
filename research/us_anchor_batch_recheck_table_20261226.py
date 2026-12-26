# -*- coding: utf-8 -*-
"""
us_anchor_batch_recheck_table_20261226.py — us_anchor_batch_recheck_20261226.py 실행 결과를 발표값과 나란히 놓는다 (읽기 전용, DB 를 읽지 않는다)
=====================================================================================================================================
입력  <work-dir>/out/<scan>/<var>/stdout.txt (원 스크립트가 찍은 줄 그대로) · 발표값 = research/ 의 저장 CSV, 없는 것은 문서 표에서 옮긴 숫자(아래 TYPED).
출력  us_anchor_batch_recheck_rows_20261226.csv    전 항목: 발표 · ORIG · 판정 범위 · 참고 범위 + 상태 + 판정
      us_anchor_batch_recheck_pubcsv_20261226.csv  원 스캔이 남긴 앵커별 CSV 에서 앞 앵커만 뺀 평균(그때 자료 판 그대로)
상태·판정의 정의는 us_anchor_batch_recheck_20261226.py 머리말의 잠금 절을 따른다. 판정 기준·대조 항목은 C0801·G1101 결과를 보기 전에 정했다.
    python research/us_anchor_batch_recheck_table_20261226.py --work-dir <임시 폴더>
"""
import argparse
import re
import sys
from pathlib import Path

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
NUM = r"[+-]\s?\d+\.\d+"
BR = re.compile(r"\[\s*([+-]?\d+\.\d+)\s*,\s*([+-]?\d+\.\d+)\s*\]")
LEAD = re.compile(r"([+-]\d+\.\d+)(?:%p|%)?,?\s*(?:95%?\s*)?(?:CI)?\s*$")
HEAD = re.compile(r"^\s*(==|══|──|F[1-5]\.|D\. |A/B\.|\[\d|검정 |8-K 항목 그룹|희귀 항목|top50 제외 필터|\(참고\) 각 모델|top50 \+ 4번째|base 대비 짝차이)")


def parse(path):
    """줄마다 (절, 이름, 순번) → (평균, lo, hi, Bonf lo, Bonf hi, 별표)."""
    out, sec = {}, ""
    for line in path.read_text(encoding="utf-8").splitlines():
        br = list(BR.finditer(line))
        if HEAD.match(line):
            sec = line.strip()
        if not br:
            continue
        m0 = re.search(r"[+-]\s*\d+\.\d+", line)
        label = re.sub(r"\s+", " ", line[:m0.start()]).strip()
        label = re.sub(r"\s*(n=\s*\d+\s*)?(IC=|Δ=|Δtop50 h20 =|=)?\s*$", "", label).strip()
        label = re.sub(r"\s+\d+\.\d+%$", "", label)                       # 큰 승자 F1 의 P(그룹) 열
        rec, end = [], 0
        for b in br:
            gap = line[end:b.start()]
            lead = LEAD.search(re.sub(r"([+-])\s+(\d)", r"\1\2", gap))
            star = re.match(r"\s?(\*{1,2})", line[b.end():])
            star = star.group(1) if star else ""
            if lead:
                rec.append([float(lead.group(1)), float(b.group(1)), float(b.group(2)), np.nan, np.nan, star])
            elif rec:
                rec[-1][3:5] = [float(b.group(1)), float(b.group(2))]
                rec[-1][5] = max(rec[-1][5], star, key=len)
            end = b.end()
        for k, r in enumerate(rec):
            out.setdefault((sec, label, k), r)
    return out


def state(m, lo, hi, blo=np.nan, bhi=np.nan, star=""):
    if not np.isfinite(lo):
        return "?"
    if star and min(abs(lo), abs(hi)) == 0:                   # 0.00 으로 찍힌 경계는 원 스크립트가 반올림 전 값으로 붙인 별표를 따른다
        return ("B" if star == "**" else "") + ("+" if m > 0 else "−")
    s = "+" if lo > 0 else "−" if hi < 0 else "0"
    if s == "0":
        return s
    if np.isfinite(blo):
        return ("B" + s) if (blo > 0 or bhi < 0 or star == "**") else s      # 0.00 으로 찍힌 Bonferroni 경계도 별표를 따른다
    return ("B" + s) if star == "**" else s


# ── 발표값: 저장 CSV 에서 ──
def published():
    R = []

    def add(scan, sec, label, k, m, lo, hi, blo=np.nan, bhi=np.nan, unit="", judge="C0801", star=""):
        R.append(dict(scan=scan, sec=sec, label=label, k=k, unit=unit, judge=judge, pub=m, pub_lo=lo, pub_hi=hi, pub_blo=blo, pub_bhi=bhi, pub_star=star))
    rd = lambda f: pd.read_csv(HERE / f)
    for r in rd("us_scan2_frame1.csv").itertuples():
        add("scan2", "프레임1", r.factor, 0, r.meanIC, r.ci95_lo, r.ci95_hi, r.bonf_lo, r.bonf_hi, "IC")
    for r in rd("us_scan2_frame2.csv").itertuples():
        add("scan2", "프레임2", "+" + r.factor, 0, r.d_pp, r.ci_lo, r.ci_hi, unit="%p")
    for r in rd("us_h1_scan_frame.csv").itertuples():
        add("h1", "top50 내 h1", r.feat, 0, r.IC, r.lo95, r.hi95, r.loB, r.hiB, "IC")
    for r in rd("us_sec_scan_frame1.csv").itertuples():
        add("sec", "프레임1", r.factor, 0, r.meanIC, r.ci95_lo, r.ci95_hi, r.bonf_lo, r.bonf_hi, "IC")
    for r in rd("us_sec_scan_frame2.csv").itertuples():
        add("sec", "프레임2", "+" + r.factor, 0, r.d_pp, r.ci_lo, r.ci_hi, unit="%p")
    for r in rd("us_quality_scan_frame1.csv").itertuples():
        add("quality", "프레임1", r.factor, 0, r.meanIC, r.ci95_lo, r.ci95_hi, r.bonf_lo, r.bonf_hi, "IC")
    for r in rd("us_quality_scan_frame2.csv").itertuples():
        add("quality", "프레임2", "+" + r.factor, 0, r.d_pp, r.ci_lo, r.ci_hi, unit="%p")
    for r in rd("us_arch_scan_summary.csv").itertuples():
        add("arch", "아키텍처 스캔 결과", r.model, 0, r.excess, r.lo95, r.hi95, r.lob, r.hib, "%p")
    for r in rd("us_bigwin_f1.csv").itertuples():
        add("bigwin", "── " + r.target.split(":")[0], r.group, 0, r.delta, r.lo95, r.hi95, r.lob, r.hib, "%p")
    F2 = rd("us_bigwin_f2.csv")
    for r in F2.itertuples():
        add("bigwin", "F2.", r.factor + ("(+)" if r.sign > 0 else "(−)"), 0, r.ic, r.lo95, r.hi95, r.lob, r.hib, "IC")
        add("bigwin", "top50 + 4번째", "+" + r.factor, 0, r.d_top50, r.d_lo95, r.d_hi95, r.d_lob, r.d_hib, "%p")
    for r in rd("us_bigwin_f3.csv").itertuples():
        add("bigwin", "F3.", r.model, 0, r.excess, r.lo95, r.hi95, r.lob, r.hib, "%p")
        if np.isfinite(r.d_base):
            add("bigwin", "base 대비 짝차이", r.model, 0, r.d_base, r.d_lo95, r.d_hi95, r.d_lob, r.d_hib, "%p")
    for r in rd("us_bigwin_followup.csv").itertuples():
        add("bigwin", "A/B.", f"{r.model} − {r.control}", 0, r.d20, r.lo20, r.hi20, r.lob20, r.hib20, "%p")
        add("bigwin", "A/B.", f"{r.model} − {r.control}", 1, r.d60, r.lo60, r.hi60, unit="%p/60일")
    for r in rd("us_bigwin_followup_groups.csv").itertuples():
        add("bigwin", "D. ", r.group, 0, r.ex60, r.lo95, r.hi95, r.lob, r.hib, "%p/60일")
    for r in rd("us_event_scan_frame_20261128.csv").itertuples():
        k = 1 if "IC" in r.test else 100
        add("event", "검정 ", r.test, 0, r.mean * k, r.lo95 * k, r.hi95 * k, r.lo_bonf * k, r.hi_bonf * k, "IC" if k == 1 else "%p", "G1101")
    for r in rd("us_event_scan_followup_frame_20261128.csv").itertuples(index=False):
        for k, f in enumerate(("U", "F", "FS", "FSL")):
            v = [getattr(r, f"{f}_{c}") * 100 for c in ("mean", "lo95", "hi95", "lo_bonf", "hi_bonf")]
            add("event_fu", "8-K 항목 그룹", r.item, k, *v, unit="%p", judge="G1101")
    # ── 문서 표에서 옮긴 것(저장 CSV 가 없음): scan | 절 | 이름 | 순번 | 평균 lo hi | [Bonf lo hi] | 판정 범위
    for ln in TYPED.strip().splitlines():
        p = [x.strip() for x in ln.split("|")]
        v = [float(x) for x in p[4].split()]
        b = [float(x) for x in p[5].split()] if p[5] and p[5] not in ("*", "**") else [np.nan, np.nan]
        add(p[0], p[1], p[2], int(p[3]), *v, *b, unit=p[6], judge=p[7] if len(p) > 7 and p[7] else "C0801", star=p[5] if p[5] in ("*", "**") else "")
    return pd.DataFrame(R)


TYPED = """
scan2_fu|프레임3 교정|top50-EW초과(전체)|0|1.63 -0.37 3.46||%p
scan2_fu|vol_cv 안정재|(a) cv 4번째항|0|1.54 -0.01 3.03||%p
scan2_fu|vol_cv 안정재|(b) top50→cv하위25|0|1.86 -0.20 3.82||%p
scan2_fu|짝차이|(a)−base 평균|0|-0.090 -1.074 0.983||%p
scan2_fu|짝차이|(b)−base 평균|0|0.225 -0.541 1.016||%p
sec_fu|프레임3|mus50|0|1.32 -0.57 3.12|-0.99 3.52|%p
sec_fu|프레임3|val50|0|-0.24 -0.95 0.42||%p
sec_fu|프레임3|vm_inter|0|0.54 -0.05 1.15||%p
sec_fu|프레임3|vm_sum6|0|0.50 -0.09 1.10||%p
sec_fu|프레임3|vq_srt|0|-0.08 -0.70 0.55||%p
sue|프레임1:|sue|0|0.0136 0.0003 0.0274|-0.0047 0.0325|IC
sue|프레임1b|Q10−Q1|0|0.61 0.06 1.18||%p
sue|프레임2|+sue|0|0.501 -0.240 1.238||%p
nsi|프레임1:|nsi12|0|-0.0106 -0.0283 0.0078||IC
nsi|프레임1b|Q1−Q10|0|-1.14 -2.60 0.21||%p
nsi|프레임1c|주식수 감소(자사주 순매입, nsi<0)|0|0.06 -0.34 0.46||%p
nsi|프레임1c|주식수 감소 ≥5%|0|-0.22 -0.70 0.25||%p
nsi|프레임1c|발행 >10%|0|0.00 -1.02 1.11||%p
nsi|프레임2|+(−nsi12) 4번째 항(순위)|0|-0.66 -1.83 0.52||%p
nsi|프레임2|발행 상위 십분위(Q10) 제외|0|0.08 -0.20 0.35||%p
nsi|프레임2|발행 >10% 제외|0|0.12 -0.16 0.42||%p
orth|프레임1:|ins_all_nbuy|0|0.0092 -0.0010 0.0198||IC
orth|프레임1:|ins_od_nbuy|0|0.0086 -0.0005 0.0181||IC
orth|프레임1:|ins_od_npr|0|0.0010 -0.0139 0.0164||IC
orth|프레임1:|ins_od_buyusd|0|-0.0188 -0.0436 0.0075||IC
orth|프레임1:|earn_pred|0|0.0027 -0.0094 0.0154||IC
orth|프레임1:|mcap|0|0.0407 0.0078 0.0729|-0.0039 0.0843|IC
orth|프레임1b|임원/이사 매수 ≥1명 (90d)|0|0.33 -0.01 0.68||%p
orth|프레임1b|임원/이사 매수 ≥2명 = 클러스터 (90d)|0|0.74 0.08 1.42|-0.13 1.64|%p
orth|프레임1b|임원/이사 매수 ≥3명 (90d)|0|0.87 -0.05 1.89||%p
orth|프레임1b|클러스터 & 순매수비>0.5|0|1.02 0.27 1.79|0.03 2.11|%p
orth|프레임1b|대조: 비임원(10%주주 등)만 ≥2명 매수|0|0.09 -0.70 0.86||%p
orth|프레임1b|예상 실적발표 h20 창 내 (전년동창 규칙)|0|0.17 -0.23 0.53||%p
orth|프레임1b|예상 실적발표 없음|0|-0.05 -0.28 0.18||%p
orth|프레임2|+임원/이사 매수자수 4번째 항(순위)|0|-0.160 -0.514 0.198||%p
orth|프레임2|+임원/이사 순매수비 4번째 항|0|-0.192 -0.605 0.201||%p
orth|프레임2|+클러스터 매수(≥2명) 이진 가산 +1|0|-0.337 -0.798 0.127||%p
orth|프레임2|임원/이사 순매도(npr<−0.5) 종목 제외|0|-0.937 -1.886 -0.062|*|%p
orth|프레임2|예상 발표 h20 내 종목 제외|0|-0.460 -1.034 0.079||%p
orth|프레임2|+예상 발표 h20 내 이진 가산 +1|0|-0.317 -1.077 0.529||%p
orth|프레임2|size_amt → 실시총(log mcap) 교체|0|-0.250 -1.043 0.575||%p
orth|맥락|base top50 초과|0|1.33 -0.49 3.04||%p
orth_re|프레임1:|ins_all_nbuy|0|0.0101 0.0006 0.0202|*|IC
orth_re|프레임1:|ins_od_nbuy|0|0.0101 -0.0000 0.0212||IC
orth_re|프레임1:|ins_od_npr|0|0.0012 -0.0123 0.0147||IC
orth_re|프레임1:|mcap|0|0.0415 0.0108 0.0730|*|IC
orth_re|프레임1b|임원/이사 매수 ≥1명 (90d)|0|0.36 0.08 0.66|-0.01 0.77|%p
orth_re|프레임1b|임원/이사 매수 ≥2명 = 클러스터 (90d)|0|0.46 -0.03 0.96|-0.19 1.12|%p
orth_re|프레임1b|임원/이사 매수 ≥3명 (90d)|0|0.70 0.01 1.45|-0.24 1.68|%p
orth_re|프레임1b|클러스터 & 순매수비>0.5|0|0.56 0.01 1.11|-0.20 1.33|%p
orth_re|프레임1b|대조: 비임원(10%주주 등)만 ≥2명 매수|0|1.71 0.09 3.46|-0.38 4.09|%p
orth_re|프레임1b|예상 실적발표 h20 창 내 (전년동창 규칙)|0|0.17 -0.20 0.54||%p
orth_re|프레임2|+임원/이사 매수자수 4번째 항(순위)|0|0.068 -0.405 0.549||%p
orth_re|프레임2|+임원/이사 순매수비 4번째 항|0|-0.313 -0.807 0.165||%p
orth_re|프레임2|+클러스터 매수(≥2명) 이진 가산 +1|0|-0.737 -1.566 0.011||%p
orth_re|프레임2|임원/이사 순매도(npr<−0.5) 종목 제외|0|-1.356 -2.522 -0.265|*|%p
orth_re|프레임2|예상 발표 h20 내 종목 제외|0|-0.487 -1.157 0.097||%p
orth_re|프레임2|size_amt → 실시총(log mcap) 교체|0|-0.253 -1.076 0.600||%p
orth_re|맥락|base top50 초과|0|0.95 -0.96 2.70||%p
orth_re|프레임E|2024:|0|1.17 0.14 2.14||%p
orth_re|프레임E|2025:|0|0.17 -0.42 0.72||%p
orth_re|프레임E|2026:|0|-0.01 -0.82 0.84||%p
orth_fu|S1.|win=30d ≥2명 npr>0.0|0|0.89 -0.03 1.77||%p
orth_fu|S1.|win=60d ≥2명 npr>0.0|0|1.14 0.29 2.01||%p
orth_fu|S1.|win=90d ≥2명 npr>0.0|0|1.07 0.35 1.81||%p
orth_fu|S1.|win=180d ≥2명 npr>0.0|0|0.72 0.24 1.21||%p
orth_fu|S1.|win=90d ≥2명 npr>0 · 루틴 매수 제외|0|1.18 0.38 2.06||%p
orth_fu|S2.|h=40|0|1.72 0.61 2.85||%p
orth_fu|S3.|hi 半 − 같은 半 EW:|0|0.37 -0.45 1.14||%p
orth_fu|S3.|lo 半 − 같은 半 EW:|0|1.55 0.58 2.57||%p
orth_fu|S4.|클러스터 중 mus 상위 30|0|0.98 0.30 1.69||%p
orth_fu|S5.|2024:|0|1.71 -0.04 3.42||%p
orth_fu|S5.|2025:|0|0.49 -0.27 1.19||%p
orth_fu|S5.|2026:|0|1.38 0.46 2.51||%p
orth_fu|S6.|비임원 클러스터:|0|0.10 -0.53 0.71||%p
orth_fu|V.|median|0|0.66 0.16 1.13||%p
orth_fu|V.|clip±50%|0|0.95 0.34 1.59||%p
orth_fu|V.|최대1종목 제외|0|0.04 -0.58 0.65||%p
arch|base 대비 짝차이|base top10|0|1.59 0.19 3.08||%p
arch|base 대비 짝차이|indmom(상위업종 내 base)|0|0.91 0.20 1.67||%p
arch|base 대비 짝차이|emom(sue+mom+up)|0|-0.11 -1.05 0.82||%p
arch|base 대비 짝차이|resmom(잔차mom+up+size)|0|-0.33 -0.78 0.08||%p
arch|base 대비 짝차이|insclu(임원클러스터 EW)|0|-0.94 -2.64 0.86||%p
arch|base 대비 짝차이|insclu∩>200MA|0|-0.80 -2.50 0.90||%p
arch_fu|indmom 민감도|q=0.8 min=10|1|0.91 0.21 1.68|-0.10 2.02|%p
arch_fu|indmom 민감도|q=0.7 min=10|1|nan -0.03 1.30|-0.28 1.63|%p
arch_fu|indmom 민감도|q=0.9 min=10|1|nan 0.21 1.63|-0.06 1.99|%p
arch_fu|indmom 민감도|q=0.8 min=5|1|nan -0.00 1.09|-0.26 1.36|%p
arch_fu|indmom 민감도|q=0.8 min=20|1|nan 0.29 2.30|-0.01 2.86|%p
arch_fu|indmom 민감도|q=0.8 min=10 top10|1|nan 0.32 3.11|-0.24 3.76|%p
sv0911|프레임1:|svr5|0|-0.0095 -0.0267 0.0092|-0.0316 0.0165|IC|G1101
sv0911|프레임1:|svr20|0|-0.0093 -0.0286 0.0115|-0.0350 0.0184|IC|G1101
sv0911|프레임1:|dsvr|0|-0.0019 -0.0077 0.0040|-0.0097 0.0062|IC|G1101
sv0911|프레임2|+저svr5 4번째 항(순위)|0|0.204 -0.658 1.113|-0.952 1.519|%p
sv0911|프레임2|+저Δsvr 4번째 항(순위)|0|0.282 -0.265 0.903|-0.414 1.116|%p
sv0911|프레임2|svr5 상위 10% 제외|0|0.021 -0.124 0.156|-0.183 0.199|%p
sv0911|맥락|base top50 초과|0|-0.12 -1.93 1.48||%p
sv0916|프레임1:|svr5|0|0.0030 -0.0129 0.0189|-0.0181 0.0257|IC|G1101
sv0916|프레임1:|svr20|0|0.0043 -0.0126 0.0210|-0.0180 0.0268|IC|G1101
sv0916|프레임1:|dsvr|0|-0.0002 -0.0044 0.0040|-0.0056 0.0055|IC|G1101
sv0916|프레임2|+저svr5 4번째 항(순위)|0|-0.063 -0.694 0.532|-0.921 0.733|%p
sv0916|프레임2|+저Δsvr 4번째 항(순위)|0|-0.233 -0.952 0.466|-1.193 0.679|%p
sv0916|프레임2|svr5 상위 10% 제외|0|0.026 -0.083 0.135|-0.116 0.174|%p
sv0916|맥락|base top50 초과|0|0.81 -1.05 2.55|-1.70 3.18|%p
arch_fu|indmom 민감도|q=0.8 min=10 nosize|1|nan -0.39 1.58||%p
scan2_fu|프레임3 교정|SPX<=200MA|0|3.32 1.34 5.44||%p
orth_fu|V.|mean|0|1.07 0.34 1.83||%p
bigwin|F4.|VIX 상위 1/3|0|2.18 0.31 4.60||%p
bigwin|F4.|시장폭 상위 1/3|0|3.11 1.66 4.52||%p
bigwin|F4.|시장폭 중위 1/3|0|-1.09 -5.12 2.97||%p
bigwin|F4.|SPX > 200MA|0|1.08 -0.86 2.92||%p
bigwin|F4.|SPX ≤ 200MA|0|3.37 0.51 6.48||%p
event_fu|희귀 항목|3.01|0|-10.61 -13.55 -7.25|**|%p|G1101
event_fu|희귀 항목|3.03|0|-7.60 -9.36 -5.80|**|%p|G1101
event_fu|희귀 항목|4.01|0|-2.67 -4.79 -0.37|*|%p|G1101
event_fu|희귀 항목|2.01|0|-2.05 -2.79 -1.21|**|%p|G1101
event_fu|희귀 항목|1.02|0|-1.46 -2.22 -0.71|**|%p|G1101
event_fu|top50 제외 필터|Δ(필터 − 기본) h20|0|-0.07 -0.32 0.17||%p
event_fu|top50 제외 필터|top50 안에서 해당 종목 − 나머지|0|0.44 -1.42 2.36||%p
event_rv|[4a]|Δ|0|0.017 -0.148 0.185||%p
event_rv|[3]|등급 상향|0|0.05 -0.30 0.38||%p|G1101
event_rv|[3]|등급 하향|0|-0.04 -0.46 0.39||%p|G1101
event_rv|[3]|목표가 상향|0|-0.20 -0.59 0.14||%p|G1101
event_rv|[3]|목표가 하향|0|-0.17 -0.57 0.25||%p|G1101
event_rv|[3]|신규 커버|0|0.01 -0.53 0.54||%p|G1101
event_rv|[3]|상향 − 하향|0|0.09 -0.39 0.54||%p|G1101
"""
SHOW = ["ORIG", "C0801", "C0715", "G1101", "C0801n"]


def find(P, sec, label, k):
    """발표 항목에 해당하는 줄. 이름이 정확히 같은 것을 먼저, 없으면 그 이름으로 시작하는 것."""
    norm = lambda s: re.sub(r"\s+", "", s)
    here = [x for x in P if re.sub(r"^[═=─\s]+", "", x[0]).startswith(re.sub(r"^[═=─\s]+", "", sec)) and x[2] == k]
    c = [x for x in here if norm(x[1]) == norm(label)]
    if len(c) > 1:
        raise SystemExit(f"같은 이름이 둘 이상: {sec} / {label}")
    c = c or [x for x in here if norm(x[1]).startswith(norm(label))]
    return P[c[0]] if c else None


def verdict(p, o, j):
    if "?" in (o, j):
        return "값 없음"
    if p == o == j:
        return "유지"
    if p == o:
        return "앵커로 바뀜"
    if o == j:
        return "자료 판 차이"
    return "둘 다"


# ── 그때 저장된 앵커별 CSV 에서 앞 앵커만 뺀 평균 ──
def pubcsv(rng):
    J = []

    def bb(x, block, n=10_000):
        x = np.asarray(x, float)
        x = x[np.isfinite(x)]
        if len(x) < 8:
            return np.nan, np.nan, np.nan, len(x)
        nb = int(np.ceil(len(x) / block))
        st = rng.integers(0, len(x), (n, nb))
        s = ((st[:, :, None] + np.arange(block)) % len(x)).reshape(n, -1)[:, :len(x)]
        m = x[s].mean(1)
        return x.mean(), np.quantile(m, .025), np.quantile(m, .975), len(x)

    def go(scan, name, d, x, cuts, scale=1.0):
        d = d.astype(str)
        for lab, sel in [("전체", d >= "0")] + [(f"≥{c}", d >= c) for c in cuts] + [(f"앞 구간 <{cuts[0]}", d < cuts[0])]:
            m, lo, hi, n = bb(x[sel] * scale, 4)
            J.append(dict(scan=scan, item=name, range=lab, mean=m, lo95=lo, hi95=hi, n=n))
    C = ("20240801", "20240715")
    G = ("20231101", "20240801")
    f = pd.read_csv(HERE / "us_sec_scan_frame3.csv")
    for c in ("mus50", "val50", "vm_inter", "vm_sum6", "vq_srt"):
        go("sec_fu", c + " − EW", f["date"], f[c] - f["ew"], C)
    f = pd.read_csv(HERE / "us_sue_scan_frame.csv")
    go("sue", "IC", f["anchor"], f["ic"], C)
    go("sue", "Q10−Q1", f["anchor"], f["q10_q1_pp"], C)
    f = pd.read_csv(HERE / "us_nsi_scan_frame.csv")
    go("nsi", "IC", f["anchor"], f["ic"], C)
    go("nsi", "Q1−Q10", f["anchor"], f["q1_q10"], C)
    for scan, fn in (("orth", "us_orth_scan_frame.csv"), ("orth_re", "us_orth_rerun_frame_20260911.csv")):
        f = pd.read_csv(HERE / fn)
        for c in [c for c in f.columns if c not in ("anchor", "spx_above_200", "vix")]:
            go(scan, c, f["anchor"], f[c], C)
    f = pd.read_csv(HERE / "us_arch_scan_frame.csv")
    b = "base(mus_v0 top50)"
    for c in [c for c in f.columns if c not in ("anchor", "uni", "spx")]:
        go("arch", c + " − EW", f["anchor"], f[c] - f["uni"], C, 100)
        if c != b:
            go("arch", c + " − base", f["anchor"], f[c] - f[b], C, 100)
    for scan, fn in (("sv0911", "us_shortvol_scan_frame.csv"), ("sv0916", "us_shortvol_rerun_frame_20260916.csv")):
        f = pd.read_csv(HERE / fn)
        for c in ("svr5", "svr20", "dsvr"):
            go(scan, c, f["anchor"], f[c], G)
        for c in ("base_excess", "d_svr5_tilt", "d_dsvr_tilt", "d_svr5_excl"):
            go(scan, c, f["anchor"], f[c], C)
    f = pd.read_csv(HERE / "us_bigwin_f4_regime.csv")
    go("bigwin", "base top50 − EW (20일)", f["t8"], f["base"] - f["uni"], C, 100)
    f = pd.read_csv(HERE / "us_event_scan_anchors_20261128.csv", index_col=0)
    for c in f.columns:
        go("event", c, f.index.to_series().astype(str), pd.Series(f[c].to_numpy(), index=f.index), G, 1 if "IC" in c else 100)
    f = pd.read_csv(HERE / "us_event_scan_followup_top50_20261128.csv", encoding="utf-8-sig")
    go("event_fu", "top50 필터(3.02·5.03·1.01) Δ", f["t"], f["filt"] - f["base"], C, 100)
    return pd.DataFrame(J)


def main():
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser()
    ap.add_argument("--work-dir", required=True)
    W = Path(ap.parse_args().work_dir) / "out"
    P = published()
    logs = {(s, v): parse(W / s / v / "stdout.txt") for s in P["scan"].unique() for v in SHOW if (W / s / v / "stdout.txt").exists()}
    rows = []
    for r in P.to_dict("records"):
        rec = dict(r)
        rec["st_pub"] = state(r["pub"], r["pub_lo"], r["pub_hi"], r["pub_blo"], r["pub_bhi"], r["pub_star"])
        has_b = np.isfinite(r["pub_blo"]) or r["pub_star"] == "**"
        for v in SHOW:
            x = find(logs[(r["scan"], v)], r["sec"], r["label"], r["k"]) if (r["scan"], v) in logs else None
            m = x or [np.nan] * 5 + [""]
            rec.update({v: m[0], v + "_lo": m[1], v + "_hi": m[2], v + "_blo": m[3], v + "_bhi": m[4]})
            st = state(*m[:5], m[5]) if x else "?"
            rec["st_" + v] = st
        # 발표값에 Bonferroni 가 안 적힌 항목은 95% 상태끼리만 견준다
        strip = (lambda s: s) if has_b else (lambda s: s.replace("B", ""))
        p, o, j = strip(rec["st_pub"]), strip(rec["st_ORIG"]), strip(rec["st_" + r["judge"]])
        rec["verdict"] = verdict(p, o, j)
        rec["back_to_pub"] = bool(p == j and p != o)              # '둘 다' 가운데 정정 범위가 발표 상태로 돌아온 것
        a, b = rec["ORIG"], rec[r["judge"]]
        rec["sign_flip"] = bool(np.isfinite(a) and np.isfinite(b) and a * b < 0)
        rows.append(rec)
    T = pd.DataFrame(rows)
    T.to_csv(HERE / "us_anchor_batch_recheck_rows_20261226.csv", index=False, encoding="utf-8-sig", float_format="%.5f")
    J = pubcsv(np.random.default_rng(20261226))
    J.to_csv(HERE / "us_anchor_batch_recheck_pubcsv_20261226.csv", index=False, encoding="utf-8-sig", float_format="%.5f")

    miss = T[T["verdict"] == "값 없음"]
    print(f"항목 {len(T)} · 값 없음 {len(miss)}")
    if len(miss):
        print(miss[["scan", "sec", "label", "k", "judge", "ORIG"]].to_string())
    print("\n[스캔별 판정 수]")
    print(pd.crosstab(T["scan"], T["verdict"]).to_string())
    print("\n[상태가 바뀐 항목]")
    f = lambda r, v: f"{r[v]:+.4g} [{r[v + '_lo']:+.4g},{r[v + '_hi']:+.4g}] {r['st_' + v]}"
    for _, r in T[~T["verdict"].isin(["유지", "값 없음"])].iterrows():
        print(f"{r.scan:9s}{r['sec'][:12]:14s}{r.label[:42]:44s}k{r.k} | 발표 {r.pub:+.4g} [{r.pub_lo:+.4g},{r.pub_hi:+.4g}] {r.st_pub} | ORIG {f(r, 'ORIG')} | {r.judge} {f(r, r.judge)} | {r.verdict}")


if __name__ == "__main__":
    main()

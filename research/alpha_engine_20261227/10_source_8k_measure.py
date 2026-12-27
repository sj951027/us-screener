# -*- coding: utf-8 -*-
"""10_source_8k_measure.py — 8-K 수집 현실성 평가용 실측(조회 전용, DB 무수정).

사용:
  python 10_source_8k_measure.py <us_fundamentals.db> <us_ohlcv.db> [submissions_json_dir]

- DB 는 Release tar(us-data.tar.gz)에서 푼 사본을 읽기 전용(mode=ro)으로 연다.
- 유니버스 = us_ohlcv.db score_daily 의 us_mus_v0 최신 날짜 종목(운영 가드 통과 목록).
  현재 시점 목록이다 — 건수 어림용이지 과거 구간 검증용이 아니다(생존편향).
- 창: filed 2025-12-01 ~ 2026-11-30 (12개월), form 8-K + 8-K/A.
- accepted 는 UTC(끝에 Z). 미국 동부 시각 환산은 서머타임 규칙(3월 둘째 일요일 ~ 11월 첫 일요일)을 직접 계산.
- 세 번째 인자(선택): data.sec.gov/submissions/CIK##########.json 을 받아 둔 폴더 → size(제출 전체 바이트) 요약.
"""
import collections as C
import datetime as dt
import glob
import json
import os
import sqlite3
import statistics as st
import sys

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

D0, D1 = "2025-12-01", "2026-11-30"


def ro(p):
    return sqlite3.connect("file:" + p.replace("\\", "/") + "?mode=ro", uri=True)


def et(s):
    d = dt.datetime.strptime(s[:19], "%Y-%m-%dT%H:%M:%S")
    y = d.year
    m = dt.datetime(y, 3, 8)
    m += dt.timedelta(days=(6 - m.weekday()) % 7)
    m = m.replace(hour=7)
    n = dt.datetime(y, 11, 1)
    n += dt.timedelta(days=(6 - n.weekday()) % 7)
    n = n.replace(hour=6)
    return d - dt.timedelta(hours=4 if m <= d < n else 5)


def bucket(acc):
    t = et(acc)
    hm = t.hour * 60 + t.minute
    if hm < 570:
        return "1 장전(<09:30)"
    if hm < 960:
        return "2 장중(09:30~16:00)"
    if hm <= 1050:
        return "3 장후(16:00~17:30)"
    return "4 늦은 저녁(>17:30)"


def items_of(s):
    return {x.strip() for x in (s or "").split(",") if x.strip()}


def qs(v, p):
    v = sorted(v)
    return v[int(p * (len(v) - 1))]


def main():
    f, o = ro(sys.argv[1]), ro(sys.argv[2])
    print("== 1. 보유 현황(earnings_events) ==")
    print("meta:", f.execute("select * from xbrl_meta where key like 'earnings%'").fetchall())
    for r in f.execute("select form,count(*),min(filed),max(filed),sum(accepted=''),sum(items='') "
                       "from earnings_events group by form"):
        print("  form=%s n=%d filed %s~%s accepted빈값=%d items빈값=%d" % r)
    print("max(accepted):", f.execute("select max(accepted) from earnings_events").fetchone()[0])

    md = o.execute("select max(date) from score_daily where model='us_mus_v0'").fetchone()[0]
    uni = {r[0] for r in o.execute("select symbol from score_daily where model='us_mus_v0' and date=?", (md,))}
    c2t, t2c = C.defaultdict(set), C.defaultdict(set)
    for c, t in f.execute("select cik,ticker from cik_ticker"):
        c2t[c].add(t)
        t2c[t].add(c)
    ucik = {c for c, ts in c2t.items() if ts & uni}
    print("\n== 2. 유니버스·CIK 대응 ==")
    print("유니버스(score_daily us_mus_v0 %s) 종목 %d, cik 대응된 종목 %d, CIK %d" % (
        md, len(uni), len(uni & set(t2c)), len(ucik)))
    print("cik_ticker: CIK %d, 티커 %d, 티커 2개 이상인 CIK %d, CIK 2개 이상인 티커 %d" % (
        len(c2t), len(t2c), sum(len(v) > 1 for v in c2t.values()), sum(len(v) > 1 for v in t2c.values())))
    print("유니버스 안에서 티커 2개 이상이 걸리는 CIK %d" % sum(len(c2t[c] & uni) > 1 for c in ucik))

    ev_all = f.execute("select cik,form,filed,accepted,items from earnings_events "
                       "where form in ('8-K','8-K/A') and filed>=? and filed<=?", (D0, D1)).fetchall()
    for label, e in (("상장 CIK 전체(cik_ticker)", ev_all), ("유니버스", [r for r in ev_all if r[0] in ucik])):
        byd = C.Counter(r[2] for r in e)
        v = list(byd.values())
        nd = len(v)
        print("\n== 3. 하루 건수 — %s ==" % label)
        print("12개월 %d건, 접수일 %d일, 평균 %.1f 중앙 %d p10 %d p90 %d p99 %d 최대 %d · 200건 초과 %d일 · 300건 초과 %d일" % (
            len(e), nd, st.mean(v), qs(v, .5), qs(v, .1), qs(v, .9), qs(v, .99), max(v),
            sum(x > 200 for x in v), sum(x > 300 for x in v)))
        print("상위 6일:", sorted(byd.items(), key=lambda x: -x[1])[:6])
        print("월별:", sorted(C.Counter(r[2][:7] for r in e).items()))
        non = C.Counter(r[2] for r in e if "2.02" not in items_of(r[4]))
        vn = list(non.values())
        print("2.02 없는 8-K: 평균 %.1f 중앙 %d p90 %d 최대 %d /일" % (st.mean(vn), qs(vn, .5), qs(vn, .9), max(vn)))
        ucd = C.defaultdict(set)
        for r in e:
            ucd[r[2]].add(r[0])
        print("하루 고유 CIK 수 평균 %.1f 최대 %d" % (st.mean(len(x) for x in ucd.values()), max(len(x) for x in ucd.values())))
        print("8-K/A 비중 %.2f%%" % (100 * sum(r[1] == "8-K/A" for r in e) / len(e)))
        ic, combo, multi = C.Counter(), C.Counter(), 0
        for r in e:
            its = items_of(r[4])
            for x in its:
                ic[x] += 1
            sub = sorted(its - {"9.01"})
            multi += len(sub) >= 2
            combo[",".join(sub) or "(9.01만)"] += 1
        print("항목별 건수 · 비중 · 하루 평균:")
        for k in sorted(ic):
            print("   %s %6d %5.1f%% %6.1f/일" % (k, ic[k], 100 * ic[k] / len(e), ic[k] / nd))
        print("9.01 을 뺀 항목이 2개 이상 %.1f%%" % (100 * multi / len(e)))
        print("조합 상위:", [(k, n, "%.1f%%" % (100 * n / len(e))) for k, n in combo.most_common(12)])
        e2 = [r for r in e if "2.02" in items_of(r[4])]
        print("2.02 %d건 중 7.01 동반 %.1f%% · 9.01 외 다른 항목 동반 %.1f%%" % (
            len(e2), 100 * sum("7.01" in items_of(r[4]) for r in e2) / len(e2),
            100 * sum(len(items_of(r[4]) - {"2.02", "9.01"}) > 0 for r in e2) / len(e2)))
        print("접수 시각(미국 동부) 분포:")
        for name, sub in (("8-K 전체", e), ("2.02 포함", e2), ("2.02 없음", [r for r in e if "2.02" not in items_of(r[4])])):
            b = C.Counter(bucket(r[3]) for r in sub)
            mism = sum(et(r[3]).date().isoformat() != r[2] for r in sub)
            print("   %-9s n=%d %s · 접수일(동부)≠filed %.1f%%" % (
                name, len(sub), {k: "%.1f%%" % (100 * n / len(sub)) for k, n in sorted(b.items())}, 100 * mism / len(sub)))
        pc = list(C.Counter(r[0] for r in e).values())
        print("CIK 당 12개월 8-K 수: CIK %d, 중앙 %d, p90 %d, 최대 %d" % (len(pc), qs(pc, .5), qs(pc, .9), max(pc)))
        same = C.Counter((r[0], r[2]) for r in e if r[1] == "8-K")
        print("같은 CIK 가 같은 날 8-K 2건 이상: %d (CIK·일), 해당 문서 %d건" % (
            sum(n > 1 for n in same.values()), sum(n for n in same.values() if n > 1)))

    print("\n== 4. 시각 필드 확인 ==")
    for yr in ("2019", "2023", "2026"):
        h, mm = C.Counter(), C.Counter()
        for filed, acc in f.execute("select filed,accepted from earnings_events where form='8-K' and substr(filed,1,4)=?", (yr,)):
            t = et(acc)
            h[t.hour] += 1
            mm[t.hour] += t.date().isoformat() != filed
        tot = sum(h.values())
        print(yr, "n=%d 동부 시각별 %%:" % tot, " ".join("%d시:%.1f" % (k, 100 * h[k] / tot) for k in sorted(h) if h[k] / tot >= 0.005))
        print("     접수일≠filed 건수(동부 시각별):", {k: v for k, v in sorted(mm.items()) if v})

    print("\n== 5. 8-K 가 없는 유니버스 CIK · 6-K ==")
    has8 = {r[0] for r in f.execute("select distinct cik from earnings_events where form='8-K' and filed>=?", (D0,))}
    six = [r[0] for r in f.execute("select cik from earnings_events where form='6-K' and filed>=? and filed<=?", (D0, D1))]
    sixu = [c for c in six if c in ucik]
    no = ucik - has8
    print("유니버스 CIK %d 중 12개월 8-K 0건 %d (그중 6-K 제출 %d, 둘 다 없음 %d)" % (
        len(ucik), len(no), len(no & set(six)), len(no - set(six))))
    print("유니버스 6-K: %d건, CIK %d" % (len(sixu), len(set(sixu))))
    print("8-K/A 항목 상위:", f.execute("select items,count(*) from earnings_events where form='8-K/A' and filed>=? "
                                    "group by 1 order by 2 desc limit 8", (D0,)).fetchall())

    if len(sys.argv) > 3:
        print("\n== 6. 제출 전체 크기(size 필드, 바이트 — 본문+첨부+XBRL+그림 전부, 글자 수 아님) ==")
        G = C.defaultdict(list)
        for p in sorted(glob.glob(os.path.join(sys.argv[3], "sub*.json"))):
            d = json.load(open(p, encoding="utf-8"))
            r = d["filings"]["recent"]
            sz = []
            for i, fm in enumerate(r["form"]):
                if fm not in ("8-K", "8-K/A") or r["filingDate"][i] < "2025-01-01":
                    continue
                its = items_of(r["items"][i])
                core = its - {"9.01"}
                g = ("2.02 포함" if "2.02" in its else "5.02만" if core == {"5.02"} else "5.07만" if core == {"5.07"}
                     else "7.01/8.01(2.02 없음)" if its & {"7.01", "8.01"} else "1.01 포함" if "1.01" in its else "기타")
                G[g].append(r["size"][i])
                sz.append(r["size"][i])
            print("  %s %s %s: 8-K %d건 최소 %d 중앙 %d 최대 %d" % (
                d["name"], d["tickers"][:2], d.get("category"), len(sz), min(sz), int(st.median(sz)), max(sz)))
        alls = []
        for g, v in sorted(G.items()):
            alls += v
            print("  [%s] n=%d 최소 %d 중앙 %d p90 %d 최대 %d" % (g, len(v), min(v), int(st.median(v)), qs(v, .9), max(v)))
        print("  [전체] n=%d 중앙 %d 평균 %d p90 %d 최대 %d" % (len(alls), int(st.median(alls)), int(st.mean(alls)), qs(alls, .9), max(alls)))


if __name__ == "__main__":
    main()

"""정본 DB 로 되짚은 것 — 읽기 전용, 네트워크 0, 수익 계산 없음.
사용: python -I m01_db_checks.py <us-screener-data 폴더>   (정본 2026-12-26 판 기준 출력 = m01_db_checks.txt)
earnings_events 는 INSERT OR IGNORE 로만 늘고 행번호가 1 ~ 행수로 이어져 있어, 실행 로그의 누적 행수로 '어느 실행이 처음 넣은 행인가'를 가른다."""
import bisect, collections, datetime as dt, json, sqlite3, statistics, sys
from pathlib import Path
from zoneinfo import ZoneInfo
sys.stdout.reconfigure(encoding="utf-8")
D = Path(sys.argv[1]); ET = ZoneInfo("America/New_York")
f = sqlite3.connect(f"file:{(D/'us_fundamentals.db').as_posix()}?mode=ro", uri=True); o = sqlite3.connect(f"file:{(D/'us_ohlcv.db').as_posix()}?mode=ro", uri=True)
q = lambda s, *a: f.execute(s, a).fetchall()
print("행수 · 최소 · 최대 행번호:", q("SELECT COUNT(*),MIN(rowid),MAX(rowid) FROM earnings_events")[0])
RUNS = [("11-24", 713855), ("12-01", 715237), ("12-08", 716624), ("12-15", 718308), ("12-22", 720119)]     # 실행 로그의 '누적 N행'
LAST = {"12-01": "2026-11-30", "12-08": "2026-12-07", "12-15": "2026-12-14", "12-22": "2026-12-21"}         # 그 실행의 전날(ET)
print("\n[1] 묶음이 전날분까지 다 담았나 — 다음 주 실행이 새로 넣은 행 중 '앞 실행 전날까지의 접수일'인 것")
for (a, na), (b, nb) in zip(RUNS, RUNS[1:]):
    r = q("SELECT COUNT(*),MIN(filed),MAX(filed),MAX(accepted) FROM earnings_events WHERE rowid>? AND rowid<=?", na, nb)[0]
    line = f"  {b} 실행이 넣은 {r[0]:,}행 · 접수일 최대 {r[2]} · 접수 시각 최대 {r[3]}"
    if a in LAST:
        late = q("SELECT filed,cik FROM earnings_events WHERE rowid>? AND rowid<=? AND filed<=?", na, nb, LAST[a])
        known = [1 for _, c in late if q("SELECT 1 FROM earnings_events WHERE cik=? AND rowid<=? LIMIT 1", c, na)]
        line += f" | {a} 실행이 놓친 것 {len(late)}행(회사 {len({c for _, c in late})}곳) · 그중 이미 알던 회사 {len(known)}행 · 접수일 {LAST[a]} 인 것 {sum(x[0] == LAST[a] for x in late)}행"
    print(line)
print("\n[2] 17:30 ET 뒤 접수분은 다음 날 묶음에 있나 (12-08 실행은 동부 08:39, 12-15 실행은 03:30 에 받았다)")
for day, nb in (("2026-12-07", 716624), ("2026-12-14", 718308)):
    nx = (dt.date.fromisoformat(day) + dt.timedelta(days=1)).isoformat()
    r = q("SELECT rowid<=?, filed, form LIKE '8-K%' FROM earnings_events WHERE accepted>=? AND accepted<?", nb, day + "T22:30:00", nx + "T04:00:00")
    k = [x for x in r if x[2]]
    print(f"  {day}: 8-K {len(k)}건 중 없음 {sum(1 - x[0] for x in k)} · 전 양식 {len(r)}건 중 없음 {sum(1 - x[0] for x in r)} | 없던 것의 접수일 {sorted({x[1] for x in r if not x[0]})} · 있던 것의 접수일 {sorted({x[1] for x in r if x[0]})}")
et = lambda s: dt.datetime.fromisoformat(s.replace("Z", "+00:00")).astimezone(ET)
K = [(fl, et(a)) for fl, a in q("SELECT filed,accepted FROM earnings_events WHERE form IN ('8-K','8-K/A')")]
BAD = ("2026-09-24", "2026-10-23")
for name, d in (("전체", [x for x in K if "2025-12-01" <= x[0] <= "2026-11-30"]), (f"접수일 {BAD[0]} ~ {BAD[1]} 제외", [x for x in K if "2025-12-01" <= x[0] <= "2026-11-30" and not BAD[0] <= x[0] <= BAD[1]])):
    ev = [x for x in d if (x[1].hour, x[1].minute) >= (17, 30)]; nd = [x for x in d if x[0] > x[1].date().isoformat()]
    print(f"  8-K 12개월 {name} {len(d):,}행: 17:30 ET 뒤 {len(ev):,}({len(ev)/len(d):.1%}) · 접수일이 접수 날짜보다 뒤 {len(nd):,}({len(nd)/len(d):.1%}) · 그중 금요일 접수 {sum(x[1].weekday() == 4 for x in nd)}")
print("\n[2-1] 접수 시각이 밀려 저장된 구간 — 하루 8-K 50건 이상인데 동부 16시대가 10% 미만인 날(2019 ~)")
G = collections.defaultdict(list)
for fl, t in K: G[fl].append(t.hour == 16)
low = sorted((d, len(v), f"{sum(v)/len(v):.0%}") for d, v in G.items() if len(v) >= 50 and sum(v) < .10 * len(v))
print("  ", low, f"/ 50건 이상인 날 {sum(len(v) >= 50 for v in G.values()):,}일")
w = [et(a).hour for (a,) in q("SELECT accepted FROM earnings_events WHERE is_earnings=1 AND form='8-K' AND filed BETWEEN '2026-09-28' AND '2026-10-22'")]
print(f"   그 구간의 실적 8-K {len(w)}건 중 저장값이 동부 16 ~ 20시(= 4시간 밀렸다면 실제로는 12 ~ 16시라 첫 반응 세션이 바뀌는 것) {sum(16 <= h < 20 for h in w)}건")
td = [x for (x,) in o.execute("SELECT date FROM daily_ohlcv WHERE symbol='AAPL' AND date BETWEEN '20230713' AND '20261221' ORDER BY 1")]
fd = {x.replace("-", "") for (x,) in q("SELECT DISTINCT filed FROM earnings_events WHERE filed>='2023-07-01'")}
print("\n[3] 증시는 열렸는데 접수 0건인 날:", [t for t in td if t not in fd]); print("    증시는 쉬는데 접수가 있는 날:", sorted(x for x in fd if "20230713" <= x <= "20261221" and x not in set(td)))
fs = sorted(x for x in fd if x <= "20261221"); lag = collections.Counter()
for i, t in enumerate(td):
    last = fs[bisect.bisect_right(fs, t) - 1]; n = i - (bisect.bisect_right(td, last) - 1); lag[n] += 1
    if n >= 2: print(f"    거래일 {t} 에 접수 최신일 {last} — {n}거래일 뒤")
print(f"    멈춤 기준 대입({len(td)}거래일, 접수분이 그날 밤 다 들어온다고 가정): 밀린 거래일 수별 날수 {dict(sorted(lag.items()))}")
print("\n[3-1] 하루 건수 ÷ 직전 20영업일 중앙값 — 양식별 급감 알림(1/3 미만)이 과거에 몇 번 울렸을까")
F4 = {k: v for k, v in json.loads((Path(__file__).resolve().parent / "sec_counts/form4_daily.json").read_text()).items() if v}
K8 = {d: len(v) for d, v in G.items() if d >= "2024-01-01"}
for name, c in (("Form 4(검색 색인, 2025-12 ~ 2026-11)", F4), ("8-K(정본, 2024 ~)", K8)):
    k = sorted(c); r = sorted((c[k[i]] / statistics.median(c[x] for x in k[i - 20:i]), k[i], c[k[i]]) for i in range(20, len(k)))
    print(f"   {name}: {len(r)}일 중 1/3 미만 {sum(x[0] < 1/3 for x in r)}일 · 가장 낮은 날 {[(d, n, round(x, 2)) for x, d, n in r[:4]]}")
print("\n[3-2] Form 4 원문 받기의 시간 예산 — 하루 건수에 대입(응답이 그 속도를 허락한다고 가정)")
for rps in (5, 4, 3):
    left, days, mx, sec = 0, 0, 0, []
    for k in sorted(F4):
        left += F4[k]; done = min(left, rps * 600); left -= done; sec.append(done / rps); days += left > 0; mx = max(mx, left)
    print(f"   초당 {rps}회 · 예산 600초: 평균 {sum(sec)/len(sec):.0f}초 · 다음 날로 넘긴 날 {days}/{len(sec)} · 최대 {mx}건")
print("\n[4] insider_tx(P · S 가 있는 Form 4 계열) 공시 수")
for y in range(2022, 2026): print("  ", y, q("SELECT COUNT(DISTINCT accn),COUNT(*),SUM(code='P') FROM insider_tx WHERE filed BETWEEN ? AND ?", f"{y}-01-01", f"{y}-12-31")[0])
W = "filed BETWEEN '2025-10-01' AND '2026-09-30'"
v = sorted(n for _, n in q(f"SELECT filed,COUNT(DISTINCT accn) FROM insider_tx WHERE {W} GROUP BY 1"))
print(f"   12개월 {len(v)}일: 공시/일 평균 {sum(v)/len(v):.0f} · 중앙 {v[len(v)//2]} · 최대 {v[-1]} · 행 {q(f'SELECT COUNT(*) FROM insider_tx WHERE {W}')[0][0]:,}")
print("   매수(P)가 있는 공시:", q(f"SELECT COUNT(DISTINCT accn) FROM insider_tx WHERE {W} AND code='P'")[0][0], "/ 12개월")
a, b = q(f"SELECT COUNT(DISTINCT accn), COUNT(DISTINCT CASE WHEN issuer_cik IN (SELECT cik FROM cik_ticker) THEN accn END) FROM insider_tx WHERE {W}")[0]
print(f"   발행사 CIK 가 cik_ticker 에 있는 공시 {b:,}/{a:,} = {b/a:.1%} · 신고인 CIK 가 (발행사와 다른) 상장사인 공시", q(f"SELECT COUNT(DISTINCT accn) FROM insider_tx WHERE {W} AND owner_cik<>issuer_cik AND owner_cik IN (SELECT cik FROM cik_ticker)")[0][0])
print("\n[5] 양식별 12개월(2025-12 ~ 2026-11) 행 · 고유 접수번호:", q("SELECT form,COUNT(*),COUNT(DISTINCT accn) FROM earnings_events WHERE filed BETWEEN '2025-12-01' AND '2026-11-30' GROUP BY 1 ORDER BY 2 DESC"))
print("   한 접수번호가 여러 회사에 실린 8-K 계열(12개월): 접수번호 · 행", q("SELECT COUNT(*),SUM(k) FROM (SELECT COUNT(*) k FROM earnings_events WHERE form LIKE '8-K%' AND filed>='2025-12-01' GROUP BY accn HAVING k>1)")[0])
print("   신고인과 발행사가 모두 상장 매핑에 있고 서로 다른 P · S 공시(12개월)", q(f"SELECT COUNT(DISTINCT accn) FROM insider_tx WHERE {W} AND owner_cik<>issuer_cik AND owner_cik IN (SELECT cik FROM cik_ticker) AND issuer_cik IN (SELECT cik FROM cik_ticker)")[0][0])
print("   버크셔(CIK 1067983)의 P · S 공시, 전 기간: 신고인이고 발행사는 다른 회사", q("SELECT COUNT(DISTINCT accn) FROM insider_tx WHERE owner_cik=1067983 AND issuer_cik<>1067983")[0][0], "· 발행사", q("SELECT COUNT(DISTINCT accn) FROM insider_tx WHERE issuer_cik=1067983")[0][0])
print("\n[6] 종목코드 매핑의 묵은 행:", q("SELECT COUNT(*) FROM cik_ticker WHERE updated<(SELECT MAX(updated) FROM cik_ticker)")[0][0], "/", q("SELECT COUNT(*) FROM cik_ticker")[0][0], "· 옛 코드와 지금 코드가 섞인 회사", q("SELECT COUNT(*) FROM (SELECT cik FROM cik_ticker GROUP BY cik HAVING MIN(updated)<MAX(updated))")[0][0])

import sqlite3, sys
d = sys.argv[1]
def con(n): return sqlite3.connect(f"file:{d}/{n}?mode=ro", uri=True)
oh = con("us_ohlcv.db")
print([r[1] for r in oh.execute("pragma table_info(daily_ohlcv)")])
o = con("us_options.db")
print([r[1] for r in o.execute("pragma table_info(option_daily)")])
days = [r[0] for r in oh.execute("select date from daily_ohlcv group by date having count(*)>=300 order by date")]
a = con("us_analyst.db")
ss = set(r[0] for r in a.execute("select distinct date from eps_snapshot"))
td = [x for x in days if "20260928" <= x <= "20261223"]
print("trading days", len(td), "eps sessions", len(ss), "missing", [x for x in td if x not in ss])
# first session s (index in trading days or snapshot sessions) whose 40-snapshot-session window has no partial day
sl = sorted(ss); partial = {"20261013","20261113","20261117"}
miss = set(x for x in td if x not in ss)
for i in range(40, len(sl)):
    w = sl[i-40:i+1]
    tdw = [x for x in td if w[0] <= x <= w[-1]]
    if not (partial & set(w)) and not (miss & set(tdw)):
        print("first clean window ends", sl[i]); break
else:
    print("no clean 40-session window in data; windows containing partial/missing:", len(sl)-40)
ends = [sl[i] for i in range(40,len(sl)) if sl[i-40] not in partial and sl[i-20] not in partial and sl[i] not in partial]
print("endpoint-only clean:", len(ends), ends[:3])

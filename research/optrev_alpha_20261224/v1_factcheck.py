import sqlite3, sys, os
d = sys.argv[1]
def con(n): return sqlite3.connect(f"file:{d}/{n}?mode=ro", uri=True)
a = con("us_analyst.db")
ss = [r[0] for r in a.execute("select distinct date from eps_snapshot order by date")]
print("eps sessions", len(ss), ss[0], ss[-1], "idx40", ss[40], "idx39", ss[39], "idx41", ss[41])
print([r[1] for r in a.execute("pragma table_info(eps_snapshot)")])
print([r[1] for r in a.execute("pragma table_info(rating_changes)")])
print([r[1] for r in a.execute("pragma table_info(run_log)")])
print(a.execute("select date, started_utc from run_log order by date desc limit 6").fetchall())
o = con("us_options.db")
print([r[1] for r in o.execute("pragma table_info(option_term)")])
print(o.execute("select count(distinct date) from option_daily where date<'20261223'").fetchall())
for n in os.listdir(d):
    c = con(n)
    for t, in c.execute("select name from sqlite_master where type='table'"):
        if t in ("earnings_events","split_events","shortvol_files_done","short_volume_daily"):
            print(n, t, [r[1] for r in c.execute(f"pragma table_info({t})")])
oh = con("us_ohlcv.db")
days = [r[0] for r in oh.execute("select date from daily_ohlcv group by date having count(*)>=300 order by date")]
i0 = days.index("20240801"); seg = days[i0:]
anc = seg[::5]
print("days", len(seg), "anchors", len(anc), "<=0813", len([x for x in anc if x<="20260813"]), [x for x in anc if x<="20260813"][-1])
# f60 close for anchors: entry a+1, exit a+61
idx = {x:i for i,x in enumerate(days)}
closed = [x for x in anc if idx[x]+61 < len(days)]
print("f60 closed", len(closed), closed[-1])
# anchors (<=0813) whose exit date > 20260916
late = [x for x in anc if x<="20260813" and idx[x]+61 < len(days) and days[idx[x]+61] > "20260915"]
print("anchors<=0813 with exit after 0915:", len(late), late[0] if late else None)
late2 = [x for x in anc if x<="20260813" and days[idx[x]+60] > "20260915"]
print("same-day-entry exit after 0915:", len(late2))
# nonoverlap windows: every 12 anchors among 102
print("non-overlap 12-step among 102:", len([x for x in anc if x<="20260813"][::12]), "among 109:", len(closed[::12]))

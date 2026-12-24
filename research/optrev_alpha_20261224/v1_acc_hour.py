import sqlite3, sys, glob, os
d = sys.argv[1]
for p in glob.glob(os.path.join(d, "**", "*.db"), recursive=True) + glob.glob(os.path.join(d, "**", "*.sqlite*"), recursive=True):
    try:
        con = sqlite3.connect("file:" + p.replace("\\", "/") + "?mode=ro", uri=True)
        t = [r[0] for r in con.execute("select name from sqlite_master where type='table'")]
    except Exception as e:
        continue
    if "earnings_events" in t:
        print(p)
        for r in con.execute("select substr(accepted,12,2) h, count(*) from earnings_events where is_earnings=1 and form='8-K' and filed>='2026-01-01' group by h order by h"):
            print(r)
        print(con.execute("select accepted from earnings_events where is_earnings=1 order by filed desc limit 3").fetchall())
    for name in ("snapshot_log", "run_log"):
        if name in t:
            print(p, name, con.execute(f"select count(*), sum(started_utc is not null), min(case when started_utc is not null then date end) from {name}").fetchall())

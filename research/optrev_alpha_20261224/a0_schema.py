import sqlite3, sys, os
base = sys.argv[1]
for f in sorted(os.listdir(base)):
    if not f.endswith('.db'): continue
    p = base + '/' + f
    print('==', f, os.path.getsize(p)//1024//1024, 'MB')
    c = sqlite3.connect('file:' + p + '?mode=ro', uri=True)
    for (n, t) in c.execute("select name,type from sqlite_master where type in ('table','view') order by name"):
        cols = [r[1] + ':' + (r[2] or '') + ('*' if r[5] else '') for r in c.execute(f'pragma table_info("{n}")')]
        print(' ', t, n, '|', ', '.join(cols))
    for (n, tbl, sql) in c.execute("select name,tbl_name,sql from sqlite_master where type='index' and sql is not null"):
        print('  idx', n, tbl, sql.split('(')[-1])
    c.close()
try:
    import pandas, numpy; print('pandas', pandas.__version__, 'numpy', numpy.__version__)
except Exception as e: print('no pandas', e)

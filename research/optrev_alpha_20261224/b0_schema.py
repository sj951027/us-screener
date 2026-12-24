import sqlite3, sys, os
D = sys.argv[1]
try:
    import pandas, numpy; print('pandas', pandas.__version__, 'numpy', numpy.__version__)
except Exception as e: print('no pandas', e)
for f in sorted(os.listdir(D)):
    if not f.endswith('.db'): continue
    p = os.path.join(D, f).replace('\\','/')
    c = sqlite3.connect('file:%s?mode=ro' % p, uri=True)
    print('==', f, os.path.getsize(p)//1e6, 'MB')
    for (n, t) in c.execute("select name,type from sqlite_master where type in ('table','view')"):
        cols = [r[1] for r in c.execute('pragma table_info("%s")' % n)]
        print('  ', n, cols)
    for (n, s) in c.execute("select name,sql from sqlite_master where type='index'"):
        print('   idx', n, s)
    c.close()

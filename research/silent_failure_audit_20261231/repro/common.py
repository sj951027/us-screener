# 공통: 가짜 모듈 + 임시 US_DATA_DIR. 네트워크 0
import os,sys,tempfile,sqlite3,types,io,contextlib,datetime as dt,importlib
from pathlib import Path
REPO=__import__("pathlib").Path(__file__).resolve().parents[3].as_posix()
sys.path.insert(0,REPO); sys.dont_write_bytecode=True
sys.stdout.reconfigure(encoding="utf-8")
TMP=Path(tempfile.mkdtemp(prefix="audC_"))
os.environ["US_DATA_DIR"]=str(TMP); ENVF=TMP/"github_env"; ENVF.write_text("")
os.environ["GITHUB_ENV"]=str(ENVF); os.environ["RUNNER_TEMP"]=str(TMP)
import time; time.sleep=lambda *_:None
class Resp:
    def __init__(s,code=200,content=b"",js=None): s.status_code,s.content,s._j=code,content,js; s.text=content.decode("utf-8","replace")
    def json(s): return s._j
    def raise_for_status(s):
        if s.status_code>=400: raise OSError(f"HTTP {s.status_code}")
    def iter_content(s,chunk_size=0): yield s.content
    def __enter__(s): return s
    def __exit__(s,*a): pass
def fake_requests(fn):
    m=types.ModuleType("requests"); m.get=lambda u,**k: fn(u)
    m.Session=lambda: types.SimpleNamespace(get=lambda u,**k: fn(u)); sys.modules["requests"]=m
def run(mod,*argv,tail=99):
    sys.argv=["x",*argv]; b=io.StringIO(); code=0
    with contextlib.redirect_stdout(b):
        try: mod.main()
        except SystemExit as e: code=e.code
    print("\n".join("    | "+l for l in b.getvalue().splitlines()[-tail:])); print("    종료코드",code or 0,"· GITHUB_ENV =",repr(ENVF.read_text()))
def q(db,s,*a):
    c=sqlite3.connect(TMP/db); r=c.execute(s,a).fetchall(); c.close(); return r

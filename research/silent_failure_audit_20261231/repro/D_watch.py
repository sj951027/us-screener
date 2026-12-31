# 감시가 '실행이 있다'만 보는 것 재현 + 하루만 비면 다음 날 알림도 안 나는 것 (네트워크 0)
import sys, os, io, json, sqlite3, tempfile, contextlib, datetime as dt
from pathlib import Path
sys.path.insert(0, __import__("pathlib").Path(__file__).resolve().parents[3].as_posix())
import us_cron_watch as W, us_notify_test as N
os.environ.update(GITHUB_REPOSITORY="o/r", TELEGRAM_BOT_TOKEN="", TELEGRAM_CHAT_ID=""); os.environ.pop("GH_TOKEN", None)
def trial(name, now, runs):
    n = dt.datetime.fromisoformat(now).replace(tzinfo=dt.timezone.utc)
    class D(dt.datetime):
        @classmethod
        def now(cls, tz=None): return n
    W.dt.datetime = D
    W.urllib.request.urlopen = lambda *a, **k: io.BytesIO(json.dumps({"workflow_runs": runs}).encode())
    sys.argv = ["w"]; buf = io.StringIO()
    with contextlib.redirect_stdout(buf): rc = W.main()
    W.dt.datetime = REAL
    print(f"{name}\n   종료 코드 {rc} · {buf.getvalue().strip().splitlines()[-1]}")
REAL = dt.datetime
r = lambda st, co, t="2026-12-30T08:17:08Z", src="workflow_dispatch": dict(status=st, conclusion=co, created_at=t, run_started_at=t, event=src)
trial("대조: 실행 없음", "2026-12-30T10:52:00", [r("completed", "success", "2026-12-29T08:17:07Z")])
trial("startup_failure(워크플로 파일 오류 — 스텝이 하나도 안 돎)", "2026-12-30T10:52:00", [r("completed", "startup_failure")])
trial("대기 중 취소(뒤의 실행이 밀어냄 — 스텝이 하나도 안 돎)", "2026-12-30T10:52:00", [r("completed", "cancelled")])
trial("failure(러너 연결 끊김 등으로 알림 스텝까지 못 감)", "2026-12-30T10:52:00", [r("completed", "failure")])
trial("8시간 넘게 queued", "2026-12-30T16:59:00", [r("queued", None)])
# 그 다음 날: 12-29 세션 추정치만 비고 12-30 세션은 들어왔다 → 멈춤 규칙이 보나
d = Path(tempfile.mkdtemp()); N.DATA_DIR = d
c = sqlite3.connect(d / "us_analyst.db"); c.execute("CREATE TABLE eps_snapshot (date TEXT)")
c.executemany("INSERT INTO eps_snapshot VALUES (?)", [("20261228",), ("20261230",)]); c.commit(); c.close()
print("다음 날 멈춘 표 점검(추정치 20261229 만 빔) →", N.stale_tables(["20261224", "20261228", "20261229", "20261230"]))

# -*- coding: utf-8 -*-
"""us_page_data.py 0-diff — us_events.db 가 있을 때와 없을 때. 네트워크 0, 정본 사본에서만.
사용: python zero_diff.py run <이름> <코드 폴더> <정본 사본> <작업 폴더> [us_events.db]    한 갈래를 돌려 <작업>/<이름>.json 에 지문을 적는다
      python zero_diff.py compare <작업 폴더> <기준 이름> <이름…>
한 갈래: 최신 두 거래일의 점수 · 틸트 기록을 지운 사본에서 ① 평소 실행(최신일 적재 + 앞날 자동 보충) ② --repair 최신일 ③ --asof 앞날. 지워 두어야 계산과 적재가 실제로 일어난다."""
import hashlib, json, os, re, shutil, sqlite3, subprocess, sys, time
from pathlib import Path


def table_hashes(db):
    c = sqlite3.connect(f"file:{db.as_posix()}?mode=ro", uri=True)
    out = {}
    for (t, sql) in c.execute("SELECT name, sql FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY 1").fetchall():
        h, n = hashlib.sha256(sql.encode()), 0
        order = ",".join(str(i + 1) for i in range(len(c.execute(f"PRAGMA table_info('{t}')").fetchall())))
        for r in c.execute(f"SELECT * FROM '{t}'" + ("" if t == "daily_ohlcv" else f" ORDER BY {order}")):      # daily_ohlcv 는 이 스크립트가 쓰지 않는 표 — 저장 순서 그대로
            h.update(repr(r).encode()); n += 1
        out[t] = [n, h.hexdigest()]
    c.close()
    return out


def sha(p):
    return hashlib.file_digest(open(p, "rb"), "sha256").hexdigest()


def run(name, code, src, work, ledger=None):
    app, data = work / name / "app", work / name / "data"
    shutil.copytree(code, app)
    data.mkdir()
    for p in src.glob("*.db"):
        if p.name == "us_ohlcv.db":
            shutil.copy2(p, data / p.name)
        else:
            (data / p.name).hardlink_to(p)         # 읽기만 하는 DB — 해시로 확인한다
    if ledger:
        shutil.copy2(ledger, data / "us_events.db")
    c = sqlite3.connect(data / "us_ohlcv.db")
    days = [d for (d,) in c.execute("SELECT DISTINCT date FROM score_daily WHERE model='us_mus_v0' ORDER BY date DESC LIMIT 2")]
    orig = c.execute(f"SELECT * FROM score_daily WHERE date IN (?,?) ORDER BY model,date,symbol", days).fetchall()
    gone = c.execute("DELETE FROM score_daily WHERE date IN (?,?)", days).rowcount
    c.commit(); c.close()
    out_dir = app / "docs" / "data"
    for f in ("us_latest.csv", "us_tilt.csv", "us_history.json"):
        (out_dir / f).unlink()
    env = {k: v for k, v in os.environ.items() if k not in ("GITHUB_ACTIONS", "GITHUB_ENV", "US_SESSION_DATE")} | {"US_DATA_DIR": str(data), "PYTHONIOENCODING": "utf-8"}
    res = {"days": days, "deleted": gone, "steps": []}
    for args in ([], ["--repair", days[0]], ["--asof", days[1]]):
        t = time.time()
        r = subprocess.run([sys.executable, "us_page_data.py", *args], cwd=app, env=env, capture_output=True, text=True, encoding="utf-8")
        files = {f: (hashlib.sha256(re.sub(rb'"generated_utc":"[^"]*"', b'"generated_utc":"-"', (out_dir / f).read_bytes())).hexdigest(), (out_dir / f).stat().st_size) for f in sorted(p.name for p in out_dir.glob("*"))}
        res["steps"].append({"args": args, "rc": r.returncode, "stdout": r.stdout.replace(str(work / name), "<W>"), "stderr": r.stderr.replace(str(work / name), "<W>"), "files": files})
        print(f"{name} {args} rc={r.returncode} {time.time() - t:.0f}초", flush=True)
    res["tables"] = table_hashes(data / "us_ohlcv.db")
    c = sqlite3.connect(data / "us_ohlcv.db")
    res["same_as_release_scores"] = c.execute("SELECT * FROM score_daily WHERE date IN (?,?) ORDER BY model,date,symbol", days).fetchall() == orig
    res["scores_back"] = c.execute("SELECT COUNT(*) FROM score_daily WHERE date IN (?,?)", days).fetchone()[0]
    c.close()
    res["other_dbs"] = {p.name: sha(p) for p in sorted(data.glob("*.db")) if p.name not in ("us_ohlcv.db", "us_events.db")}
    res["ledger_same"] = (sha(data / "us_events.db") == sha(ledger)) if ledger else None
    (work / f"{name}.json").write_text(json.dumps(res, ensure_ascii=False), encoding="utf-8")


def compare(work, base, names):
    A = json.loads((work / f"{base}.json").read_text(encoding="utf-8"))
    print(f"기준 '{base}': 지우고 다시 만든 날 {A['days']} · 지운 점수 행 {A['deleted']:,} → 다시 적재 {A['scores_back']:,} · 러너가 만든 정본 점수와 {'같음' if A['same_as_release_scores'] else '다름'}")
    for s in A["steps"]:
        print("  단계", s["args"] or "평소 실행", "종료 코드", s["rc"], {f: v[1] for f, v in s["files"].items()}, "바이트")
    ok = all(s["rc"] == 0 for s in A["steps"])
    for n in names:
        B = json.loads((work / f"{n}.json").read_text(encoding="utf-8"))
        diffs = [f"단계 {a['args']} {k}" for a, b in zip(A["steps"], B["steps"]) for k in a if a[k] != b[k]]
        diffs += [f"표 {t}" for t in set(A["tables"]) | set(B["tables"]) if A["tables"].get(t) != B["tables"].get(t)]
        diffs += [k for k in ("days", "deleted", "scores_back", "same_as_release_scores", "other_dbs") if A[k] != B[k]]
        print(f"'{n}' ↔ '{base}': " + ("완전히 같음" if not diffs else "다름 " + str(diffs)) + f" · 표 {len(B['tables'])}개 · us_events.db 앞뒤 {'같음' if B['ledger_same'] else B['ledger_same']}")
        ok &= not diffs
    return ok


if __name__ == "__main__":
    a = sys.argv
    if a[1] == "run":
        run(a[2], Path(a[3]).resolve(), Path(a[4]).resolve(), Path(a[5]).resolve(), Path(a[6]).resolve() if len(a) > 6 else None)
    else:
        sys.exit(0 if compare(Path(a[2]), a[3], a[4:]) else 1)

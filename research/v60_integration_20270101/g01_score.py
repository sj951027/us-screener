# -*- coding: utf-8 -*-
"""g01_score.py — ATM 축소 장치를 넣기 전(커밋 c2dc844)과 넣은 뒤(02_atm_cut.diff)를 실제 424B5 271건으로 견준다. 네트워크 0.
원문은 커밋하지 않는다 → 원문이 있으면 다시 채점하고, 없으면 얼린 표(regression_271.csv)의 셈만 확인한다.
사용: python g01_score.py <texts.json(PR 26 의 b00_texts.py 가 만든 것)> <PR 26 의 labels_250.csv> [--save]     h01 이 만든 work/holdout.json 이 있으면 함께 잰다
묶음: T 유니버스 무작위 100 · L 원장 12-21~29 전부 28 · R 재생 32(이 셋이 PR 26 의 160건) · D 규칙 개발 60 · X 유니버스 밖 30 · N 원장 12-30~31 전부 9 · H 축소 · 종료 문구로 고른 어려운 것 12"""
import csv
import hashlib
import importlib.util
import json
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.dont_write_bytecode = True
sys.path[:0] = [str(ROOT)]
TABLE = HERE / "regression_271.csv"
NEW = {"atm_open", "common", "common_warrant", "warrant_ex", "mixed"}      # 회사가 새 주식을 판다(PR 26 의 정의 그대로)
SKIP = {"other", "convertible"}
BASE = "c2dc844"


def load(path, name):
    spec = importlib.util.spec_from_file_location(name, path)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def both():
    """→ (넣기 전 verdict, 넣은 뒤 verdict). 저장소 파일은 그대로 두고 임시 폴더에서만 적용한다."""
    old = subprocess.run(["git", "show", f"{BASE}:us_offer_docs.py"], cwd=ROOT, capture_output=True, check=True).stdout      # 적용한 뒤에도 다시 잴 수 있게 커밋에서 읽는다
    with tempfile.TemporaryDirectory() as d:
        (Path(d) / "us_offer_docs.py").write_bytes(old)
        before = load(Path(d) / "us_offer_docs.py", "offer_before")
        r = subprocess.run(["git", "apply", "--include=us_offer_docs.py", "-"], cwd=d, input=(HERE / "02_atm_cut.diff").read_bytes(), capture_output=True)
        assert r.returncode == 0, r.stderr.decode("utf-8", "replace")
        after = load(Path(d) / "us_offer_docs.py", "offer_after")
    return before.verdict, after.verdict


def show(v):
    return v["kind"] + ("" if v["sure"] else "?")


def rescore(texts, labels):
    T = {x["id"]: x for x in json.load(open(texts, encoding="utf-8"))}
    rows = [(g["set"], g["accn"], g["what"], T[g["id"]]["text"]) for g in csv.DictReader(open(labels, encoding="utf-8"))]
    extra = HERE / "work/holdout.json"
    if extra.is_file():
        lab = {r["accn"]: r["what"] for r in csv.DictReader(open(HERE / "labels_holdout21.csv", encoding="utf-8"))}
        rows += [(x["set"], x["accn"], lab[x["accn"]], x["text"]) for x in json.load(open(extra, encoding="utf-8"))]
    before, after = both()
    return [dict(set=s, accn=a, what=w, before=show(before(t[:5000])), after=show(after(t[:5000])), text_sha=hashlib.sha256(t[:5000].encode()).hexdigest()[:16]) for s, a, w, t in rows]


def tally(rows, key):
    """→ dict. watch = '보통주가 새로 늘어난다'고 확신한 것, alert = 텔레그램에 뜨는 것(확실한 채권만 빠진다)."""
    rows = [r for r in rows if r["what"] != "other"]
    watch = [r for r in rows if r[key] in ("atm", "common")]
    new = [r for r in rows if r["what"] in NEW]
    return dict(n=len(rows), watch=len(watch), watch_fp=sum(r["what"] not in NEW | SKIP for r in watch), cut_in_watch=sum(r["what"] == "atm_cut" for r in watch), cut=sum(r["what"] == "atm_cut" for r in rows),
                new=len(new), missed=sum(r[key] == "debt" for r in new), new_not_watch=sum(r[key] not in ("atm", "common") for r in new))


def main():
    args = [a for a in sys.argv[1:] if a != "--save"]
    rows = rescore(*args) if len(args) == 2 else list(csv.DictReader(open(TABLE, encoding="utf-8")))
    out = ["원문으로 다시 채점" if len(args) == 2 else "원문이 없어 얼린 표만 셈"]
    for name, sets in (("PR 26 의 160건(T+L+R) — 만들 때 봄", "TLR"), ("규칙 개발 · 유니버스 밖 90건(D+X)", "DX"), ("처음 보는 9건(N, 원장 12-30~31 전부)", "N"), ("어려운 것만 고른 12건(H)", "H")):
        z = [r for r in rows if r["set"] in sets]
        for key, tag in (("before", "전"), ("after", "후")):
            t = tally(z, key)
            out.append(f"{name} · {tag}: 확신(watch) {t['watch']} 중 오탐 {t['watch_fp']}(ATM 축소 {t['cut_in_watch']}/{t['cut']}) · 알림에서 놓친 새 주식 {t['missed']}/{t['new']} · 확신에 못 든 새 주식 {t['new_not_watch']}")
    out.append("판정이 바뀐 것: " + ", ".join(f"{r['set']} {r['accn']} {r['what']} {r['before']}→{r['after']}" for r in rows if r["before"] != r["after"]))
    print("\n".join(out))
    if "--save" in sys.argv:
        (HERE / "out/score.txt").write_text("\n".join(out) + "\n", encoding="utf-8", newline="\n")
        if len(args) == 2:
            with open(TABLE, "w", encoding="utf-8", newline="") as f:
                w = csv.DictWriter(f, list(rows[0]), lineterminator="\n")
                w.writeheader()
                w.writerows(rows)


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    main()

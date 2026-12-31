# -*- coding: utf-8 -*-
"""규칙을 만들 때도 채점할 때도 쓰지 않은 새 문서 60건으로 판정을 채점한다 — 네트워크 0. 사용: python m02_fresh60.py <p02 의 us_events.db> <p03 의 us_events.db> → out_fresh60.txt
정답 = labels_fresh60.csv: 판정을 보지 않은 Claude 하위 에이전트 두 벌이 앞 5,000자를 읽고 단 것. 규칙만의 판정과 의심 장치(doubts)를 거친 판정을 나란히 센다."""
import csv
import sqlite3
import sys

sys.dont_write_bytecode = True
import draft_424b5_stage2 as S            # noqa: E402
from common import wilson                  # noqa: E402

DIL = ("common", "atm")


def main():
    G, T, name = list(csv.DictReader(open(S.HERE / "labels_fresh60.csv", encoding="utf-8"))), {}, {}
    for p in sys.argv[1:3]:
        con = sqlite3.connect(p)
        T.update(con.execute("SELECT accession_no, content FROM event_text WHERE kind='raw_snippet'"))
        name.update(con.execute("SELECT accession_no, MIN(tickers) FROM event_ledger WHERE event_type='OFFER' GROUP BY 1"))
        con.close()
    with open(S.HERE / "out_fresh60.txt", "w", encoding="utf-8", newline="\n") as fh:
        def say(*a):
            print(*a)
            print(*a, file=fh)
        ci = lambda k, n: "%d/%d [%.0f, %.0f]" % (k, n, *(100 * x for x in wilson(k, n))) if n else "0/0"
        say(f"두 판독 일치 {sum(g['reader_a'] == g['reader_b'] for g in G)}/{len(G)}")
        for key, lab in (("real", "실제 원장 12-21 ~ 12-29 의 424B5 전부(대부분 유니버스 밖 소형주)"), ("replay", "재생 구간 상위 200 의 424B5(골든에 있던 4건 제외)")):
            z = [(g, g["reader_a"], S.R.classify(T[g["accn"]])[:2], S.verdict(T[g["accn"]])) for g in G if g["set"] == key]
            say(f"== {lab} n={len(z)}")
            say(f"   종류가 같음 {ci(sum(v['kind'] == a for _, a, _, v in z), len(z))}")
            for t, sure in (("규칙만", lambda r, v: r[1]), ("의심 장치까지", lambda r, v: v["sure"])):
                w = [(a, v["kind"]) for _, a, r, v in z if sure(r, v)]
                say(f"   {t}: 확신 {len(w)}건 · 확실한 증자·ATM 중 실제 증자·ATM {ci(sum(a in DIL for a, k in w if k in DIL), sum(k in DIL for _, k in w))} · 알림에서 빠지는 채권 중 실제 채권 {ci(sum(a == 'debt' for a, k in w if k == 'debt'), sum(k == 'debt' for _, k in w))}")
            for g, a, _, v in z:
                if v["kind"] != a:
                    say(f"      {name[g['accn']].split(',')[0]:6s} {g['accn']} 판독 {a} · 판정 {v['kind']}{'' if v['sure'] else '(불확실)'} {v.get('doubt', '')}")


if __name__ == "__main__":
    main()

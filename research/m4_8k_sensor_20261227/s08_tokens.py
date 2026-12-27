# -*- coding: utf-8 -*-
"""토큰 환산: 판독자(하위 에이전트) 기록의 실제 usage 로 '글자 → 토큰' 계수를 맞춘다. API 호출 없음.
사용: python s08_tokens.py <맞춤용 workflow 기록 폴더> ... --check <모델 비교용 기록 폴더>   → token_fit.json
요청 k 의 전체 문맥 = input + cache_creation + cache_read. 읽은 파일의 토큰 = 문맥(k+1) − 문맥(k) − 출력(k).
에이전트마다 첫 읽기 단계에는 도구 안내문 약 5천 토큰이 끼어 있어 뺀다. 줄 계수에는 Read 도구가 붙이는 줄 번호가 들어 있다(문서 원문에는 없음)."""
import glob
import json
import os
import re
import sys

from common import HERE

PFX = re.compile(r"^\s*\d+(?:\t|\u2192)")
KEYS = ("word", "space", "digit", "symbol", "line")


def feats(txt, strip=False):
    """(글자, 공백, 숫자, 기호, 줄 수)"""
    L = txt.split("\n")
    if strip:
        L = [PFX.sub("", x) for x in L]
    s = "".join(L)
    a = sum(c.isalpha() for c in s)
    d = sum(c.isdigit() for c in s)
    w = s.count(" ")
    return a, w, d, len(s) - a - d - w, len(L)


def tokens(txt, k):
    """원문 토큰 어림 — 줄바꿈은 1토큰으로 센다(줄 번호 몫 제외)."""
    a, w, d, o, n = feats(txt)
    return a * k["word"] + w * k["space"] + d * k["digit"] + o * k["symbol"] + n


def steps(p):
    """[(모델, [파일], 특징 5개, 토큰)] — 첫 단계 제외"""
    calls, res, files, order, cur = {}, {}, {}, [], None
    for ln in open(p, encoding="utf-8"):
        x = json.loads(ln)
        m = x.get("message") or {}
        c = m.get("content")
        if m.get("usage") and m.get("id"):
            cur = m["id"]
            if cur not in calls:
                order.append(cur)
            u = m["usage"]
            calls[cur] = (m.get("model"), u["input_tokens"] + u.get("cache_creation_input_tokens", 0) + u.get("cache_read_input_tokens", 0), u["output_tokens"])
            for b in c if isinstance(c, list) else []:
                if b.get("type") == "tool_use" and b["name"] == "Read":
                    files.setdefault(cur, {})[b["id"]] = os.path.basename(b["input"].get("file_path", ""))
        elif isinstance(c, list):
            for b in c:
                if b.get("type") == "tool_result" and cur and b.get("tool_use_id") in files.get(cur, {}):
                    t = b.get("content")
                    t = "\n".join(z.get("text", "") for z in t if isinstance(z, dict)) if isinstance(t, list) else str(t)
                    if len(t) > 40:
                        res.setdefault(cur, {})[b["tool_use_id"]] = t
    out = []
    for a, b in list(zip(order, order[1:]))[1:]:
        if res.get(a):
            f = [sum(z) for z in zip(*(feats(t, True) for t in res[a].values()))]
            out.append((calls[a][0], list(files[a].values()), f, calls[b][1] - calls[a][1] - calls[a][2]))
    return out


def main():
    import numpy as np
    i = sys.argv.index("--check")
    S = [s for d in sys.argv[1:i] for p in glob.glob(os.path.join(d, "agent-*.jsonl")) for s in steps(p)]
    S = [s for s in S if s[3] > 0 and sum(s[2][:4]) > 3000]
    X, y = np.array([s[2] for s in S], float), np.array([s[3] for s in S], float)
    k, *_ = np.linalg.lstsq(X / y[:, None], np.ones(len(y)), rcond=None)          # 상대 오차 최소
    r = X @ k / y - 1
    K = dict(zip(KEYS, map(float, k)))
    print("맞춤: 읽기 묶음 %d개 · 글자 %d · 토큰 %d(실제 사용량)" % (len(S), X[:, :4].sum(), y.sum()))
    print("계수(토큰/글자): 영문 %.3f · 공백 %.3f · 숫자 %.3f · 기호 %.3f · 줄당 %.2f(줄 번호 포함)" % tuple(k))
    print("맞춤 오차: 중앙 %.1f%% · 90%% 구간 %+.1f%% ~ %+.1f%%" % (100 * np.median(abs(r)), 100 * np.quantile(r, .05), 100 * np.quantile(r, .95)))
    json.dump(dict(K, n=len(S), med_abs_err=float(np.median(abs(r)))), open(os.path.join(HERE, "token_fit.json"), "w"), indent=1)
    print("\n같은 파일을 세 모델이 읽은 토큰(줄 번호 포함) · 계수 예측과의 차이")
    T = {}
    for p in glob.glob(os.path.join(sys.argv[i + 1], "agent-*.jsonl")):
        for m, f, v, t in steps(p):
            if len(f) == 1:
                T.setdefault(f[0], {})[m] = (t, float(np.dot(v, k)))
    for f, v in sorted(T.items()):
        print("  ", f, " · ".join("%s %d (%+.1f%%)" % (m.replace("claude-", ""), a, 100 * (b / a - 1)) for m, (a, b) in sorted(v.items())))


if __name__ == "__main__":
    main()

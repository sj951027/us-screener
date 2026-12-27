M = {"Haiku 5.5": (0.10, 0.50, 0.01), "Sonnet 5.6": (2, 10, 0.10), "Opus 5.6": (4, 20, 0.20), "Fable 5.2": (8, 40, 0.20)}
S = 3000
def per(m, D, O, batch=False, cache=False, S=S):
    pin, pout, pc = M[m]
    k = 0.5 if batch else 1.0
    s = S * (pc if cache else pin)
    return k * (s + D * pin + O * pout) / 1e6
print("== per-doc USD (O=600) ==")
for m in M:
    for D in (2000, 8000, 20000):
        print(m, D, *(f"{per(m, D, 600, b, c):.5f}" for b, c in ((0, 0), (0, 1), (1, 0), (1, 1))))
print("== per-doc range O=400/800, standard & batch+cache ==")
for m in M:
    for D in (2000, 8000, 20000):
        print(m, D, f"{per(m,D,400):.5f}-{per(m,D,800):.5f}", f"{per(m,D,400,1,1):.5f}-{per(m,D,800,1,1):.5f}")
print("== volume: D=8000,O=600; day190, peak800, month4000, year48000, backfill144000 ==")
for m in M:
    for lab, b, c in (("std", 0, 0), ("batch", 1, 0), ("batch+cache", 1, 1)):
        u = per(m, 8000, 600, b, c)
        print(m, lab, f"day {u*190:.2f} peak {u*800:.2f} month {u*4000:.1f} year {u*48000:.0f} backfill3y {u*144000:.0f}")
print("== year range: low 25000 docs x D2000 x O400 ; high 76000 x D20000 x O800 ==")
for m in M:
    print(m, f"std {per(m,2000,400)*25000:.0f} ~ {per(m,20000,800)*76000:.0f}", f"batch+cache {per(m,2000,400,1,1)*25000:.0f} ~ {per(m,20000,800,1,1)*76000:.0f}")
print("== thinking sensitivity O=1800, D=8000, batch+cache, year 48000 ==")
for m in M:
    print(m, f"{per(m,8000,1800,1,1)*48000:.0f}")
print("== two-stage: stage1 Haiku batch (S=500,D=8000,O=100), stage2 batch+cache on share p; year 48000 ==")
s1 = per("Haiku 5.5", 8000, 100, 1, 0, S=500)
print("stage1 per doc", f"{s1:.6f}", "year", f"{s1*48000:.1f}")
for m in ("Sonnet 5.6", "Opus 5.6", "Fable 5.2"):
    u = per(m, 8000, 600, 1, 1)
    for p in (0.2, 0.3, 0.5):
        two = s1 + p * u
        print(m, p, f"one-stage {u*48000:.0f} two-stage {two*48000:.0f} saving {100*(1-two/u):.0f}%  backfill {two*144000:.0f}")

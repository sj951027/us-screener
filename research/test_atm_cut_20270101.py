# -*- coding: utf-8 -*-
"""424B5 중 'ATM 을 줄이거나 멈춘다'는 서류를 확신한 증자로 부르지 않는지(v60). 네트워크 0 · 실제 서류의 문장이 아니라 지어낸 문장만 쓴다.
실제 서류 271건으로 다시 재는 것은 research/v60_integration_20270101/g01_score.py.      python research/test_atm_cut_20270101.py"""
import sys
import time
import unittest
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import us_mine_badges as B          # noqa: E402
import us_offer_docs as S           # noqa: E402

COMMON = "Up to $90,000,000 of shares of our common stock\n"
ATM = "Up to $90,000,000\nCommon Stock\nSales of our common stock may be made in at the market offerings under a sales agreement with Example Bank. "
CUT = ("We are filing this prospectus supplement to amend the ATM Prospectus to reduce the maximum amount we may sell to $5,000,000.",
       "The purpose of this prospectus supplement is to suspend the ATM program.",
       "We are filing this amendment to decrease the number of shares registered to zero.",
       "This supplement is being filed to terminate the continuous offering under the sales agreement.",
       "The purpose of this supplement is to reflect the termination of the at the market program.",
       "Pursuant to this prospectus supplement, we are reducing the aggregate offering price of our shares to $1,000,000.",
       "We\nare filing this prospectus\nsupplement to supplement and amend, as of May 1, 2030, the ATM Prospectus, to reduce\nthe maximum aggregate offering price.",
       "We are filing this prospectus supplement to amend our sales agreement with H.C. Example & Co., LLC to reduce the amount of common stock we may sell to $5,000,000.",
       "We are filing this prospectus supplement relating to the offering through Example Securities Inc. and to reduce the maximum amount to $5,000,000.",
       "We are filing this supplement to reduce the amount we may sell from the previous maximum of $50,000,000 to $5,000,000.")
OPEN = ("We are filing this prospectus supplement to terminate the prior sales agreement and to offer shares under a new sales agreement.",
        "The offering will terminate upon the earlier of the sale of all shares and the termination of the sales agreement.",
        "We or the agent may suspend the offering of our common stock upon notice.",
        "We terminated our previous at the market program and will not sell any more shares under it.",
        "We are filing this prospectus supplement to increase the amount we may sell to $90,000,000.",
        "The purpose of this prospectus supplement is to add Second Bank as an additional sales agent.",
        "We are filing this supplement to terminate First Bank as a sales agent. The amount we may sell does not change.",
        "We are filing this amendment to reduce the commission payable to the agent.",
        "The purpose of this prospectus supplement is to register new shares. To reduce dilution we may sell fewer shares.",
        "We may use the proceeds to reduce the amount outstanding under our credit facility.",
        "We are reducing our workforce by 30%.",
        "We are suspending our quarterly dividend.",
        "We are reducing our outstanding indebtedness with the proceeds.",
        "We are decreasing the exercise price of certain warrants.",
        "We are filing this prospectus supplement to terminate the sales agreement with First Bank dated May 1, 2028 and to offer up to $90,000,000 of our common stock under a new sales agreement with Second Bank.",
        "This prospectus supplement is being filed to increase the offering amount to $200,000,000 and to reflect the termination of the sales agreement with First Bank.",
        "The purpose of this prospectus supplement is to offer additional shares; we or the agent have the right to terminate the sales agreement at any time.")


class AtmCut(unittest.TestCase):
    def test_cut_is_not_a_confident_offering(self):
        for head in (COMMON, ATM):
            for s in CUT:
                v = S.verdict(head + s)
                self.assertIn(v["kind"], ("common", "atm"), s)          # 종류는 그대로 두고 확신만 낮춘다
                self.assertEqual((v["sure"], v["doubt"]), (False, "ATM 을 줄이거나 멈춘다는 서류"), s)

    def test_real_offerings_stay_confident(self):
        for head in (COMMON, ATM):
            for s in ("",) + OPEN:
                v = S.verdict(head + s)
                self.assertTrue(v["sure"] and v["kind"] in B.DILUTIVE, (s, v))

    def test_cut_is_still_shown(self):
        """잘못 낮춰도 알림에서 사라지지 않는다 — 빠지는 것은 '확실한 채권'뿐이다."""
        for kind in ("common?", "atm?"):
            self.assertNotIn(kind, B.QUIET)
            self.assertNotIn(kind, B.DILUTIVE)
            self.assertTrue(B.offer_name(kind).endswith("(불확실)"))

    def test_other_kinds_untouched(self):
        """채권 · 우선주 판정에는 새 규칙이 닿지 않는다."""
        v = S.verdict("5.0% Senior Notes due 2035\n" + CUT[0].replace("ATM Prospectus", "prospectus"))
        self.assertEqual((v["kind"], v["sure"]), ("debt", True))

    def test_no_runaway_matching(self):
        """5,000자를 꽉 채운 나쁜 입력에서도 바로 끝난다."""
        for junk in ("we are filing this prospectus supplement to reduce " * 100, "purpose of this supplement " + "a. b " * 1000, "we are reducing the aggregate " * 170):
            t0 = time.perf_counter()
            S.atm_cut(junk[:5000])
            self.assertLess(time.perf_counter() - t0, 1.0)

    def test_everything_is_judged_again(self):
        """장치 버전이 올라 옛 판정이 그대로 남지 않는다. 얼린 규칙 파일은 바꾸지 않았다."""
        self.assertEqual(S.GUARD_VER, "3")
        self.assertIn("-g3-", S.PRODUCER_VER)


if __name__ == "__main__":
    unittest.main(verbosity=1)

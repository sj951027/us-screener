# -*- coding: utf-8 -*-
"""오프라인 테스트(네트워크·DB 없음). 사용: python -m unittest test_m4 -v"""
import csv
import datetime as dt
import glob
import hashlib
import json
import os
import re
import unittest
import warnings
from unittest import mock

import common as C
import rules as R
import rules_424b5 as F
import s07_score_8k as S7
import s08_tokens as T
import s10_index as X
import s11_nt as N
import s13_402 as Q

warnings.simplefilter("ignore", ResourceWarning)
H = C.HERE
D = dt.date(2026, 5, 5)


def g(t, filed=D):
    return R.guidance(t, filed)[0]


class Common(unittest.TestCase):
    def test_no_user_agent_stops_without_request(self):
        with mock.patch.dict(os.environ, {"SEC_USER_AGENT": ""}), mock.patch("requests.get") as rq:
            with self.assertRaises(SystemExit):
                C.fetch("https://www.sec.gov/x", os.path.join(H, "work", "no_such_file"))
            rq.assert_not_called()

    def test_fetch_does_not_retry_403(self):
        with mock.patch.dict(os.environ, {"SEC_USER_AGENT": "test-agent"}), mock.patch("requests.get", return_value=mock.Mock(status_code=403)) as rq:
            with self.assertRaises(RuntimeError):
                C.fetch("https://www.sec.gov/x", os.path.join(H, "work", "no_such_file"))
            self.assertEqual(rq.call_count, 1)

    def test_eastern_time_dst(self):
        self.assertEqual(C.to_et("2026-07-01T20:30:00.000Z").hour, 16)
        self.assertEqual(C.to_et("2026-12-01T21:30:00.000Z").hour, 16)
        self.assertTrue(C.bucket(dt.datetime(2026, 1, 1, 9, 29)).startswith("1"))
        self.assertTrue(C.bucket(dt.datetime(2026, 1, 1, 17, 31)).startswith("4"))

    def test_html_tables_and_hidden(self):
        t = C.html_to_text("<html><body><div style='display:none'>secret</div><p>We \u201craise\u201d guidance.</p><table><tr><td>Revenue</td><td>$1</td></tr>"
                           "<tr><td>EPS</td><td>$2</td></tr></table></body></html>")
        self.assertNotIn("secret", t)
        self.assertIn('We "raise" guidance.', t)
        self.assertIn("\u00a6 Revenue | $1", t)

    def test_index_docs(self):
        h = '<tr><td>1</td><td>PR</td><td><a href="/Archives/x/a.htm">a.htm</a> &nbsp;iXBRL</td><td>EX-99.1</td><td>751083</td></tr>'
        self.assertEqual(C.index_docs(h), [(1, "EX-99.1", "a.htm", 751083, "PR")])

    def test_wilson(self):
        lo, hi = C.wilson(0, 10)
        self.assertEqual(lo, 0)
        self.assertAlmostEqual(hi, 0.278, 2)


class Guidance(unittest.TestCase):
    def test_directions(self):
        for t, w in (("The Company raised its full-year 2026 revenue guidance to $1.0 billion to $1.1 billion.", "raised"),
                     ("We are lowering our full-year 2026 EPS guidance to $1.00 to $1.10.", "lowered"),
                     ("The Company reaffirms its fiscal 2026 outlook.", "maintained"),
                     ("The Company is withdrawing its full year 2026 financial outlook.", "withdrawn"),
                     ("For 2026, the Company expects revenue of $100 million to $110 million.", "new_only"),
                     ("Revenue was $100 million, up 5% from last year.", "none")):
            self.assertEqual(g(t), w, t)

    def test_prior_new_numbers(self):
        self.assertEqual(g("Full-year 2026 revenue is expected to be $120 to $130 million (previously $110 to $120 million)."), "raised")
        self.assertEqual(g("Full-year 2026 revenue is expected to be $115 to $125 million (previously $110 to $130 million)."), "maintained")

    def test_prior_new_table(self):
        t = "2026 Guidance\n\u00a6 Full-year 2026 guidance | Prior guidance | Updated guidance\n\u00a6 Revenue | $100 - $110 | $105 - $115\n\u00a6 Adjusted EBITDA | $20 - $22 | $18 - $20"
        self.assertEqual(g(t), "mixed")

    def test_traps(self):
        self.assertEqual(g("Moody's affirmed the rating and raised the outlook to positive."), "none")
        self.assertEqual(g("Forward-looking statements include our 2026 guidance and we undertake no obligation to update guidance."), "none")

    # 아래 둘은 얼린 규칙(v1)의 알려진 한계다. 채점 뒤에 고치면 점수가 오염되므로 그대로 두고 표시만 한다
    @unittest.expectedFailure
    def test_known_limit_past_quarter_vs_guidance(self):
        self.assertEqual(g("Q1 adjusted EPS increased 21% to $4.99, versus guidance of $4.50 to $4.70."), "none")

    @unittest.expectedFailure
    def test_known_limit_broken_line_before_year(self):
        s = R.sentences("We are raising our full-year\n2026 guidance to a range of\n$1 to $2.")
        self.assertEqual(len(s), 1)


class Buyback(unittest.TestCase):
    def b(self, t):
        r = R.buyback(t, D)
        return r["buyback"], r["amount_musd"], r["total_musd"], r["shares_m"]

    def test_cases(self):
        self.assertEqual(self.b("On April 30, 2026, the Board authorized a new share repurchase program of up to $1 billion.")[:2], ("new", 1000.0))
        self.assertEqual(self.b("The Board of Directors approved a $10 billion increase in its share repurchase authorization.")[:2], ("increase", 10000.0))
        self.assertEqual(self.b("As of March 31, 2026, $385 million remained under the share repurchase program.")[0], "none")
        self.assertEqual(self.b("On October 24, 2024, the Board authorized a share repurchase program of up to $2.0 billion.")[0], "none")
        self.assertEqual(self.b("The Company repurchased $50 million of its senior notes.")[0], "none")


class Prospectus(unittest.TestCase):
    def test_kinds(self):
        for t, w in (("$750,000,000 4.350% Senior Notes due 2031", "debt"),
                     ("$175,000,000 % Convertible Senior Notes due 2031", "convertible"),
                     ("We are offering 5,100,000 shares of our common stock, $0.01 par value per share.", "common"),
                     ("Up to $50,000,000 of shares of our common stock. Sales may be made in at-the-market offerings under the sales agreement.", "atm"),
                     ("10,000,000 Shares\n8.750% Series F Cumulative Redeemable Preferred Stock", "preferred"),
                     ("7,000,000 Units\n6.00% Tangible Equity Units", "other"),
                     ("Senior Autocallable Barrier Notes due 2031 linked to the common stock of Example Corp.", "debt")):
            self.assertEqual(F.classify(t)[0], w, t)
        self.assertEqual([k for k in ("atm", "common", "debt", "convertible") if F.dilutive(k)], ["atm", "common"])


class Counting(unittest.TestCase):
    def test_index_line(self):
        ln = "NT 10-Q          EXAMPLE CO /DE/                       1234567     2026-11-16    edgar/data/1234567/0001234567-26-000001.txt   \n424B2  Bank  99  20261105  edgar/data/99/0000000099-26-000001.txt"
        self.assertEqual(X.parse(ln), [("NT 10-Q", "EXAMPLE CO /DE/", 1234567, "20261116", "0001234567-26-000001")])

    def test_402_section_with_wrong_item_number(self):
        t = "Item 5.02 Non-Reliance on Previously Issued Financial Statements.\nThe Audit Committee concluded that statements should no longer be relied upon.\nSIGNATURES\nx"
        self.assertIn("no longer be relied upon", Q.section(t))
        self.assertNotIn("SIGNATURES", Q.section(t))

    def test_extension_weekend(self):
        self.assertEqual(N.limit("20230515", 5), 7)       # 토요일 → 월요일
        self.assertEqual(N.limit("20260515", 5), 5)

    def test_guard_refuses_biased_period(self):
        import dbx
        x = object.__new__(dbx.DB)
        with self.assertRaises(ValueError):
            x.guard(1, "20230101")

    def test_token_formula(self):
        k = dict(word=.2, space=.5, digit=.4, symbol=1.0)
        self.assertAlmostEqual(T.tokens("ab 12,", k), .4 + .5 + .8 + 1 + 1)


class Artifacts(unittest.TestCase):
    def test_rules_are_frozen(self):
        for ln in open(os.path.join(H, "FROZEN.sha256"), encoding="utf-8"):
            h, f = ln.split()
            self.assertEqual(hashlib.sha256(open(os.path.join(H, f), "rb").read().replace(b"\r\n", b"\n")).hexdigest(), h, f)

    def test_golden_files(self):
        r = list(csv.DictReader(open(os.path.join(H, "golden_8k.csv"), encoding="utf-8-sig")))
        self.assertEqual(len(r), 100)
        self.assertTrue(all(x["guidance"] in S7.DIRS for x in r))
        z = list(csv.DictReader(open(os.path.join(H, "golden_424b5.csv"), encoding="utf-8-sig")))
        self.assertEqual([sum(x["split"] == s for x in z) for s in ("test", "dev", "test_outside")], [100, 60, 30])

    def test_schema_is_strict(self):
        def walk(o):
            if isinstance(o, dict):
                if o.get("type") == "object":
                    self.assertIs(o["additionalProperties"], False)
                    self.assertEqual(set(o["required"]), set(o["properties"]))
                for v in o.values():
                    walk(v)
        s = json.load(open(os.path.join(H, "sensor_schema.json"), encoding="utf-8"))
        walk(s)
        self.assertEqual(set(s["properties"]["guidance"]["properties"]["direction"]["enum"]), set(S7.DIRS))

    def test_no_contact_in_tracked_files(self):
        for p in glob.glob(os.path.join(H, "*")):
            if os.path.isfile(p):
                t = open(p, encoding="utf-8", errors="replace").read()
                m = [x for x in re.findall(r"[\w.+-]+@[\w-]+\.\w+", t) if not x.endswith("example.com")]
                self.assertEqual(m, [], os.path.basename(p))


if __name__ == "__main__":
    unittest.main()

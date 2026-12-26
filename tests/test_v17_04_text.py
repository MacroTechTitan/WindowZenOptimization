"""v1.7 #4 Text Tools: local only, honest about what it could not parse."""
import ast
import os
import unittest

import app
from tests.aiw_support import scratch, write_file
from core import texttools as tt
from routes import texttools as rt

c = app.app.test_client()

EMAIL = """Hi Sam,

Thanks for the update on the project. I reviewed the numbers you sent over and
they look right to me, but the second quarter forecast seems a little high
given what we saw last year.



- point one
- point two

Best,
Jo   
--
Jo Smith | Analyst
Sent from my iPhone

On Tue, Dec 1, 2026 at 10:00 AM Sam <sam@example.com> wrote:
> Here are the numbers.
> Thanks
"""


class LocalOnly(unittest.TestCase):
    NETWORK = {"socket", "ssl", "http", "urllib", "requests", "httpx", "ftplib", "smtplib", "webbrowser",
               "aiohttp", "urllib3"}

    def imports(self, module):
        with open(module.__file__, encoding="utf-8") as f:
            tree = ast.parse(f.read())
        names = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                names |= {a.name.split(".")[0] for a in node.names}
            elif isinstance(node, ast.ImportFrom) and node.module:
                names.add(node.module.split(".")[0])
        return names

    def test_no_network_imports(self):
        for module in (tt, rt):
            self.assertEqual(self.imports(module) & self.NETWORK, set(), module.__name__)

    def test_ui_states_it_runs_locally(self):
        page = c.get("/app").get_data(as_text=True)
        section = page.split('id="page-tk-text"', 1)[1].split('<div class="page"', 1)[0]
        self.assertIn("Runs on this PC only.", section)
        self.assertIn("Nothing you paste or open here is sent over the internet", section)


class EmailCleanup(unittest.TestCase):
    def test_cleanup(self):
        d = c.post("/api/text/email-clean", json={"text": EMAIL}).get_json()
        out = d["result"]
        self.assertTrue(out.startswith("Hi Sam,"))
        self.assertTrue(out.endswith("Best,\nJo"))
        for gone in ("wrote:", "> Here", "Jo Smith", "Sent from my iPhone"):
            self.assertNotIn(gone, out)
        self.assertIn("sent over and they look right", out, "hard wrap rejoined")
        self.assertIn("- point one\n- point two", out, "list items are not joined")
        self.assertNotIn("\n\n\n", out)
        self.assertFalse(any(l != l.rstrip() for l in out.split("\n")))
        s = d["stats"]
        self.assertTrue(s["reply_chain_removed"] and s["signature_removed"])

    def test_outlook_header_block(self):
        text = "Sounds good.\n\nFrom: Sam <s@x.com>\nSent: Monday\nTo: Jo\nSubject: Re: plan\n\nOld text"
        self.assertEqual(tt.clean_email(text)["result"], "Sounds good.")

    def test_options_off_keep_text(self):
        r = tt.clean_email("a\n> quoted\n-- \nsig", strip_quotes=False, strip_signature=False, join_wrapped=False)
        self.assertEqual(r["result"], "a\n> quoted\n--\nsig")


class CombineEmails(unittest.TestCase):
    def test_merge_dedupe_validate(self):
        a = "Name,Email\nAnn,ann@x.com\nBob,BOB@x.com\nNo Address,\nBad,bad@@x\n"
        b = "bob@x.com; carl@y.org\nDee <dee@z.io>\nnot-an-email\nann@X.COM"
        d = c.post("/api/text/combine", json={"sources": [{"name": "a.csv", "text": a},
                                                          {"name": "pasted", "text": b}]}).get_json()
        self.assertEqual(d["summary"], {"total_in": 8, "duplicates_removed": 2, "invalid_dropped": 2,
                                        "total_out": 4, "rows_without_email": 1})
        self.assertEqual(d["csv"].splitlines(), ["email,name", "ann@x.com,Ann", "BOB@x.com,Bob", "carl@y.org,",
                                                 "dee@z.io,Dee"])
        self.assertEqual(sorted(d["invalid"]), ["bad@@x", "not-an-email"])

    def test_first_last_name_columns_and_no_names(self):
        csv = "First Name;Last Name;E-mail\nAnn;Lee;ann@x.com\n"
        d = tt.combine_emails([{"text": csv}])
        self.assertEqual(d["csv"].splitlines()[1], "ann@x.com,Ann Lee")
        d = tt.combine_emails([{"text": csv}], keep_name=False)
        self.assertEqual(d["csv"].splitlines(), ["email", "ann@x.com"])

    def test_validation(self):
        for good in ("a@b.co", "first.last+tag@sub.example.org", "o'neil@x.ie"):
            self.assertTrue(tt.valid_email(good), good)
        for bad in ("a@b", "a@@b.com", "a b@c.com", "a..b@c.com", "@c.com", "a@.com"):
            self.assertFalse(tt.valid_email(bad), bad)
        self.assertEqual(c.post("/api/text/combine", json={"sources": []}).status_code, 400)


class SmallTools(unittest.TestCase):
    def test_case(self):
        t = "hello WORLD. it's o'neil's day! ok"
        self.assertEqual(tt.convert_case(t, "upper"), t.upper())
        self.assertEqual(tt.convert_case(t, "title"), "Hello World. It's O'neil's Day! Ok")
        self.assertEqual(tt.convert_case(t, "sentence"), "Hello world. It's o'neil's day! Ok")
        self.assertEqual(c.post("/api/text/case", json={"text": "x", "mode": "zig"}).status_code, 400)

    def test_dedupe(self):
        d = tt.dedupe_lines("a\n a\nA\n\nb\na\n\n", trim=True, ignore_case=True)
        self.assertEqual((d["result"], d["removed"]), ("a\n\nb\n\n", 3))
        d = tt.dedupe_lines("a\n a\nA", trim=False, ignore_case=False)
        self.assertEqual(d["removed"], 0)

    def test_find_replace(self):
        self.assertEqual(tt.find_replace("a.b.a", ".", "-", apply=False), {"matches": 2})
        self.assertEqual(tt.find_replace("a.b.a", ".", "-")["result"], "a-b-a", "plain text, not regex")
        self.assertEqual(tt.find_replace("x1 y22", r"\d+", "#", regex=True)["result"], "x# y#")
        self.assertEqual(tt.find_replace("Cat cat", "cat", "dog", ignore_case=True)["result"], "dog dog")
        self.assertEqual(tt.find_replace("a", "a", r"\g<1>", regex=False)["result"], r"\g<1>")
        r = c.post("/api/text/find-replace", json={"text": "a", "find": "(", "regex": True})
        self.assertEqual(r.status_code, 400)
        self.assertIn("not valid", r.get_json()["message"])

    def test_split_reports_ragged_rows(self):
        d = tt.split_columns('name,email\n"Lee, Ann",a@x.com\nBob\n', "comma")
        self.assertEqual(d["rows"][1], ["Lee, Ann", "a@x.com"])
        self.assertEqual((d["ragged_count"], d["ragged_rows"]), (1, [3]))
        d = tt.split_columns("name,email\nAnn,a@x.com\nBob\n", "comma", "email")
        self.assertEqual((d["result"], d["missing"]), ("a@x.com\n", 1))
        d = tt.split_columns("a\tb\n1\t2", "tab", 2, header=False)
        self.assertEqual(d["result"], "b\n2")
        self.assertEqual(c.post("/api/text/split", json={"text": "a,b", "column": "zzz"}).status_code, 400)
        self.assertEqual(c.post("/api/text/split", json={"text": 'a,"b\n'}).status_code, 400)


class FileIn(unittest.TestCase):
    def test_load_text_and_refuse_binary(self):
        d = scratch("text-load")
        p = write_file(os.path.join(d, "list.csv"), content="\ufeffemail\nann@x.com\n".encode("utf-8"))
        r = c.post("/api/text/load", json={"path": p}).get_json()
        self.assertEqual((r["text"], r["encoding"]), ("email\nann@x.com\n", "utf-8-sig"))
        b = write_file(os.path.join(d, "x.bin"), content=b"\x00\x01\x02" * 10)
        self.assertEqual(c.post("/api/text/load", json={"path": b}).status_code, 400)

    def test_save_without_window_falls_back(self):
        r = c.post("/api/text/save", json={"text": "x", "filename": "r.txt"}).get_json()
        self.assertEqual((r["status"], r["available"]), ("ok", False))


if __name__ == "__main__":
    unittest.main()

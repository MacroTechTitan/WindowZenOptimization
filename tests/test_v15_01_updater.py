"""#1 updater. No real installer is ever started: the launcher is a stub and
every file lives under .scratch/. Signature reads on System32 files are
read-only."""
import io
import os
import unittest
from unittest import mock

from tests.aiw_support import scratch
from core import updater as u

GOOD = {"status": "Valid", "version": "9.9.9", "thumbprint": "8F276D8E881EDF3F73B278EAFE7E9F22362E3754",
        "subject": "CN=Macro Tech Titan Inc., O=Macro Tech Titan Inc., L=Knoxville, S=Tennessee, C=US"}
NAME = "MTT_InfiniteOptimizer_Setup_v9.9.9.exe"


def release(tag="v9.9.9", name=NAME, url=None, **extra):
    return {"tag_name": tag, "html_url": "https://github.com/x", "body": "notes",
            "assets": [{"name": name, "size": 4, "browser_download_url":
                        url or f"{u.ASSET_PREFIX}{tag}/{name}", **extra}]}


class Resp(io.BytesIO):
    headers = {}

    def geturl(self):
        return "https://objects.githubusercontent.com/x"


class Check(unittest.TestCase):
    def check(self, rel):
        with mock.patch.object(u, "_fetch_release", rel if callable(rel) else lambda: rel):
            return u.check()

    def test_states(self):
        self.assertEqual(self.check(release())["state"], "update_available")
        self.assertEqual(self.check(release("v0.0.1"))["state"], "up_to_date")

        def offline():
            raise OSError("no network")
        d = self.check(offline)
        self.assertEqual(d["state"], "check_failed")
        self.assertFalse(d["update_available"])
        self.assertEqual(self.check({"message": "rate limited"})["state"], "check_failed")

    def test_only_our_asset_is_downloadable(self):
        self.assertIsNotNone(self.check(release())["asset"])
        self.assertIsNone(self.check(release(name="other.exe"))["asset"])
        self.assertIsNone(self.check(release(url=f"https://evil.example/{NAME}"))["asset"])

    def test_remind_later_is_per_version(self):
        u.remind_later("9.9.9")
        self.assertTrue(self.check(release())["remind_later"])
        self.assertFalse(self.check(release("v9.9.10"))["remind_later"])
        u.state_set("update_remind", None)

    def test_version_compare(self):
        self.assertGreater(u.ver_tuple("1.10.0"), u.ver_tuple("1.9.9"))
        self.assertEqual(u.ver_tuple("v1.5"), u.ver_tuple("1.5.0"))


class Verify(unittest.TestCase):
    def refuse(self, version="9.9.9", **change):
        with mock.patch.object(u, "read_signature", lambda p: {**GOOD, **change}):
            with self.assertRaises(u.UpdateError) as c:
                u.verify_installer("x", version)
        self.assertIn("Refused", str(c.exception))

    def test_accepts_ours(self):
        with mock.patch.object(u, "read_signature", lambda p: dict(GOOD)):
            self.assertTrue(u.verify_installer("x", "9.9.9")["known_certificate"])

    def test_refuses_bad_signatures(self):
        for status in ("NotSigned", "HashMismatch", "NotTrusted", "UnknownError", ""):
            self.refuse(status=status)

    def test_refuses_wrong_or_lookalike_signers(self):
        for subject in (
                "CN=Someone Else, O=Someone Else, C=US", "",
                "CN=Macro Tech Titan Inc. Fake, O=Macro Tech Titan Inc., L=Knoxville, S=Tennessee, C=US",
                "CN=Macro Tech Titan Inc., O=Macro Tech Titan Inc., L=Elsewhere, S=Ohio, C=US",
                'CN="Evil, CN=Macro Tech Titan Inc.", O=Evil, L=Knoxville, S=Tennessee, C=US',
                "CN=Evil, " + GOOD["subject"]):
            self.refuse(subject=subject)

    def test_refuses_replayed_older_version(self):
        self.refuse(version="9.9.10")
        self.refuse(version="")

    @unittest.skipUnless(u.IS_WINDOWS, "Windows only")
    def test_real_files(self):
        unsigned = os.path.join(scratch("updater"), "unsigned.exe")
        with open(unsigned, "wb") as f:
            f.write(b"MZ not really a program")
        for path in (unsigned, os.path.join(os.environ["SystemRoot"], "System32", "notepad.exe")):
            with self.assertRaises(u.UpdateError):
                u.verify_installer(path, "9.9.9")


@unittest.skipUnless(u.IS_WINDOWS, "Windows only")
class DownloadAndLaunch(unittest.TestCase):
    def setUp(self):
        self.started = []
        self.patches = [mock.patch.object(u, "_start_installer", self.started.append),
                        mock.patch.object(u, "_open_url", lambda url: Resp(b"MZ!!"))]
        for p in self.patches:
            p.start()
        u._job.clear()
        u._job.update(status="idle", progress=0, message="")
        self.asset = u._asset(release(), "9.9.9")

    def tearDown(self):
        u._clear_downloads()
        for p in self.patches:
            p.stop()

    def download(self, sig=GOOD, asset=None):
        u._job["version"] = "9.9.9"
        with mock.patch.object(u, "read_signature", lambda p: dict(sig)):
            u._run_download("9.9.9", asset or self.asset)

    def test_unsigned_download_is_deleted_and_never_launched(self):
        self.download({**GOOD, "status": "NotSigned"})
        self.assertEqual(u.status()["status"], "failed")
        self.assertEqual(os.listdir(u.secure_dir("updates")), [])
        with self.assertRaises(u.UpdateError):
            u.launch()
        self.assertEqual(self.started, [])

    def test_checksum_mismatch_refused(self):
        self.download(asset={**self.asset, "sha256": "0" * 64})
        self.assertEqual(u.status()["status"], "failed")
        self.assertIn("checksum", u.status()["message"])

    def test_short_download_refused(self):
        self.download(asset={**self.asset, "size": 99})
        self.assertEqual(u.status()["status"], "failed")

    def test_verified_file_cannot_be_swapped_then_launches(self):
        self.download()
        self.assertEqual(u.status()["status"], "ready")
        path = u._job["path"]
        for attack in (lambda: open(path, "wb"), lambda: os.remove(path),
                       lambda: os.rename(path, path + ".x")):
            with self.assertRaises(OSError):
                attack()
        with mock.patch.object(u, "read_signature", lambda p: dict(GOOD)):
            u.launch()
        self.assertEqual(self.started, [path])

    def test_launch_reverifies(self):
        self.download()
        with mock.patch.object(u, "read_signature", lambda p: {**GOOD, "status": "HashMismatch"}):
            with self.assertRaises(u.UpdateError):
                u.launch()
        self.assertEqual(self.started, [])

    def test_install_route_needs_confirm(self):
        import app
        c = app.app.test_client()
        self.download()
        self.assertEqual(c.post("/api/updates/install", json={}).status_code, 400)
        self.assertEqual(c.post("/api/updates/download").status_code, 400)
        self.assertEqual(self.started, [])


if __name__ == "__main__":
    unittest.main()

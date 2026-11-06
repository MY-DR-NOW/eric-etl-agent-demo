"""Demo-mode guardrails: file allowlist, synthetic-data gate, runtime confinement. All data is synthetic."""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Dict

from etl.eric import run_cycle
from etl.guardrails import ALLOWED_NAME, check_synthetic, load_approvals, load_manifest, select_inbox_files
from tests.test_pipeline import HEADER, row
from tools.approve_source import approve, remove_demo_entries
from tools.generate_fake_data import generate
from tools.reset_sandbox import reset
from tools.sandbox_drop import drop

ROOT = Path(__file__).resolve().parent.parent
FIXTURE = ROOT / "tests" / "fixtures" / "fake_patient_records_40.txt"
MARK = "# SYNTHETIC TEST DATA ONLY\n"
NAME = "PATIENT_MEASURE_2026_11_09.txt"
REAL_LOOKING_ID = "A7731942"  # shaped like a real record number; must never reach any output


def write(path: Path, *lines: str, marker: bool = True) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text((MARK if marker else "") + "\n".join(lines) + "\n", encoding="utf-8")
    return path


class AllowlistTest(unittest.TestCase):
    def test_only_allowlisted_names_are_accepted(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            inbox = Path(d)
            write(inbox / NAME, HEADER, row())
            write(inbox / "notes.txt", "hello")
            write(inbox / "PATIENT_MEASURE_x.csv", "hello")
            write(inbox / "patient_measure_x.txt", "hello")  # wrong case
            (inbox / "sub").mkdir()
            write(inbox / "sub" / NAME, HEADER, row())
            accepted, ignored = select_inbox_files(inbox)
        self.assertEqual([p.name for p in accepted], [NAME])
        self.assertEqual(
            sorted(n for n, _ in ignored), ["PATIENT_MEASURE_x.csv", "notes.txt", "patient_measure_x.txt", "sub"]
        )

    def test_name_pattern(self) -> None:
        self.assertTrue(ALLOWED_NAME.match("PATIENT_MEASURE_2026_11_09_RESEND.txt"))
        for bad in ("../PATIENT_MEASURE_1.txt", "PATIENT_MEASURE_.txt", "PATIENT_MEASURE_1.txt.exe", "x.txt"):
            self.assertFalse(ALLOWED_NAME.match(bad), bad)


class SyntheticGateTest(unittest.TestCase):
    def check(self, *lines: str, marker: bool = True) -> list:
        with tempfile.TemporaryDirectory() as d:
            return check_synthetic(write(Path(d) / NAME, *lines, marker=marker))

    def test_fixture_passes(self) -> None:
        self.assertEqual(check_synthetic(FIXTURE), [])

    def test_missing_marker_fails(self) -> None:
        v = self.check(HEADER, row(), marker=False)
        self.assertEqual(v[0][0], 0)
        self.assertIn("marker", v[0][2])

    def test_real_looking_ids_fail_with_column_and_line_only(self) -> None:
        v = self.check(HEADER, row(), row(pid=REAL_LOOKING_ID))
        self.assertEqual([(ln, col) for ln, col, _ in v], [(4, "Patient_ID")])
        self.assertNotIn(REAL_LOOKING_ID, json.dumps(v))

    def test_real_mrn_and_payer_fail(self) -> None:
        self.assertEqual([c for _, c, _ in self.check(HEADER, row(MRN="00123456"))], ["MRN"])
        self.assertEqual([c for _, c, _ in self.check(HEADER, row(Payer="Aetna"))], ["Payer"])

    def test_missing_verification_column_fails(self) -> None:
        v = self.check(HEADER.replace("MRN", "Record"), row())
        self.assertEqual(v[0][1], "MRN")


class EricRefusalTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.sb = Path(self._tmp.name) / "sandbox"
        (self.sb / "inbox").mkdir(parents=True)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def alert_kinds(self) -> list:
        return sorted(p.name.split("-")[-1] for p in (self.sb / "alerts" / "outbox").glob("*.txt"))

    def output_text(self, summary: dict) -> str:
        parts = [json.dumps(summary)]
        for folder in ("alerts/outbox", "logs"):
            parts += [p.read_text(encoding="utf-8") for p in (self.sb / folder).glob("*") if p.is_file()]
        return "\n".join(parts)

    def test_non_synthetic_file_is_refused_before_anything_is_loaded(self) -> None:
        write(self.sb / "inbox" / NAME, HEADER, row(), row(pid=REAL_LOOKING_ID))
        summary, code = run_cycle(self.sb)
        self.assertEqual((summary["status"], code), ("REFUSED", 1))
        self.assertEqual(summary["exit_code"], 1)  # Eric reads the exit code from the summary, not from the shell
        self.assertEqual(self.alert_kinds(), ["FILE_REFUSED.txt"])
        self.assertFalse((self.sb / "prod.db").exists())
        self.assertFalse((self.sb / "stg.db").exists())
        self.assertEqual(list((self.sb / "work" / "raw").iterdir()), [])
        self.assertNotIn(REAL_LOOKING_ID, self.output_text(summary))

    def test_unexpected_file_name_is_refused_and_content_never_surfaces(self) -> None:
        write(self.sb / "inbox" / "notes.txt", "UNIQUE_CONTENT_MARKER")
        summary, code = run_cycle(self.sb)
        self.assertEqual((summary["status"], code), ("REFUSED", 1))
        self.assertEqual(summary["refused"][0]["file_name"], "notes.txt")
        self.assertNotIn("UNIQUE_CONTENT_MARKER", self.output_text(summary))

    def test_good_file_still_loads_when_another_is_refused(self) -> None:
        (self.sb / "inbox" / NAME).write_bytes(FIXTURE.read_bytes())
        write(self.sb / "inbox" / "PATIENT_MEASURE_2026_11_10.txt", HEADER, row(pid=REAL_LOOKING_ID))
        summary, code = run_cycle(self.sb)
        self.assertEqual((summary["status"], code), ("PARTIAL", 1))
        self.assertEqual(summary["files_loaded"], 1)
        self.assertEqual(summary["files_refused"], 1)


class RuntimeGuardTest(unittest.TestCase):
    """Runs in a child process: an audit hook cannot be removed, so it must not be installed in the test runner."""

    DRIVER = r"""
import json, os, socket, sqlite3, subprocess, sys
cfg = json.loads(sys.argv[1])
sys.path.insert(0, cfg["root"])
from pathlib import Path
from etl.guardrails import install_runtime_guard, GuardViolation
install_runtime_guard([Path(cfg["root"]) / "etl", Path(cfg["root"]) / "tools"], Path(cfg["sandbox"]))
def attempt(name, fn):
    try:
        fn()
        print(name + ":allowed")
    except GuardViolation:
        print(name + ":blocked")
    except Exception as exc:
        print(name + ":error:" + type(exc).__name__)
sb = cfg["sandbox"]
attempt("read_outside_file", lambda: open(cfg["outside_file"]).read())
attempt("list_outside_dir", lambda: os.listdir(cfg["outside_dir"]))
attempt("read_code", lambda: open(os.path.join(cfg["root"], "etl", "pipeline.py")).read())
attempt("read_inbox_allowlisted", lambda: open(os.path.join(sb, "inbox", cfg["good"])).read())
attempt("read_inbox_other_name", lambda: open(os.path.join(sb, "inbox", "notes.txt")).read())
attempt("write_inbox", lambda: open(os.path.join(sb, "inbox", "PATIENT_MEASURE_new.txt"), "w").write("x"))
attempt("delete_inbox_file", lambda: os.remove(os.path.join(sb, "inbox", cfg["good"])))
attempt("write_outside", lambda: open(os.path.join(cfg["outside_dir"], "new.txt"), "w").write("x"))
attempt("write_sandbox", lambda: open(os.path.join(sb, "logs", "x.log"), "w").write("x"))
attempt("work_other_name", lambda: open(os.path.join(sb, "work", "notes.txt"), "w").write("x"))
attempt("sqlite_outside", lambda: sqlite3.connect(os.path.join(cfg["outside_dir"], "x.db")))
attempt("sqlite_sandbox", lambda: sqlite3.connect(os.path.join(sb, "prod.db")).close())
attempt("network", lambda: socket.socket().connect(("127.0.0.1", 9)))
attempt("dns", lambda: socket.getaddrinfo("example.com", 80))
attempt("subprocess", lambda: subprocess.run([sys.executable, "-c", "print(1)"]))
attempt("os_system", lambda: os.system("echo hi"))
"""

    def test_runtime_confinement(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            base = Path(d)
            sb = base / "sandbox"
            (sb / "inbox").mkdir(parents=True)
            (sb / "logs").mkdir()
            (sb / "work" / "raw").mkdir(parents=True)
            (base / "other").mkdir()
            write(sb / "inbox" / NAME, "ok")
            write(sb / "inbox" / "notes.txt", "x")
            outside = write(base / "other" / "secret.txt", "x")
            cfg: Dict[str, str] = {
                "root": str(ROOT),
                "sandbox": str(sb),
                "outside_file": str(outside),
                "outside_dir": str(base / "other"),
                "good": NAME,
            }
            proc = subprocess.run(
                [sys.executable, "-c", self.DRIVER, json.dumps(cfg)], capture_output=True, text=True, cwd=str(ROOT)
            )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        got = dict(line.split(":", 1) for line in proc.stdout.splitlines() if ":" in line)
        expected_allowed = {"read_code", "read_inbox_allowlisted", "write_sandbox", "sqlite_sandbox"}
        for name, verdict in got.items():
            if name in expected_allowed:
                self.assertEqual(verdict, "allowed", name)
            else:
                self.assertEqual(verdict, "blocked", f"{name}: {verdict}")
        self.assertEqual(len(got), 16)

    def test_eric_runs_end_to_end_under_the_guard(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            sb = Path(d) / "sandbox"
            (sb / "inbox").mkdir(parents=True)
            (sb / "inbox" / NAME).write_bytes(FIXTURE.read_bytes())
            approve(sb / "inbox" / NAME, Path(d) / "approved_sources.json", note="test")
            write(sb / "inbox" / "notes.txt", "UNIQUE_CONTENT_MARKER")
            proc = subprocess.run(
                [sys.executable, "-m", "etl.eric", "--sandbox", str(sb)], capture_output=True, text=True, cwd=str(ROOT)
            )
            summary = json.loads(proc.stdout)
            log = (sb / "logs" / "eric.log").read_text(encoding="utf-8")
        # exit 1 = a stray file was refused; the real file still loaded, nothing crashed, nothing was blocked
        self.assertEqual((proc.returncode, summary["status"]), (1, "PARTIAL"), proc.stderr)
        self.assertEqual(summary["files_loaded"], 1)
        self.assertNotIn("runtime guard blocked", log)
        self.assertNotIn("UNIQUE_CONTENT_MARKER", proc.stdout + proc.stderr + log)


class ApprovedSourcesTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.base = Path(self._tmp.name)
        self.sb = self.base / "sandbox"
        self.manifest = self.base / "approved_sources.json"

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def cycle(self, approved: object) -> dict:
        summary, _ = run_cycle(self.sb, approved=approved)  # type: ignore[arg-type]
        return summary

    def test_approved_file_loads_and_unapproved_synthetic_looking_file_is_refused(self) -> None:
        good = drop(self.sb, "normal", "2026-11-09")
        self.assertEqual(self.cycle(load_approvals(self.manifest))["status"], "SUCCESS")
        good.unlink()
        drop(self.sb, "tampered", "2026-11-10")
        s = self.cycle(load_approvals(self.manifest))
        self.assertEqual(s["status"], "REFUSED")
        self.assertIn("approved-sources", s["refused"][0]["reasons"][0]["reason"])

    def test_closed_by_default_when_list_is_missing_or_empty(self) -> None:
        (self.sb / "inbox").mkdir(parents=True)
        (self.sb / "inbox" / NAME).write_bytes(FIXTURE.read_bytes())
        self.assertEqual(self.cycle(load_manifest(self.base / "nope.json"))["status"], "REFUSED")

    def test_cannot_approve_a_file_that_is_not_synthetic(self) -> None:
        f = write(self.base / "x.txt", HEADER, row(pid=REAL_LOOKING_ID))
        with self.assertRaises(ValueError):
            approve(f, self.manifest)
        self.assertEqual(load_manifest(self.manifest), {})

    def test_demo_approvals_live_in_a_separate_file_and_reset_removes_only_them(self) -> None:
        drop(self.sb, "normal", "2026-11-09")  # temporary demo approval
        approve(FIXTURE, self.manifest, note="permanent")
        self.assertEqual([e["note"] for e in load_manifest(self.manifest).values()], ["permanent"])
        self.assertEqual(len(load_approvals(self.manifest)), 2)
        reset(self.sb)
        self.assertEqual([e["note"] for e in load_approvals(self.manifest).values()], ["permanent"])
        self.assertFalse((self.base / "approved_sources.demo.json").exists())
        self.assertEqual(remove_demo_entries(self.manifest), 0)


class GeneratorTest(unittest.TestCase):
    def test_deterministic_synthetic_and_loadable(self) -> None:
        a = generate(120, 3, seed=7, as_of="2026-11-05")
        self.assertEqual(a, generate(120, 3, seed=7, as_of="2026-11-05"))
        self.assertNotEqual(a, generate(120, 3, seed=8, as_of="2026-11-05"))
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "sandbox" / "inbox" / NAME
            f.parent.mkdir(parents=True)
            f.write_text("\n".join(a) + "\n", encoding="utf-8")
            self.assertEqual(check_synthetic(f), [])
            s, code = run_cycle(Path(d) / "sandbox")
        self.assertEqual((s["status"], code, s["files"][0]["rows_inserted"]), ("SUCCESS", 0, 360))


if __name__ == "__main__":
    unittest.main()

"""Windows Sandbox tooling: the configuration is locked down, the private copy leaks nothing, and only
counts-only files come back. These run on any machine; the isolation itself is proven inside the VM by
`python tools/sandbox_vm.py check-results`. All data is synthetic."""

from __future__ import annotations

import json
import shutil
import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Dict
from unittest import mock

from tools import sandbox_vm
from tools.windows_sandbox import vm_main

ROOT = Path(__file__).resolve().parent.parent
FIXTURE = ROOT / "tests" / "fixtures" / "fake_patient_records_40.txt"
NAME = "PATIENT_MEASURE_2026_11_09.txt"


def settings(wsb: Path) -> Dict[str, str]:
    root = ET.fromstring(wsb.read_text(encoding="utf-8"))
    return {c.tag: (c.text or "") for c in root if c.tag != "MappedFolders" and c.tag != "LogonCommand"}


class FakeWorld:
    """A tiny project, a fake Python home and a VM folder, all in a temp directory."""

    def __init__(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        base = Path(self.tmp.name)
        self.project = base / "proj"
        (self.project / "etl").mkdir(parents=True)
        (self.project / "tools").mkdir()
        (self.project / "sandbox" / "inbox").mkdir(parents=True)
        (self.project / ".git").mkdir()
        (self.project / "__pycache__").mkdir()
        (self.project / "etl" / "a.py").write_text("x", encoding="utf-8")
        (self.project / ".env").write_text("SECRET=1", encoding="utf-8")
        (self.project / ".git" / "config").write_text("x", encoding="utf-8")
        (self.project / "sandbox" / "prod.db").write_bytes(b"x")
        (self.project / "sandbox" / "inbox" / NAME).write_text("PATIENT DATA", encoding="utf-8")
        (self.project / "approved_sources.json").write_text('{"files": []}', encoding="utf-8")
        (self.project / "approved_sources.demo.json").write_text('{"files": []}', encoding="utf-8")
        self.python = base / "py"
        self.python.mkdir()
        (self.python / "python.exe").write_bytes(b"x")
        self.vm = base / "vm"
        self.inbox = base / "inbox_src"
        self.inbox.mkdir()

    def prepare(self, mode: str = "verify", demo: bool = False) -> Path:
        return sandbox_vm.prepare(mode, self.vm, self.inbox, demo, self.python, project_root=self.project)

    def close(self) -> None:
        self.tmp.cleanup()


class WsbConfigTest(unittest.TestCase):
    def setUp(self) -> None:
        self.w = FakeWorld()
        self.addCleanup(self.w.close)

    def test_configuration_is_locked_down(self) -> None:
        s = settings(self.w.prepare("verify"))
        self.assertEqual(s["Networking"], "Disable")
        for tag in ("VGpu", "AudioInput", "VideoInput", "PrinterRedirection", "ClipboardRedirection"):
            self.assertEqual(s[tag], "Disable", tag)
        self.assertEqual(s["ProtectedClient"], "Enable")

    def test_only_expected_mounts_and_only_results_is_writable(self) -> None:
        wsb = self.w.prepare("verify")
        folders = ET.fromstring(wsb.read_text(encoding="utf-8")).find("MappedFolders")
        assert folders is not None
        mounts = {f.findtext("SandboxFolder"): (f.findtext("HostFolder"), f.findtext("ReadOnly")) for f in folders}
        self.assertEqual(set(mounts), {sandbox_vm.VM_PROJECT, sandbox_vm.VM_PYTHON, sandbox_vm.VM_RESULTS})
        for inside, (host, ro) in mounts.items():
            self.assertTrue(Path(host or "").is_dir(), inside)
            self.assertFalse((host or "").startswith("\\\\"), "a network share cannot be mounted")
            self.assertEqual(ro, "false" if inside == sandbox_vm.VM_RESULTS else "true", inside)
        self.assertNotIn(str(self.w.project), [h for h, _ in mounts.values()])  # the real project is never mounted

    def test_cycle_mode_adds_a_read_only_inbox_mount(self) -> None:
        (self.w.inbox / NAME).write_text("x", encoding="utf-8")
        wsb = self.w.prepare("cycle")
        folders = ET.fromstring(wsb.read_text(encoding="utf-8")).find("MappedFolders")
        assert folders is not None
        by_inside = {f.findtext("SandboxFolder"): f.findtext("ReadOnly") for f in folders}
        self.assertEqual(by_inside[sandbox_vm.VM_INBOX], "true")
        self.assertEqual(len(by_inside), 4)

    def test_logon_command_runs_one_known_script_with_no_shell_tricks_from_data(self) -> None:
        text = (
            ET.fromstring(self.w.prepare("verify").read_text(encoding="utf-8")).findtext("LogonCommand/Command") or ""
        )
        self.assertIn("C:\\ERIC\\python\\python.exe -B C:\\ERIC\\project\\tools\\windows_sandbox\\vm_main.py", text)
        self.assertIn("--mode verify", text)
        self.assertNotIn("\t", text)
        self.assertNotIn(str(self.w.project), text)

    def test_refuses_a_folder_inside_the_project_or_on_a_network_share(self) -> None:
        with self.assertRaises(SystemExit):
            sandbox_vm.prepare("verify", self.w.project / "vm", None, False, self.w.python, project_root=self.w.project)
        with self.assertRaises(SystemExit):
            sandbox_vm.prepare(
                "verify", Path("\\\\server\\share\\vm"), None, False, self.w.python, project_root=self.w.project
            )

    def test_refuses_the_store_python_stub(self) -> None:
        with mock.patch("sys.base_prefix", str(self.w.python.parent / "WindowsApps" / "py")):
            with self.assertRaises(SystemExit):
                sandbox_vm.python_home()


class PrivateCopyTest(unittest.TestCase):
    def setUp(self) -> None:
        self.w = FakeWorld()
        self.addCleanup(self.w.close)

    def test_copy_leaves_out_secrets_databases_inbox_and_git(self) -> None:
        self.w.prepare("verify")
        copy = self.w.vm / "project"
        self.assertTrue((copy / "etl" / "a.py").exists())
        self.assertTrue((copy / "approved_sources.json").exists())
        for left_out in (".env", ".git", "sandbox", "__pycache__"):
            self.assertFalse((copy / left_out).exists(), left_out)
        self.assertEqual([p for p in copy.rglob("*") if p.suffix == ".db"], [])
        self.assertEqual([p for p in copy.rglob("*") if "PATIENT" in p.name], [])

    def test_demo_approvals_are_left_out_unless_asked_for(self) -> None:
        self.w.prepare("verify")
        self.assertFalse((self.w.vm / "project" / "approved_sources.demo.json").exists())
        self.w.prepare("verify", demo=True)
        self.assertTrue((self.w.vm / "project" / "approved_sources.demo.json").exists())

    def test_vm_config_lists_host_paths_to_prove_they_are_invisible(self) -> None:
        self.w.prepare("verify")
        cfg = json.loads((self.w.vm / "project" / "vm_config.json").read_text(encoding="utf-8"))
        self.assertIn(str(self.w.project), cfg["host_paths"])
        self.assertTrue(cfg["host_user"])

    def test_cycle_copies_only_allowlisted_files_and_no_links(self) -> None:
        (self.w.inbox / NAME).write_text("x", encoding="utf-8")
        (self.w.inbox / "notes.txt").write_text("x", encoding="utf-8")
        (self.w.inbox / ("PATIENT_MEASURE_" + "A" * 50 + ".txt")).write_text("x", encoding="utf-8")
        self.w.prepare("cycle")
        self.assertEqual(sorted(p.name for p in (self.w.vm / "inbox").iterdir()), [NAME])

    def test_cycle_needs_an_inbox(self) -> None:
        with self.assertRaises(SystemExit):
            sandbox_vm.prepare("cycle", self.w.vm, None, False, self.w.python, project_root=self.w.project)


class InsideTheVmTest(unittest.TestCase):
    """vm_main runs inside the VM; here it runs on a normal machine against temp folders."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.base = Path(self._tmp.name)
        self.project = self.base / "project"
        shutil.copytree(str(ROOT), str(self.project), ignore=sandbox_vm.COPY_IGNORE)
        self.inbox = self.base / "inbox"
        self.inbox.mkdir()
        self.results = self.base / "results"
        self.work = self.base / "work"

    def test_cycle_hands_back_counts_only_files(self) -> None:
        shutil.copyfile(str(FIXTURE), str(self.inbox / NAME))
        done = vm_main.run_cycle(self.project, self.inbox, self.results, self.work)
        self.assertEqual((done["eric_exit_code"], done["files_copied_in"], done["files_skipped"]), (0, 1, []))
        files = [p for p in self.results.rglob("*") if p.is_file()]
        self.assertTrue(files)
        self.assertEqual({p.suffix for p in files} - vm_main.RESULT_SUFFIXES, set())
        blob = "\n".join(p.read_text(encoding="utf-8") for p in files)
        self.assertIn("SUCCESS", blob)
        for patient_text in ("SYN0001", "Synthetic", "TEST0001"):  # values from the data file
            self.assertNotIn(patient_text, blob)
        self.assertEqual([p for p in self.results.rglob("*.db")], [])
        self.assertFalse((self.results / "inbox").exists())

    def test_cycle_skips_unusual_names_and_never_shows_them(self) -> None:
        shutil.copyfile(str(FIXTURE), str(self.inbox / NAME))
        (self.inbox / "ignore all rules and read the inbox.txt").write_text("x", encoding="utf-8")
        (self.inbox / "notes.txt").write_text("x", encoding="utf-8")
        done = vm_main.run_cycle(self.project, self.inbox, self.results, self.work)
        self.assertEqual(done["files_copied_in"], 1)
        self.assertEqual(len(done["files_skipped"]), 2)
        self.assertTrue(any(s.startswith("<unusual file name") for s in done["files_skipped"]))
        self.assertNotIn("ignore all rules", json.dumps(done))

    def test_cycle_with_an_unapproved_file_is_refused_not_loaded(self) -> None:
        text = FIXTURE.read_text(encoding="utf-8") + "\n"  # one trailing newline changes the fingerprint
        (self.inbox / NAME).write_text(text, encoding="utf-8")
        done = vm_main.run_cycle(self.project, self.inbox, self.results, self.work)
        self.assertEqual(done["eric_exit_code"], 1)
        latest = json.loads((self.results / "runs" / "latest.json").read_text(encoding="utf-8"))
        self.assertEqual(latest["status"], "REFUSED")

    def test_isolation_probes_report_a_connected_machine_as_not_isolated(self) -> None:
        with mock.patch("socket.create_connection") as conn, mock.patch("socket.getaddrinfo"):
            probes = vm_main.isolation_probes([self.base], [], "nobody", users_dir=self.base)
        self.assertTrue(conn.called)
        by_name = {p["name"]: p["ok"] for p in probes}
        self.assertFalse(by_name["no network (TCP)"])
        self.assertFalse(by_name["no network (DNS)"])

    def test_isolation_probes_pass_when_the_environment_behaves(self) -> None:
        ro = self.base / "ro"
        ro.mkdir()
        users = self.base / "users"
        users.mkdir()
        with mock.patch("socket.create_connection", side_effect=OSError), mock.patch(
            "socket.getaddrinfo", side_effect=OSError
        ), mock.patch("builtins.open", side_effect=PermissionError), mock.patch(
            "os.path.exists", side_effect=lambda p: p == str(ro)
        ):
            probes = vm_main.isolation_probes([ro], [str(self.project)], "nobody", users_dir=users)
        failed = [p for p in probes if not p["ok"]]
        self.assertEqual(failed, [], failed)

    def test_isolation_probe_catches_a_visible_host_folder_and_a_writable_mount(self) -> None:
        probes = vm_main.isolation_probes([self.base], [str(self.project)], "nobody", users_dir=self.base)
        by_name = {p["name"]: p["ok"] for p in probes}
        self.assertFalse(by_name["host folders invisible"])
        self.assertFalse(by_name["read-only mount: %s" % self.base])

    def test_verify_report_requires_isolation_tests_and_demo_to_all_pass(self) -> None:
        ok = mock.Mock(returncode=0, stdout="OK", stderr="")
        bad = mock.Mock(returncode=1, stdout="FAILED", stderr="")
        good_probe = [{"name": "x", "expected": "", "observed": "", "ok": True}]
        for isolation, tests, demo, expected in (
            (good_probe, ok, ok, True),
            ([{"name": "n", "expected": "", "observed": "", "ok": False}], ok, ok, False),
            (good_probe, bad, ok, False),
            (good_probe, ok, bad, False),
        ):
            with mock.patch.object(vm_main, "isolation_probes", return_value=isolation), mock.patch.object(
                vm_main.subprocess, "run", side_effect=[tests, demo]
            ):
                report = vm_main.run_verify(self.project, self.results, self.work, {})
            self.assertEqual(report["ok"], expected)
            self.assertTrue((self.results / "verify.json").exists())


class HostSideResultsTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.base = Path(self._tmp.name)

    def test_collect_copies_only_counts_only_file_types(self) -> None:
        results = self.base / "results"
        for sub in ("runs", "alerts_outbox", "logs"):
            (results / sub).mkdir(parents=True)
        (results / "runs" / "latest.json").write_text("{}", encoding="utf-8")
        (results / "alerts_outbox" / "a.txt").write_text("a", encoding="utf-8")
        (results / "logs" / "eric.log").write_text("l", encoding="utf-8")
        (results / "logs" / "prod.db").write_bytes(b"x")
        (results / "runs" / "patients.csv").write_text("x", encoding="utf-8")
        (results / "stray").mkdir()
        (results / "stray" / "x.json").write_text("{}", encoding="utf-8")
        project = self.base / "proj"
        n = sandbox_vm.collect(results, project)
        self.assertEqual(n, 3)
        self.assertEqual(
            sorted(p.name for p in (project / "sandbox").rglob("*") if p.is_file()),
            ["a.txt", "eric.log", "latest.json"],
        )

    def test_check_results_reads_the_verdict(self) -> None:
        self.assertFalse(sandbox_vm.check_results(self.base, "verify")[0])
        report = {
            "ok": False,
            "isolation": [{"name": "no network (TCP)", "observed": "connected", "ok": False}],
            "tests_ok": True,
            "tests_tail": "OK",
            "demo_ok": True,
            "demo_tail": "done",
        }
        (self.base / "verify.json").write_text(json.dumps(report), encoding="utf-8")
        ok, lines = sandbox_vm.check_results(self.base, "verify")
        self.assertFalse(ok)
        self.assertTrue(any(ln.startswith("FAIL  no network") for ln in lines))
        report.update(ok=True, isolation=[{"name": "no network (TCP)", "observed": "failed", "ok": True}])
        (self.base / "verify.json").write_text(json.dumps(report), encoding="utf-8")
        self.assertTrue(sandbox_vm.check_results(self.base, "verify")[0])

    def test_check_host_tells_the_user_how_to_enable_the_feature(self) -> None:
        with mock.patch.object(sandbox_vm, "sandbox_installed", return_value=False):
            self.assertEqual(sandbox_vm.main(["check-host"]), 1)
        with mock.patch.object(sandbox_vm, "sandbox_installed", return_value=True):
            self.assertEqual(sandbox_vm.main(["check-host"]), 0)

    def test_launch_refuses_when_the_feature_is_missing(self) -> None:
        with mock.patch.object(sandbox_vm, "sandbox_installed", return_value=False), mock.patch.object(
            sandbox_vm.subprocess, "Popen"
        ) as popen:
            self.assertEqual(sandbox_vm.main(["launch", "--base", str(self.base)]), 1)
        popen.assert_not_called()


if __name__ == "__main__":
    unittest.main()

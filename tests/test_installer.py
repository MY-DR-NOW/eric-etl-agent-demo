"""VM installer pre-flight, rollback and backup-prune scripts: they parse, refuse the 12/10 mistake, and dry runs change nothing."""

import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from typing import List, Tuple

VM = Path(__file__).resolve().parent.parent / "vm"
PS = shutil.which("powershell") or shutil.which("pwsh")


def ps(script: str, args: List[str], cwd: Path) -> Tuple[int, str]:
    cmd = [str(PS), "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File", str(VM / script)] + args
    p = subprocess.run(cmd, cwd=str(cwd), stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=120)
    return p.returncode, p.stdout.decode("utf-8", "replace")


@unittest.skipIf(PS is None, "PowerShell is not available")
class ScriptsTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)
        self.target = self.base / "ERIC"
        self.target.mkdir()
        self.outside = self.base / "elsewhere"
        self.outside.mkdir()
        self.zip = self.outside / "eric.zip"
        self.zip.write_bytes(b"not a real zip")

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_all_scripts_parse(self) -> None:
        for name in ("install_eric_vm.ps1", "rollback_eric_vm.ps1", "prune_eric_backups.ps1"):
            cmd = (
                "$e=$null;$t=$null;[void][System.Management.Automation.Language.Parser]::ParseFile("
                f"'{VM / name}',[ref]$t,[ref]$e);if($e){{$e|ForEach-Object{{$_.Message}};exit 1}}"
            )
            p = subprocess.run(
                [str(PS), "-NoProfile", "-Command", cmd], stdout=subprocess.PIPE, stderr=subprocess.STDOUT
            )
            with self.subTest(script=name):
                self.assertEqual(p.returncode, 0, p.stdout.decode("utf-8", "replace"))

    def install_args(self, zip_path: Path) -> List[str]:
        return [
            "-Zip", str(zip_path), "-Sha256", "0" * 64, "-Target", str(self.target),
            "-Python", sys.executable, "-PreflightOnly",
        ]  # fmt: skip

    def test_refuses_when_powershell_is_inside_the_target(self) -> None:
        code, out = ps("install_eric_vm.ps1", self.install_args(self.zip), cwd=self.target)
        self.assertNotEqual(code, 0)
        self.assertIn("is inside", out)

    def test_refuses_when_the_zip_is_inside_the_target(self) -> None:
        inside = self.target / "eric.zip"
        inside.write_bytes(b"x")
        code, out = ps("install_eric_vm.ps1", self.install_args(inside), cwd=self.outside)
        self.assertNotEqual(code, 0)
        self.assertIn("zip is inside", out)

    def test_refuses_a_missing_zip_or_python(self) -> None:
        code, out = ps("install_eric_vm.ps1", self.install_args(self.outside / "none.zip"), cwd=self.outside)
        self.assertNotEqual(code, 0)
        self.assertIn("zip was not found", out)
        args = self.install_args(self.zip)
        args[args.index("-Python") + 1] = "no-such-python-xyz"
        code, out = ps("install_eric_vm.ps1", args, cwd=self.outside)
        self.assertNotEqual(code, 0)
        self.assertIn("Python was not found", out)

    def test_preflight_passes_from_outside_and_changes_nothing(self) -> None:
        (self.target / "keep.txt").write_text("x", encoding="utf-8")
        code, out = ps("install_eric_vm.ps1", self.install_args(self.zip), cwd=self.outside)
        self.assertEqual(code, 0, out)
        self.assertIn("pre-flight OK", out)
        self.assertEqual([p.name for p in self.target.iterdir()], ["keep.txt"])

    def test_rollback_dry_run_names_the_newest_backup_and_changes_nothing(self) -> None:
        for stamp in ("20261209_103340", "20261210_135409"):
            (self.base / f"ERIC.before_{stamp}").mkdir()
        before = sorted(p.name for p in self.base.iterdir())
        code, out = ps("rollback_eric_vm.ps1", ["-Target", str(self.target), "-DryRun"], cwd=self.outside)
        self.assertEqual(code, 0, out)
        self.assertIn("ERIC.before_20261210_135409", out)
        self.assertIn("Dry run", out)
        self.assertEqual(sorted(p.name for p in self.base.iterdir()), before)

    def test_rollback_refuses_inside_the_target_and_without_a_backup(self) -> None:
        code, out = ps("rollback_eric_vm.ps1", ["-Target", str(self.target), "-DryRun"], cwd=self.target)
        self.assertNotEqual(code, 0)
        self.assertIn("is inside", out)
        code, out = ps("rollback_eric_vm.ps1", ["-Target", str(self.target), "-DryRun"], cwd=self.outside)
        self.assertNotEqual(code, 0)
        self.assertIn("nothing to roll back to", out)

    def test_prune_lists_by_default_and_deletes_only_with_the_switch(self) -> None:
        names = ["ERIC.before_20261201_000000", "ERIC.before_20261205_000000", "ERIC.before_20261210_000000"]
        for n in names:
            (self.base / n).mkdir()
        code, out = ps("prune_eric_backups.ps1", ["-Target", str(self.target), "-Keep", "1"], cwd=self.outside)
        self.assertEqual(code, 0, out)
        self.assertIn("Nothing was deleted", out)
        self.assertTrue(all((self.base / n).exists() for n in names))
        code, out = ps(
            "prune_eric_backups.ps1", ["-Target", str(self.target), "-Keep", "1", "-Delete"], cwd=self.outside
        )
        self.assertEqual(code, 0, out)
        self.assertTrue((self.base / names[2]).exists())
        self.assertFalse((self.base / names[0]).exists())
        self.assertFalse((self.base / names[1]).exists())
        self.assertTrue(self.target.exists())  # the live folder is never a candidate

    def test_prune_refuses_keep_zero(self) -> None:
        code, out = ps("prune_eric_backups.ps1", ["-Target", str(self.target), "-Keep", "0"], cwd=self.outside)
        self.assertNotEqual(code, 0)
        self.assertIn("at least 1", out)


class TextTest(unittest.TestCase):
    def test_installer_runs_a_smoke_test_in_the_sandbox_only(self) -> None:
        text = (VM / "install_eric_vm.ps1").read_text(encoding="utf-8")
        self.assertIn("drill.py", text)
        self.assertIn("kill.py", text)
        self.assertNotIn("tools\\pulse.py", text)  # a real Pulse run would write the real history


if __name__ == "__main__":
    unittest.main()

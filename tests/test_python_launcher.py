"""Offline tests for wetax/python_launcher.py (automatic re-exec under Python 3.12)."""
import os
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from wetax import python_launcher as pl  # noqa: E402


class ReexecGuardTests(unittest.TestCase):
    def test_noop_when_guard_env_is_set(self):
        with patch.dict(os.environ, {"WETAX_NO_REEXEC": "1"}), \
                patch.object(sys, "version_info", (3, 14, 0, "final", 0)), \
                patch.object(pl.subprocess, "call") as call:
            pl.reexec_if_needed(__file__, log=lambda *_: None)
            call.assert_not_called()

    def test_noop_when_frozen_exe(self):
        with patch.dict(os.environ, {}, clear=False), \
                patch.object(sys, "frozen", True, create=True), \
                patch.object(sys, "version_info", (3, 14, 0, "final", 0)), \
                patch.object(pl.subprocess, "call") as call:
            os.environ.pop("WETAX_NO_REEXEC", None)
            pl.reexec_if_needed(__file__, log=lambda *_: None)
            call.assert_not_called()

    def test_noop_when_already_required_version(self):
        with patch.dict(os.environ, {}, clear=False), \
                patch.object(sys, "version_info", (3, 12, 0, "final", 0)), \
                patch.object(pl.subprocess, "call") as call:
            os.environ.pop("WETAX_NO_REEXEC", None)
            pl.reexec_if_needed(__file__, log=lambda *_: None)
            call.assert_not_called()

    def test_reexecs_with_found_interpreter_and_exits_with_child_code(self):
        logs = []
        with patch.dict(os.environ, {}, clear=False), \
                patch.object(sys, "version_info", (3, 14, 0, "final", 0)), \
                patch.object(pl, "find_python312", return_value=["fake-python"]), \
                patch.object(pl.subprocess, "call", return_value=7) as call:
            os.environ.pop("WETAX_NO_REEXEC", None)
            with self.assertRaises(SystemExit) as ctx:
                pl.reexec_if_needed(__file__, argv=["a", "b"], log=logs.append)
        self.assertEqual(ctx.exception.code, 7)
        args, kwargs = call.call_args
        self.assertEqual(args[0], ["fake-python", str(Path(__file__).resolve()), "a", "b"])
        self.assertEqual(kwargs["env"]["WETAX_NO_REEXEC"], "1")
        self.assertTrue(any("3.12" in line for line in logs))

    def test_stops_with_hint_when_312_and_uv_missing(self):
        logs = []
        with patch.dict(os.environ, {}, clear=False), \
                patch.object(sys, "version_info", (3, 14, 0, "final", 0)), \
                patch.object(pl, "find_python312", return_value=None), \
                patch.object(pl, "find_uv", return_value=None), \
                patch.object(pl.subprocess, "call") as call:
            os.environ.pop("WETAX_NO_REEXEC", None)
            with self.assertRaises(SystemExit) as ctx:
                pl.reexec_if_needed(__file__, log=logs.append)
            call.assert_not_called()
        self.assertEqual(ctx.exception.code, pl.EXIT_NO_UV)
        self.assertTrue(any("pip install uv" in line for line in logs))

    def test_creates_venv_with_uv_when_312_missing_then_reexecs(self):
        with patch.dict(os.environ, {}, clear=False), \
                patch.object(sys, "version_info", (3, 14, 0, "final", 0)), \
                patch.object(pl, "find_python312", return_value=None), \
                patch.object(pl, "create_venv", return_value=Path("C:/repo/.venv/Scripts/python.exe")) as cv, \
                patch.object(pl.subprocess, "call", return_value=0) as call:
            os.environ.pop("WETAX_NO_REEXEC", None)
            with self.assertRaises(SystemExit) as ctx:
                pl.reexec_if_needed(__file__, argv=[], log=lambda *_: None)
        self.assertEqual(ctx.exception.code, 0)
        cv.assert_called_once()
        self.assertEqual(call.call_args[0][0][0], str(Path("C:/repo/.venv/Scripts/python.exe")))

    def test_setup_failure_stops_with_exit_1(self):
        logs = []
        with patch.dict(os.environ, {}, clear=False), \
                patch.object(sys, "version_info", (3, 14, 0, "final", 0)), \
                patch.object(pl, "find_python312", return_value=None), \
                patch.object(pl, "create_venv", side_effect=RuntimeError("boom")), \
                patch.object(pl.subprocess, "call") as call:
            os.environ.pop("WETAX_NO_REEXEC", None)
            with self.assertRaises(SystemExit) as ctx:
                pl.reexec_if_needed(__file__, log=logs.append)
            call.assert_not_called()
        self.assertEqual(ctx.exception.code, pl.EXIT_SETUP_FAILED)
        self.assertTrue(any("boom" in line for line in logs))

    def test_module_reexec_uses_dash_m_and_repo_on_pythonpath(self):
        root = Path(tempfile.gettempdir()) / "wetax_repo"
        with patch.dict(os.environ, {}, clear=False), \
                patch.object(sys, "version_info", (3, 14, 0, "final", 0)), \
                patch.object(pl, "find_python312", return_value=["fake-python"]), \
                patch.object(pl.subprocess, "call", return_value=3) as call:
            os.environ.pop("WETAX_NO_REEXEC", None)
            with self.assertRaises(SystemExit) as ctx:
                pl.reexec_if_needed(module="wetax.headless", argv=["status"], log=lambda *_: None, root=root)
        self.assertEqual(ctx.exception.code, 3)
        args, kwargs = call.call_args
        self.assertEqual(args[0], ["fake-python", "-m", "wetax.headless", "status"])
        self.assertIn(str(root), kwargs["env"]["PYTHONPATH"].split(os.pathsep))


class VenvTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        (self.root / "requirements.txt").write_text("playwright\nopenpyxl\n", encoding="utf-8")

    def tearDown(self):
        self._tmp.cleanup()

    def _fake_run(self, calls, fail_at=None):
        def run(cmd, cwd=None, stdout=None):
            calls.append(cmd)
            if cmd[1:2] == ["venv"]:
                vpy = pl.venv_python(self.root)
                vpy.parent.mkdir(parents=True, exist_ok=True)
                vpy.write_text("", encoding="utf-8")
            return 1 if fail_at is not None and len(calls) == fail_at else 0
        return run

    def test_create_venv_runs_uv_venv_install_and_browser_then_marks_ready(self):
        calls = []
        vpy = pl.create_venv(self.root, uv=["uv"], log=lambda *_: None, run=self._fake_run(calls))
        self.assertEqual(vpy, pl.venv_python(self.root))
        self.assertEqual(calls[0], ["uv", "venv", "--clear", "--python", "3.12", str(self.root / ".venv")])
        self.assertEqual(calls[1], ["uv", "pip", "install", "--python", str(vpy), "-r", str(self.root / "requirements.txt")])
        self.assertEqual(calls[2], [str(vpy), "-m", "playwright", "install", "chromium"])
        self.assertTrue(pl.venv_ready(self.root))

    def test_failed_install_leaves_venv_not_ready(self):
        calls = []
        with self.assertRaises(RuntimeError):
            pl.create_venv(self.root, uv=["uv"], log=lambda *_: None, run=self._fake_run(calls, fail_at=2))
        self.assertTrue(pl.venv_python(self.root).exists())
        self.assertFalse(pl.venv_ready(self.root))
        self.assertNotIn([str(pl.venv_python(self.root))], pl._candidates(self.root))

    def test_ready_venv_is_first_candidate_and_changed_lists_unmark_ready(self):
        pl.create_venv(self.root, uv=["uv"], log=lambda *_: None, run=self._fake_run([]))
        self.assertEqual(pl._candidates(self.root)[0], [str(pl.venv_python(self.root))])
        (self.root / "uv-excludes.txt").write_text("opencv-python\n", encoding="utf-8")
        self.assertFalse(pl.venv_ready(self.root))
        pl.create_venv(self.root, uv=["uv"], log=lambda *_: None, run=self._fake_run([]))
        self.assertTrue(pl.venv_ready(self.root))
        (self.root / "requirements.txt").write_text("playwright\nopenpyxl\nrequests\n", encoding="utf-8")
        self.assertFalse(pl.venv_ready(self.root))

    def test_excludes_file_is_passed_to_uv(self):
        (self.root / "uv-excludes.txt").write_text("opencv-python\n", encoding="utf-8")
        calls = []
        pl.create_venv(self.root, uv=["uv"], log=lambda *_: None, run=self._fake_run(calls))
        self.assertEqual(calls[1][-2:], ["--excludes", str(self.root / "uv-excludes.txt")])

    def test_no_browser_step_without_playwright_requirement(self):
        (self.root / "requirements.txt").write_text("# none\n", encoding="utf-8")
        calls = []
        pl.create_venv(self.root, uv=["uv"], log=lambda *_: None, run=self._fake_run(calls))
        self.assertEqual(len(calls), 2)

    def test_create_venv_without_uv_raises_with_hint(self):
        with patch.object(pl, "find_uv", return_value=None):
            with self.assertRaises(FileNotFoundError) as ctx:
                pl.create_venv(self.root, log=lambda *_: None, run=self._fake_run([]))
        self.assertIn("pip install uv", str(ctx.exception))

    def test_repo_requirements_cover_ocr_and_browser(self):
        text = (pl.REPO_ROOT / "requirements.txt").read_text(encoding="utf-8")
        for name in ("playwright", "paddlepaddle", "paddleocr", "pypdfium2", "openpyxl"):
            self.assertIn(name, text)
        excludes = (pl.REPO_ROOT / "uv-excludes.txt").read_text(encoding="utf-8").splitlines()
        self.assertIn("opencv-python", excludes)


def _python314() -> list | None:
    try:
        probe = subprocess.run(["py", "-3.14", "-c", "print(1)"], capture_output=True, text=True, timeout=30)
        return ["py", "-3.14"] if probe.returncode == 0 else None
    except Exception:
        return None


_PROBE = """
import sys
from pathlib import Path
sys.path.insert(0, {repo!r})
import wetax.python_launcher as pl
root = Path({root!r})
orig = pl._candidates
# 3.14만 있는 새 PC 흉내: 직접 설치한 3.12는 못 본 척하고 이 폴더의 .venv만 본다.
pl._candidates = lambda r=None: [c for c in orig(r) if c[0].startswith(str(root))]
pl.reexec_if_needed(str(Path(__file__).resolve()), root=root, log=lambda m: print(m, file=sys.stderr))
print("RUNNING %d.%d" % sys.version_info[:2])
"""


class Only314SimulationTests(unittest.TestCase):
    """Python 3.14만 있는 새 PC 흉내(직접 설치한 3.12를 숨김)."""

    def _run_probe(self, root: Path, env: dict) -> subprocess.CompletedProcess:
        py314 = _python314()
        if py314 is None:
            self.skipTest("needs Python 3.14 (py -3.14)")
        script = root / "probe.py"
        script.write_text(_PROBE.format(repo=str(pl.REPO_ROOT), root=str(root)), encoding="utf-8")
        return subprocess.run(py314 + [str(script)], capture_output=True, text=True,
                              encoding="utf-8", errors="replace", timeout=900, env=env, cwd=str(root))

    def test_without_uv_stops_with_install_hint(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "requirements.txt").write_text("# none\n", encoding="utf-8")
            env = {k: v for k, v in os.environ.items() if k != "WETAX_NO_REEXEC"}
            env["PATH"] = os.pathsep.join(p for p in env.get("PATH", "").split(os.pathsep)
                                          if not (Path(p) / "uv.exe").exists())
            if _python314() and subprocess.run(["py", "-3.14", "-m", "uv", "--version"],
                                               capture_output=True).returncode == 0:
                self.skipTest("uv is installed into Python 3.14 itself")
            out = self._run_probe(root, env)
        self.assertEqual(out.returncode, pl.EXIT_NO_UV, out.stderr)
        self.assertIn("pip install uv", out.stderr)
        self.assertNotIn("RUNNING", out.stdout)

    @unittest.skipUnless(os.environ.get("WETAX_UV_E2E") == "1",
                         "set WETAX_UV_E2E=1 to let uv download a managed Python 3.12 (network)")
    def test_uv_downloads_312_and_reruns_inside_venv(self):
        uv = pl.find_uv()
        if uv is None or len(uv) != 1:
            self.skipTest("needs uv.exe")
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "requirements.txt").write_text("# none\n", encoding="utf-8")
            env = {k: v for k, v in os.environ.items() if k != "WETAX_NO_REEXEC"}
            env["PATH"] = str(Path(uv[0]).parent) + os.pathsep + env.get("PATH", "")
            env["UV_PYTHON_PREFERENCE"] = "only-managed"   # 직접 설치한 3.12를 쓰지 않고 uv가 받은 3.12만
            out = self._run_probe(root, env)
            ready = pl.venv_ready(root)
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertEqual(out.stdout.strip().splitlines()[-1], "RUNNING 3.12", out.stderr)
        self.assertTrue(ready)


class RealInterpreterTests(unittest.TestCase):
    def test_find_python312_reports_a_real_312_interpreter(self):
        cmd = pl.find_python312()
        if cmd is None:
            self.skipTest("Python 3.12 not installed on this machine")
        out = subprocess.run(cmd + ["-c", "import sys; print(sys.version_info[:2])"],
                             capture_output=True, text=True, timeout=30)
        self.assertEqual(out.stdout.strip(), "(3, 12)")

    def test_script_started_with_other_python_ends_up_on_312(self):
        cmd = pl.find_python312()
        other = None
        for candidate in (["py", "-3.14"], ["py", "-3.13"]):
            try:
                probe = subprocess.run(candidate + ["-c", "print(1)"], capture_output=True, text=True, timeout=30)
                if probe.returncode == 0:
                    other = candidate
                    break
            except Exception:
                continue
        if cmd is None or other is None:
            self.skipTest("needs 3.12 and another Python version installed")
        script = Path(__file__).resolve().parent / "_reexec_probe_tmp.py"
        script.write_text(textwrap.dedent(f"""
            import sys
            sys.path.insert(0, {str(Path(__file__).resolve().parents[1])!r})
            from wetax.python_launcher import reexec_if_needed
            reexec_if_needed(__file__, log=lambda *_: None)
            print("%d.%d" % sys.version_info[:2])
        """), encoding="utf-8")
        try:
            out = subprocess.run(other + [str(script)], capture_output=True, text=True, timeout=120)
        finally:
            script.unlink(missing_ok=True)
        self.assertEqual(out.stdout.strip().splitlines()[-1], "3.12", out.stderr)


if __name__ == "__main__":
    unittest.main()

"""Offline tests for wetax/python_launcher.py (automatic re-exec under Python 3.12)."""
import os
import subprocess
import sys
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

    def test_continues_on_current_interpreter_when_312_missing(self):
        logs = []
        with patch.dict(os.environ, {}, clear=False), \
                patch.object(sys, "version_info", (3, 14, 0, "final", 0)), \
                patch.object(pl, "find_python312", return_value=None), \
                patch.object(pl.subprocess, "call") as call:
            os.environ.pop("WETAX_NO_REEXEC", None)
            pl.reexec_if_needed(__file__, log=logs.append)
            call.assert_not_called()
        self.assertTrue(any("3.12" in line for line in logs))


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

"""Regression tests for plugin lifetime and Windows file locks."""

from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import Mock, patch

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import smoke


class CleanupTests(unittest.TestCase):
    def setUp(self):
        quiet = patch("builtins.print")
        quiet.start()
        self.addCleanup(quiet.stop)

    @staticmethod
    def locked(code=5):
        error = PermissionError(13, "Access denied", "plugin.exe")
        error.winerror = code
        return error

    def test_lock_released(self):
        profile = Mock()
        profile.cleanup.side_effect = [self.locked(), self.locked(32), None]
        with patch.object(smoke, "WIN", True), patch.object(smoke.time, "sleep"):
            smoke.cleanup_profile(profile)
        self.assertEqual(profile.cleanup.call_count, 3)

    def test_persistent_lock_fails(self):
        profile = Mock()
        profile.cleanup.side_effect = self.locked()
        with patch.object(smoke, "WIN", True), patch.object(smoke.time, "sleep"):
            with self.assertRaises(PermissionError):
                smoke.cleanup_profile(profile)
        self.assertEqual(profile.cleanup.call_count, 7)

    def test_other_errors_fail_immediately(self):
        profile = Mock()
        profile.cleanup.side_effect = self.locked(123)
        with patch.object(smoke, "WIN", True), self.assertRaises(PermissionError):
            smoke.cleanup_profile(profile)
        profile.cleanup.assert_called_once()


class ShutdownTests(unittest.TestCase):
    def test_stubborn_plugin_and_unrelated_process(self):
        # The Windows smoke test uses the installed embedded interpreter.
        installed = Path(sys.executable).resolve().parents[1] / "bin"
        source = HERE.parent / "assets"
        sys.path.insert(0, str(installed if (installed / "windows_monitor.py").exists() else source))
        try:
            import windows_monitor
        except ModuleNotFoundError as e:
            if e.name == "psutil" and sys.platform != "win32":
                self.skipTest("psutil unavailable")
            raise
        psutil = windows_monitor.psutil
        sleeper = [sys.executable, "-c", "import time; time.sleep(45)"]
        # The fake plugin deliberately outlives its parent unless explicitly stopped.
        parent_code = (
            "import subprocess, time; "
            f"child = subprocess.Popen({sleeper!r}, stdout=subprocess.DEVNULL); "
            "print(child.pid, flush=True); time.sleep(45)"
        )
        other = psutil.Popen(sleeper)
        service = psutil.Popen([sys.executable, "-c", parent_code], stdout=subprocess.PIPE)
        plugin = None
        try:
            plugin = psutil.Process(int(service.stdout.readline()))
            windows_monitor.stop_services([service])
            self.assertIsNotNone(service.poll())
            self.assertFalse(plugin.is_running())
            self.assertIsNone(other.poll())
        finally:
            service.stdout.close()
            for proc in (plugin, service, other):
                if proc is not None and proc.is_running():
                    try:
                        proc.kill()
                        proc.wait(timeout=5)
                    except psutil.NoSuchProcess:
                        pass


if __name__ == "__main__":
    unittest.main()

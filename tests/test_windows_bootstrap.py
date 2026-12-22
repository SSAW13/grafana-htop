"""Exercise the SHA-256 command used by install.cmd without PowerShell modules."""

import hashlib
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
SCRIPT = (ROOT / "install.cmd").read_text(encoding="ascii")
POWERSHELL = shutil.which("powershell.exe" if os.name == "nt" else "pwsh")


class BootstrapTest(unittest.TestCase):
    def test_verify_before_extract(self):
        self.assertRegex(SCRIPT, r'set "PYTHON_SHA256=[0-9a-f]{64}"')
        self.assertNotIn("Get-FileHash", SCRIPT)
        self.assertNotIn("Expand-Archive", SCRIPT)
        verify = SCRIPT.index("powershell.exe ")
        extract = SCRIPT.index('tar.exe" -xf ')
        marker = SCRIPT.index('echo ok>"%RUNTIME%\\ready"')
        self.assertLess(verify, extract)
        self.assertLess(extract, marker)
        for pos in (verify, extract):
            self.assertTrue(SCRIPT[pos:].splitlines()[0].endswith("|| goto fail"))

    def test_hash_without_modules(self):
        if not POWERSHELL:
            if os.name == "nt":
                self.fail("Windows PowerShell is required")
            self.skipTest("pwsh is unavailable")
        command = re.search(r'-Command "([^"]+)" \|\| goto fail', SCRIPT)[1]
        with tempfile.TemporaryDirectory(prefix="htop test ") as folder:
            archive = Path(folder) / "runtime.zip"
            data = b"embedded runtime fixture"
            env = dict(
                os.environ, ARCHIVE=str(archive), PYTHON_SHA256=hashlib.sha256(data).hexdigest()
            )
            for content, valid in ((data, True), (data + b"!", False)):
                with self.subTest(valid=valid):
                    archive.write_bytes(content)
                    result = subprocess.run(
                        [
                            POWERSHELL,
                            "-NoProfile",
                            "-NonInteractive",
                            "-Command",
                            "$PSModuleAutoLoadingPreference='None'; " + command,
                        ],
                        env=env,
                        capture_output=True,
                        timeout=30,
                    )
                    if valid:
                        self.assertEqual(result.returncode, 0, result.stderr)
                    else:
                        self.assertNotEqual(result.returncode, 0)
                        self.assertIn(b"Python SHA256 mismatch", result.stderr)


if __name__ == "__main__":
    unittest.main()

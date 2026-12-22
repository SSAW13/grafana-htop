import io
import json
from pathlib import Path
import re
import sys
import tarfile
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import install


class InstallerTest(unittest.TestCase):
    def test_cpu_coverage(self):
        for windows in (True, False):
            for count in (1, 2, 8, 15, 16, 32, 128):
                with self.subTest(windows=windows, count=count):
                    d = json.loads(install.dashboard(count, windows, "Test"))
                    panels = {p["id"]: p for p in d["panels"]}
                    self.assertEqual(len(panels), 18 if count == 1 else 19)
                    ids = [
                        int(cpu)
                        for i in (7, 8)
                        if i in panels
                        for t in panels[i]["targets"]
                        for cpu in re.search(r'cpu=~"([^"]+)"', t["expr"])[1].split("|")
                    ]
                    self.assertEqual(ids, list(range(count)))
                    self.assertEqual(panels[13]["datasource"]["uid"], "local-pids")
                    if windows:
                        expressions = " ".join(
                            t["expr"] for p in panels.values() for t in p["targets"]
                        )
                        for unsupported in ("hwmon", "node_load", "device=~"):
                            self.assertNotIn(unsupported, expressions)

    def test_manifest(self):
        for name in ("versions.json", "windows.json"):
            for spec in json.loads(install.read(install.SRC / name)).values():
                self.assertRegex(spec["url"], r"^https://")
                self.assertRegex(spec["sha256"], r"^[0-9a-f]{64}$")

    def test_bad_checksum_rejected(self):
        with tempfile.TemporaryDirectory() as folder, patch("install.subprocess.run"):
            path = Path(folder) / "tampered"
            path.write_bytes(b"bad")
            with self.assertRaisesRegex(ValueError, "SHA-256"):
                install.download({"url": "https://example.invalid/test", "sha256": "0" * 64}, path)

    def test_offline_never_falls_back_to_download(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "packages").mkdir()
            archive = root / "packages/sample.tar.gz"
            content = b"fixture"
            spec = {"url": "https://example.invalid/sample.tar.gz",
                    "sha256": install.hashlib.sha256(content).hexdigest()}
            with (
                patch.object(install, "OFFLINE", True),
                patch.object(install, "SRC", root),
                patch.object(install, "download") as download,
            ):
                with self.assertRaises(ValueError):
                    install.package_archive(spec, root)
                archive.write_bytes(b"corrupt")
                with self.assertRaises(ValueError):
                    install.package_archive(spec, root)
                archive.write_bytes(content)
                self.assertEqual(install.package_archive(spec, root), archive)
                download.assert_not_called()

    def test_archive_layout(self):
        # Exercise the actual tar commands on small fixtures, without the network.
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            tmp = root / "stage"
            tmp.mkdir()
            (root / "config").mkdir()
            (root / "config/prometheus.yml").touch()
            specs = json.loads(install.read(install.SRC / "versions.json"))
            for name, spec in specs.items():
                filename = spec["url"].rsplit("/", 1)[1]
                prefix = "grafana-13.4.1" if name == "grafana" else filename.removesuffix(".tar.gz")
                with tarfile.open(tmp / filename, "w:gz") as tar:
                    for member in list(spec["binaries"]) + (
                        ["grafana/conf/defaults.ini", "grafana/public/build/app"]
                        if name == "grafana"
                        else []
                    ):
                        data = b"#!/bin/sh\nexit 0\n"
                        info = tarfile.TarInfo(prefix + "/" + member.split("/", 1)[1])
                        info.mode = 0o755
                        info.size = len(data)
                        tar.addfile(info, io.BytesIO(data))
                        if member in spec["binaries"]:
                            spec["binaries"][member] = install.hashlib.sha256(data).hexdigest()
            (root / "versions.json").write_text(json.dumps(specs))
            with (
                patch.object(install, "SRC", root),
                patch.object(install, "APP", root / "app"),
                patch.object(install, "download"),
            ):
                self.assertEqual(
                    set(install.prepare(tmp)),
                    {"grafana", "bin/prometheus", "bin/promtool", "bin/node_exporter"},
                )


if __name__ == "__main__":
    unittest.main()

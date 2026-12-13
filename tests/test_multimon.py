"""Per-monitor integration fixtures. Never query the user's real monitor or registry."""
from base64 import b64encode
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import palette
import wallpaper_monitors as monitors


def protocol(entries, position=4, color=0x332211):
    def code(s):
        return "-" if s is None else b64encode(str(s).encode()).decode("ascii")
    lines = [f"INHUE_WP1\t{len(entries)}\t{position}\t{color}"]
    for name, bounds, path in entries:
        lines.append("\t".join([code(name), *map(str, bounds), code(path)]))
    return ("\r\n".join(lines)+"\r\n").encode("ascii")


class MultiMonitor(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.a = self.root / "海 岸.png"
        self.b = self.root / "second.png"
        pic = Image.new("RGB", (200, 100), "#FF0000")
        pic.paste("#0033FF", (100, 0, 200, 100))
        pic.save(self.a)
        Image.new("RGB", (64, 64), "#588000").save(self.b)
        self.rows = [("left", (-100, 0, 0, 100), self.b),
                     ("main", (0, 0, 100, 100), self.a)]

    def _source(self, rows, position=4):
        snap = monitors.parse_snapshot(protocol(rows, position))
        with patch.object(monitors, "snapshot", return_value=snap):
            return palette.source(False)

    def test_native_helper_protocol_selects_primary_and_coalesces_calls(self):
        # Dummy executable; subprocess itself is mocked even when running on Windows.
        exe = self.root / "WallpaperQuery.exe"
        exe.touch()
        result = SimpleNamespace(returncode=0, stdout=protocol(self.rows))
        with patch.object(palette, "ASSETS", self.root), patch.object(monitors, "_cached", None), \
                patch.object(sys, "platform", "win32"), \
                patch.object(subprocess, "CREATE_NO_WINDOW", 123, create=True), \
                patch.object(subprocess, "run", return_value=result) as run:
            wall = palette.source(False)
            self.assertEqual(wall.path, self.a)
            self.assertEqual(wall.desktop.primary.device, "main")
            self.assertEqual(wall.desktop.bounds, (-100, 0, 100, 100))
            self.assertIn("主屏", wall.source)
            self.assertEqual(len(wall.stamp()), 5)
            self.assertEqual(palette.source(False).stamp(), wall.stamp())
            run.assert_called_once_with([exe, "--monitors"], capture_output=True,
                                        creationflags=123, timeout=2)

    def test_span_uses_primary_slice_and_ignores_order(self):
        rows = [("left", (-100, 0, 0, 100), self.a), self.rows[1]]
        wall = self._source(rows, 5)
        self.assertEqual(wall.analysis_source().getextrema(), ((0, 0), (51, 51), (255, 255)))
        self.assertEqual(wall.stamp(), self._source(rows[::-1], 5).stamp())
        self.assertNotEqual(wall.stamp(), self._source(rows, 4).stamp())
        self.assertNotEqual(wall.stamp(), self._source([self.rows[1]], 5).stamp())

    def test_fill_center_stretch_portrait_and_negative_y(self):
        rows = [("above", (0, -200, 100, 0), self.b), ("main", (0, 0, 50, 100), self.a)]
        self.assertEqual(self._source(rows).analysis_source().size, (50, 100))
        self.assertEqual(self._source(rows, 0).analysis_source().size, (50, 100))
        self.assertEqual(self._source(rows, 2).analysis_source().size, (88, 176))
        self.assertEqual(self._source(rows, 3).analysis_source().size, (176, 88))

    def test_solid_background_does_not_load_old_transcoded_picture(self):
        wall = self._source([("primary", (0, 0, 1920, 1080), "")])
        self.assertIsNone(wall.path)
        self.assertEqual(wall.title, "#112233")
        self.assertEqual(wall.analysis_source().getpixel((0, 0)), (17, 34, 51))
        self.assertIn("scene", palette.palette(wall.analysis_source()))
        self.assertEqual(len(wall.stamp()), 5)

    def test_engine_precedence_and_failed_windows_probe(self):
        with patch("palette.engine_path", return_value=self.b), \
                patch("palette.engine_active", return_value=self.b), \
                patch.object(monitors, "snapshot", side_effect=AssertionError("ignored engine")):
            wall = palette.source(True)
            self.assertEqual(wall.source, "Wallpaper Engine")
            self.assertEqual(wall.analysis_source(), self.b)
        reg = MagicMock()
        reg.QueryValueEx.return_value = (str(self.a), 1)
        with patch.dict(sys.modules, winreg=reg):
            # Failed per-monitor call must not masquerade as a successful solid color.
            wall = self._source([self.rows[0], ("main", (0, 0, 20, 20), None)])
            self.assertEqual(wall.path, self.a)
            self.assertIn("兼容", wall.source)
            self.assertIsNone(wall.desktop)

    def test_timeout_and_corrupt_or_legacy_helper_fall_back(self):
        result = SimpleNamespace(returncode=0, stdout=b"old output")
        (self.root / "WallpaperQuery.exe").touch()
        reg = MagicMock()
        reg.OpenKey.side_effect = FileNotFoundError()
        trans = self.root / "Microsoft/Windows/Themes/TranscodedWallpaper"
        trans.parent.mkdir(parents=True)
        trans.write_bytes(self.b.read_bytes())
        with patch.dict(sys.modules, winreg=reg), patch.dict(os.environ, APPDATA=str(self.root)), \
                patch.object(sys, "platform", "win32"), patch.object(palette, "ASSETS", self.root), \
                patch.object(subprocess, "CREATE_NO_WINDOW", 123, create=True):
            for item in (result, subprocess.TimeoutExpired("probe", 2)):
                with patch.object(monitors, "_cached", None), \
                        patch.object(subprocess, "run", side_effect=[item]):
                    self.assertEqual(palette.source(False).path, trans)

    def test_invalid_geometry_and_remote_paths(self):
        for data in (b"", b"INHUE_WP1\t2\t4\t0\n", protocol([self.rows[0]]),
                     protocol([self.rows[1], self.rows[1]]),
                     protocol([("bad", (0, 0, 0, 100), "")]), protocol(self.rows, position=42)):
            with self.assertRaises(ValueError):
                monitors.parse_snapshot(data)
        with patch.object(Path, "is_file", side_effect=AssertionError("probed an invalid path")):
            for invalid in (None, "", "relative.png", "//server/wall.png", r"\\server\wall.png"):
                self.assertIsNone(monitors.usable_file(invalid))

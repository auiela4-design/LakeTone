"""Disk-level V1 checks on fixtures, never a claim about a running Terminal window."""
import errno
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import adapters
import discover
import palette
import scene
import sync
import targets as t
from fixtures import fixture_folder


class SceneIntegration(unittest.TestCase):
    def setUp(self):
        root = self.enterContext(fixture_folder())
        self.root = root
        self.enterContext(patch.multiple(adapters, USER=root, ROAM=root / "r", LOCAL=root / "l"))
        self.enterContext(patch.multiple(t, DATA=root / "data", CONFIG=root / "no-config.toml",
                                         TERMINAL=root / "terminal.json", high_contrast=lambda: False,
                                         reg_get=lambda *args: None))
        self.enterContext(patch("psutil.process_iter", return_value=[]))
        self.enterContext(patch("sync.frames.Frames"))
        self.opts = dict(t.DEFAULT, **{k: k == "terminal" for k in adapters.LABELS})
        self.opts.update(discover=False, prefer_engine=False)
        self.enterContext(patch.object(t, "prefs", side_effect=lambda: self.opts.copy()))
        self.enterContext(patch.object(sync, "fast_stamp", return_value=1))
        self.path = root / "wall.png"
        self.picture = Image.new("RGB", (96, 96), "#153C56")
        self.picture.paste("#FBC392", (0, 0, 96, 48))
        self.picture.save(self.path)
        wall = palette.Wallpaper(self.path, "Windows", "Sample")
        self.enterContext(patch("palette.source", return_value=wall))

    def asset(self, image=None):
        p = palette.palette(image or self.picture)
        asset = scene.ensure_asset(p, t.DATA / "scenes", size=(220, 128), variant="terminal")
        return dict(p, scene_asset=str(asset))

    def test_new_builtin_joins_stable_wallpaper_without_new_analysis_or_rewrites(self):
        with patch("sync.time.monotonic", return_value=100) as now:
            w = sync.Watcher()
            w.update()
            self.assertEqual(w.state["status"]["terminal"], "未找到配置")
            orig = {"profiles": {"list": [{"name": "Regular"}]}}
            t.write_json(t.TERMINAL, orig)
            with patch("palette.palette", side_effect=AssertionError("re-analyzed")), \
                    patch("scene.ensure_asset", side_effect=AssertionError("re-rendered")):
                now.return_value = 112
                w.update()
                doc = discover.parse(t.TERMINAL.read_text())
                defaults = doc["profiles"]["defaults"]
                self.assertEqual(defaults["colorScheme"], "Inhue")
                self.assertEqual(defaults["backgroundImage"], w.state["palette"]["scene_asset"])
                with Image.open(defaults["backgroundImage"]) as pic:
                    self.assertEqual(pic.size, (1440, 900))
                    pic.verify()
                self.assertIn("待确认", w.state["status"]["terminal"])
                with patch.object(t.Manager, "sync", side_effect=AssertionError("duplicate apply")):
                    now.return_value = 124
                    w.update()
            t.Manager().file_target("terminal", None)
            self.assertEqual(t.read_json(t.TERMINAL, {}), orig)

    def test_generated_scene_reaches_both_channels_preserving_profile_and_jsonc(self):
        body = """{
  // keep: a channel with two profiles
  "defaultProfile": "{PERSONAL}",
  "profiles": {
    "defaults": {"padding": "6", "colorScheme": "My scheme",},
    "list": [{"guid":"{REGULAR}"}, {"guid":"{PERSONAL}", "colorScheme":"My scheme",
              "backgroundImage":"mine.png", "commandline":"do-not-edit"}],
  },
  "schemes": [ /*keep*/ {"name":"My scheme","red":"#cc0000"}, // scheme note
  ],
  "actions": [],
}""".replace("\n", "\r\n")
        original = discover.parse(body)
        p = self.asset()
        for path in (t.TERMINAL, adapters.LOCAL / "Packages/OtherTerminal/LocalState/settings.json"):
            t.atomic(path, body.encode("utf-8-sig"))
        def run(theme):
            stable = t.Manager().file_target("terminal", theme)
            alt = discover.Discovery().scan(theme, {"discover":True}, True)
            self.assertEqual(len(alt), 1)
            return stable, next(iter(alt.values()))["status"]
        for st in run(p):
            self.assertIn("1 个配置有覆盖", st)
            self.assertNotIn("实时生效", st)
        paths = [t.TERMINAL, adapters.LOCAL / "Packages/OtherTerminal/LocalState/settings.json"]
        for path in paths:
            raw = path.read_bytes()
            self.assertTrue(raw.startswith(b"\xef\xbb\xbf"))
            self.assertIn(b"// scheme note\r\n", raw)
            self.assertIn(b"/*keep*/", raw)
            doc = discover.parse(raw.decode("utf-8-sig"))
            self.assertEqual(doc["profiles"]["list"], original["profiles"]["list"])
            self.assertEqual(doc["profiles"]["defaults"]["backgroundImage"], p["scene_asset"])
            self.assertEqual(doc["profiles"]["defaults"]["backgroundImageOpacity"], 1.0)
            self.assertEqual(doc["schemes"][0], original["schemes"][0])
        with patch.object(t, "atomic", side_effect=AssertionError("unchanged settings were rewritten")):
            for _ in range(10):
                run(p)
        run(self.asset(self.picture.transpose(Image.Transpose.ROTATE_90)))
        run(None)
        for path in paths:
            self.assertEqual(discover.parse(path.read_bytes().decode("utf-8-sig")), original)
            self.assertIn(b"// scheme note", path.read_bytes())
        self.assertFalse(t.Manager().state)

    def test_unowned_background_and_nullable_scheme_are_not_taken_over(self):
        initial = {"profiles": {"defaults": {"colorScheme": None, "backgroundImage": "mine.png",
                                             "backgroundImageOpacity": 0.5}, "list": []}}
        t.write_json(t.TERMINAL, initial)
        st = t.Manager().file_target("terminal", self.asset())
        current = t.read_json(t.TERMINAL, {})["profiles"]["defaults"]
        self.assertIn("保留原背景", st)
        self.assertEqual(current, dict(initial["profiles"]["defaults"], colorScheme="Inhue"))
        t.Manager().file_target("terminal", None)
        self.assertEqual(t.read_json(t.TERMINAL, {}), initial)

    def test_individual_manual_changes_survive_rollback(self):
        t.write_json(t.TERMINAL, {"profiles": {"list": []}})
        p = self.asset()
        t.Manager().file_target("terminal", p)
        cfg = t.read_json(t.TERMINAL, {})
        cfg["profiles"]["defaults"].update(backgroundImage="user.png", padding="8")
        t.write_json(t.TERMINAL, cfg)
        self.assertIn("保留", t.Manager().file_target("terminal", self.asset(self.picture.rotate(90))))
        self.assertEqual(cfg, t.read_json(t.TERMINAL, {}))
        self.assertIn("保留", t.Manager().file_target("terminal", None))
        self.assertEqual(t.read_json(t.TERMINAL, {}),
                         {"profiles": {"list": [], "defaults": {"backgroundImage": "user.png", "padding": "8"}}})
        self.assertFalse(t.Manager().state)

    def test_failed_asset_and_failed_write_leave_previous_version_recoverable(self):
        initial = {"profiles": {"list": []}}
        t.write_json(t.TERMINAL, initial)
        w = sync.Watcher()
        w.update()
        saved = t.TERMINAL.read_bytes()
        ledger = t.Manager().state
        another = self.asset(self.picture.rotate(90))
        with patch("scene.ensure_asset", side_effect=OSError(errno.ENOSPC, "full")):
            with self.assertRaisesRegex(RuntimeError, "空间不足"):
                w.commit(another, w.state)
        self.assertEqual(t.TERMINAL.read_bytes(), saved)
        self.assertEqual(t.Manager().state, ledger)
        real = t.atomic
        def fail(path, *args, **kwargs):
            if path == t.TERMINAL:
                raise PermissionError("locked")
            real(path, *args, **kwargs)
        with patch.object(t, "atomic", side_effect=fail), self.assertRaises(PermissionError):
            t.Manager().file_target("terminal", another)
        self.assertEqual(t.Manager().state, ledger)
        self.assertEqual(t.TERMINAL.read_bytes(), saved)
        t.Manager().file_target("terminal", None)
        self.assertEqual(t.read_json(t.TERMINAL, {}), initial)

    def test_missing_scene_and_invalid_settings_are_not_silently_accepted(self):
        t.write_json(t.TERMINAL, {"profiles": {"list": []}})
        raw = t.TERMINAL.read_bytes()
        p = self.asset()
        with self.assertRaises(OSError):
            t.Manager().file_target("terminal", dict(p, scene_asset=str(self.root / "missing.png")))
        self.assertEqual(t.TERMINAL.read_bytes(), raw)
        bad = '{"profiles":{"list":[], "defaults":{}, "defaults":{}}}'
        t.atomic(t.TERMINAL, bad)
        with self.assertRaises(ValueError):
            t.Manager().file_target("terminal", p)
        self.assertEqual(t.TERMINAL.read_text(), bad)
        self.assertFalse(t.Manager().state)

    def test_new_unrecognized_candidates_are_read_only_then_rechecked(self):
        w = sync.Watcher()
        w.options["discover"] = True
        p = self.asset()
        missing = adapters.ROAM / "Code/User/settings.json"
        missing.parent.mkdir(parents=True)
        unknown = adapters.ROAM / "OtherProduct/User/settings.json"
        malformed = adapters.ROAM / "Cursor/User/settings.json"
        t.atomic(unknown, '{"editor.size":12}')
        t.atomic(malformed, '{')
        for moment in (100, 130):
            with patch("sync.time.monotonic", return_value=moment):
                w.scan_profiles(p, False)
            by_name = {row["name"]: row for row in w.profiles.values()}
            self.assertEqual(len(by_name), 3)
            self.assertTrue(all(row["kind"] == "pending" for row in by_name.values()))
            self.assertIn("保存用户设置", by_name["Code"]["status"])
            self.assertIn("未确认主题接口", by_name["OtherProduct"]["status"])
            self.assertIn("格式或权限", by_name["Cursor"]["status"])
            self.assertEqual(unknown.read_text(), '{"editor.size":12}')
            self.assertFalse(missing.exists())
            self.assertEqual(malformed.read_text(), '{')
            self.assertFalse(t.Manager().state)
        t.atomic(missing, '{}')
        with patch("sync.time.monotonic", return_value=160):
            w.scan_profiles(p, False)
        row = next(r for r in w.profiles.values() if r["name"]=="Code")
        self.assertEqual(row["kind"], "editor")
        self.assertIn(discover.FIELD, t.read_json(missing, {}))
        w.scan_profiles(None, True)
        self.assertEqual(t.read_json(missing, {}), {})

    def test_concurrent_edit_preserves_prior_receipt_and_remains_reversible(self):
        p = self.asset()
        other = self.asset(self.picture.rotate(90))
        t.write_json(t.TERMINAL, {"profiles": {"list": []}})
        t.Manager().file_target("terminal", p)
        ledger = t.Manager().state
        real = t.atomic
        def race(path, *args, **kwargs):
            if path == t.TERMINAL:
                path.write_bytes(path.read_bytes().replace(b"{", b'{"user":123,', 1))
            real(path, *args, **kwargs)
        with patch.object(t, "atomic", side_effect=race), self.assertRaises(RuntimeError):
            t.Manager().file_target("terminal", other)
        self.assertEqual(t.Manager().state, ledger)
        t.Manager().file_target("terminal", None)
        self.assertEqual(t.read_json(t.TERMINAL, {}), {"user":123, "profiles": {"list":[]}})

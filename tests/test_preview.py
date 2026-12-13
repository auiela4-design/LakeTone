"""Offline first-run and Terminal preview tests. No real WT or desktop access."""
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import MagicMock, patch

from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import adapters
import app_catalog
import main
import palette
import preview
import scene
import sync
import targets as t
import terminal_preview as term
from fixtures import fixture_folder


class PreviewTests(unittest.TestCase):
    def setUp(self):
        self.home = self.enterContext(fixture_folder())
        base = self.home / "Inhue"
        self.enterContext(patch.multiple(t, HOME=base, DATA=base / "data",
                                TERMINAL=self.home / "settings.json", high_contrast=lambda:False,
                                reg_get=lambda *args:None))
        self.enterContext(patch.multiple(adapters, USER=self.home,
                                ROAM=self.home / "r", LOCAL=self.home / "l"))
        self.enterContext(patch.object(term, "SIZE", (180, 120)))
        self.enterContext(patch("psutil.process_iter", return_value=[]))
        self.enterContext(patch("sync.frames.Frames"))
        self.enterContext(patch("app_catalog.registrations", return_value=({}, False)))
        self.image = Image.new("RGB", (84, 84), "#E98C2B")
        self.image.paste("#0D263F", (8, 0, 39, 84))
        self.wall = self.home / "sample.png"
        self.image.save(self.wall)
        self.p = palette.palette(self.image)
        self.pic = scene.render(self.p, term.SIZE, "terminal")
        self.raw = ('{\r\n // personal preferences\r\n "defaultProfile":"my-id",'
                    ' "profiles":{"defaults":{"backgroundImage":"old.png","fontSize":17},'
                    ' "list":[{"name":"入画效果测试","colorScheme":"Inhue Preview Test",},]},'
                    ' "schemes":[{"name":"Inhue Preview Test"}],\r\n}').encode("utf-8-sig")
        t.TERMINAL.write_bytes(self.raw)

    def test_double_click_never_wakes_old_copy_or_enters_global_sync_without_consent(self):
        with patch.object(sys, "argv", ["Inhue.exe"]), patch("main.instance", return_value=None) as resident, \
                patch("main.preview.open_gallery", return_value=False) as gallery, \
                patch("main.sync.configure_log") as log, patch("main.t.migrate_legacy") as migrate, \
                patch("main.sync.Watcher") as watcher, patch("main.C.windll"):
            main.main()
            gallery.assert_called_once()
            resident.assert_not_called()
            log.assert_not_called()
            migrate.assert_not_called()
            watcher.assert_not_called()
            gallery.return_value = True
            main.main()
            resident.assert_called_once()
            gallery.reset_mock()
            for flag in ("--resident", "--background"):
                with patch.object(sys, "argv", ["Inhue.exe", flag]):
                    main.main()
            gallery.assert_not_called()

    def test_memory_only_study_and_export_without_overwrite(self):
        with patch("palette.source", return_value=palette.Wallpaper(self.wall, "Wallpaper Engine", "Preview")):
            result = preview.generate()
        self.assertFalse(t.HOME.exists())
        self.assertIn("静态", result.source)
        self.assertEqual(result.original.size, self.image.size)
        self.assertEqual(result.master.size, (1920, 1080))
        self.assertEqual(result.terminal.size, term.SIZE)
        out = self.home / "作品.png"
        preview.save_image(result.master, out)
        with Image.open(out) as saved:
            self.assertEqual(result.master.tobytes(), saved.tobytes())
        with self.assertRaises(FileExistsError):
            preview.save_image(result.terminal, out)
        with self.assertRaises(ValueError):
            preview.save_image(result.terminal, self.home / "settings.json")
        self.assertEqual(t.TERMINAL.read_bytes(), self.raw)
        self.assertFalse(t.DATA.exists())

    def test_preview_cancel_and_launch_result_are_truthful(self):
        studio = preview.Studio.__new__(preview.Studio)
        studio.busy = False
        studio.feedback = MagicMock()
        studio.root = MagicMock()
        studio.study = preview.Study("Test", self.image, self.p, self.image, self.pic)
        studio.draw = MagicMock()
        with patch("preview.messagebox.askokcancel", return_value=False) as confirm, \
                patch("preview.terminal.launch", return_value=False) as launch:
            studio.apply()
            self.assertFalse(term.fragment_path().exists())
            launch.assert_not_called()
            confirm.return_value = True
            studio.apply()
            self.assertTrue(term.fragment_path().exists())
            self.assertIn("未能自动打开", studio.feedback.configure.call_args.kwargs["text"])
            launch.return_value = True
            studio.apply()
            self.assertIn("待确认", studio.feedback.configure.call_args.kwargs["text"])
            studio.remove()
            self.assertFalse(term.fragment_path().exists())

    def test_dedicated_fragment_uses_exact_image_does_not_touch_disabled_or_existing_settings(self):
        t.write_json(t.DATA / "options.json", {"terminal":False})
        t.write_json(t.DATA / "original.json", {"unrelated":123})
        term.install(self.p, self.pic)
        payload = json.loads(term.fragment_path().read_bytes())
        self.assertEqual(len(payload["profiles"]), 1)
        profile, scheme = payload["profiles"][0], payload["schemes"][0]
        self.assertEqual(profile["name"], term.PROFILE)
        self.assertEqual(profile["colorScheme"], scheme["name"])
        self.assertNotIn("updates", profile)
        self.assertNotIn("defaultProfile", payload)
        self.assertEqual(scheme, dict(palette.terminal(self.p), name=term.SCHEME))
        with Image.open(profile["backgroundImage"]) as loaded:
            self.assertEqual(loaded.tobytes(), self.pic.tobytes())
        with patch.object(t, "atomic", side_effect=AssertionError("repeated write")):
            term.install(self.p, self.pic)
        self.assertTrue(term.remove())
        self.assertFalse(term.remove())
        self.assertEqual(t.TERMINAL.read_bytes(), self.raw)
        self.assertEqual(t.read_json(t.DATA / "original.json", {}), {"unrelated":123})
        self.assertEqual(t.read_json(t.DATA / "options.json", {}), {"terminal":False})

    def test_manual_changes_and_conflicts_preserved(self):
        term.install(self.p, self.pic)
        fragment = term.fragment_path()
        before = fragment.read_bytes()
        t.write_json(t.TERMINAL, {"profiles":{"list":[]}, "defaultProfile":term.GUID})
        with self.assertRaisesRegex(RuntimeError, "默认"):
            term.remove()
        self.assertEqual(fragment.read_bytes(), before)
        t.TERMINAL.write_bytes(self.raw)
        fragment.write_bytes(before + b" ")
        with self.assertRaisesRegex(RuntimeError, "保留"):
            term.install(self.p, self.pic)
        with self.assertRaisesRegex(RuntimeError, "保留"):
            term.remove()
        self.assertEqual(fragment.read_bytes(), before + b" ")

    def test_no_assumption_of_active_profile_no_automatic_creation_of_settings(self):
        for bad in [{"profiles":{"list":[{"name":term.PROFILE}]}},
                    {"profiles":{"list":[]}, "disabledProfileSources":[term.APP]},
                    {"profiles":{}, "schemes":[{"name":term.SCHEME}]}]:
            t.write_json(t.TERMINAL, bad)
            with self.assertRaises(RuntimeError):
                term.install(self.p, self.pic)
        t.TERMINAL.unlink()
        with self.assertRaisesRegex(RuntimeError, "请先打开"):
            term.install(self.p, self.pic)
        self.assertFalse(t.TERMINAL.exists())
        self.assertFalse(term.fragment_path().exists())
        with patch.object(t, "high_contrast", return_value=True), self.assertRaisesRegex(RuntimeError,"高对比度"):
            term.install(self.p, self.pic)

    def test_failed_update_preserves_removal_of_previous_fragment(self):
        term.install(self.p, self.pic)
        before = term.fragment_path().read_bytes()
        with self.assertRaisesRegex(RuntimeError, "不一致"):
            term.install(self.p, self.image)
        other = palette.palette(self.image.rotate(90))
        pic = scene.render(other, term.SIZE, "terminal")
        actual = t.atomic
        def fail(path, *args, **kwargs):
            if path == term.fragment_path():
                raise PermissionError("locked")
            return actual(path, *args, **kwargs)
        with patch.object(t, "atomic", side_effect=fail), self.assertRaises(PermissionError):
            term.install(other, pic)
        self.assertEqual(term.fragment_path().read_bytes(), before)
        self.assertTrue(term.remove())
        self.assertEqual(t.TERMINAL.read_bytes(), self.raw)

    def test_launch_requires_verified_windows_app_alias(self):
        with patch("terminal_preview._app_alias", return_value=False) as alias, \
                patch("terminal_preview.subprocess.Popen") as popen:
            self.assertFalse(term.launch())
            popen.assert_not_called()
            alias.return_value = True
            self.assertTrue(term.launch())
            args = popen.call_args.args[0]
            self.assertTrue(Path(args[0]).is_absolute())
            self.assertEqual(args[1:], ["-w","new","new-tab","-p",term.PROFILE])
            self.assertFalse(popen.call_args.kwargs["shell"])

    def test_unchanged_wallpaper_rescan_only_picks_up_newly_ready_targets(self):
        w = sync.Watcher()
        w.options.update({k:False for k in adapters.LABELS})
        w.options.update(discover=True, paused=False)
        w.state = {"palette":self.p}
        w.scan_profiles(self.p, True)
        self.assertFalse(w.profiles)
        path = adapters.ROAM / "Code/User/settings.json"
        t.write_json(path,{})
        with patch.object(t.Manager, "sync", side_effect=AssertionError("global sync")), \
                patch.object(palette, "palette", side_effect=AssertionError("new analysis")):
            w.change("rescan", None)
            self.assertIn("重查", w.updates.queue[-1]["notice"])
            self.assertIn("workbench.colorCustomizations", t.read_json(path,{}))
            before = path.stat().st_mtime_ns
            w.change("rescan", None)
            self.assertEqual(path.stat().st_mtime_ns, before)
        self.assertEqual(t.TERMINAL.read_bytes(), self.raw)

    def test_terminal_switch_does_not_force_other_apps(self):
        w = sync.Watcher()
        w.options.update(terminal=False, paused=False)
        w.last = [1]
        w.state = {"palette":self.p}
        with patch.object(t.Manager, "sync", return_value={"terminal":"已同步"}) as sync_only, \
                patch.object(w, "update", side_effect=AssertionError("broad update")):
            w.change("option", ("terminal", True))
            sync_only.assert_called_once_with(self.p,w.options,only={"terminal"})

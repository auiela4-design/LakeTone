"""Release entry point and upgrade/withdrawal regressions, isolated fixtures only."""
from pathlib import Path
import sys
import unittest
from unittest.mock import patch
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import adapters
import dialogs
import main
import palette
import preview
import scene
import sync
import targets as t
import terminal_preview as term
if __package__:
    from .fixtures import fixture_folder
else:
    from fixtures import fixture_folder


class ReleaseTests(unittest.TestCase):
    def setUp(self):
        self.root = self.enterContext(fixture_folder())
        self.enterContext(patch.multiple(t, HOME=self.root / "Inhue", DATA=self.root / "Inhue/data",
            CONFIG=self.root/"config.toml", TERMINAL=self.root / "wt.json",
            high_contrast=lambda: False, reg_get=lambda *a:None))
        self.enterContext(patch.multiple(adapters, USER=self.root, LOCAL=self.root, ROAM=self.root / "roam"))
        self.enterContext(patch("sync.frames.Frames"))
        self.enterContext(patch("psutil.process_iter", return_value=[]))
        self.enterContext(patch.object(term,"SIZE",(144,90)))
        self.p = palette.palette(Image.new("RGB",(60,60),"#326678"))
        self.pic = scene.render(self.p,term.SIZE,"terminal")

    def test_version_never_enters_gallery_or_resident(self):
        with patch.object(sys,"argv",["Inhue.exe","--version"]), patch("builtins.print") as out, \
                patch("main.instance") as resident, patch("preview.open_gallery") as show:
            main.main()
            out.assert_called_once_with("入画 · Inhue 1.3.0")
            self.assertEqual(dialogs.VERSION,"1.3.0")
            with patch.object(sys,"stdout",None), patch("main.messagebox.showinfo") as msg:
                main.main()
                msg.assert_called_once_with(dialogs.APP_TITLE,dialogs.PRODUCT)
            show.assert_not_called()
            resident.assert_not_called()
        self.assertFalse(t.HOME.exists())

    def test_duplicate_launch_does_not_silently_revive_preview(self):
        with patch("main.k32") as k, patch("main.C.get_last_error",return_value=183), \
                patch("main.messagebox.showinfo") as msg, patch.object(sys,"argv",["Inhue.exe","--resident"]):
            k.CreateEventW.return_value=4321
            k.OpenEventW.return_value=0
            self.assertIsNone(main.instance())
            self.assertIn("旧版托盘",msg.call_args.args[1])
            k.SetEvent.assert_not_called()
            k.CloseHandle.assert_called_once_with(4321)
            k.OpenEventW.return_value=5678
            self.assertIsNone(main.instance())
            k.SetEvent.assert_called_once_with(4321)
            with patch.object(sys,"argv",["Inhue.exe","--background"]):
                self.assertIsNone(main.instance())
            self.assertEqual(msg.call_count,1)
            self.assertEqual(k.SetEvent.call_count,1)

    def test_first_resident_exports_without_external_writes_or_discovery(self):
        t.prepare_resident()
        saved=t.read_json(t.DATA/"options.json",{})
        self.assertFalse(saved["paused"])
        self.assertTrue(all(saved[key] is False for key in (*adapters.LABELS,"discover","tint","app_mode")))
        t.TERMINAL.write_bytes(b'{"profiles":{"list":[]}}')
        w=sync.Watcher()
        with patch.object(w.discovery,"scan",side_effect=AssertionError("unsolicited discovery")), \
                patch.object(t,"reg_set",side_effect=AssertionError("system write")), \
                patch("sync.discover.browsers",side_effect=AssertionError("browser profiles")):
            w.commit(self.p,dict(title="example",source="Windows",path=""))
        self.assertFalse(t.Manager().state)
        self.assertEqual(t.TERMINAL.read_bytes(),b'{"profiles":{"list":[]}}')
        self.assertTrue((t.DATA/"tokens.json").is_file())
        self.assertTrue(Path(w.state["palette"]["scene_asset"]).is_file())
        self.assertEqual(w.state["status"]["terminal"],"已关闭")

    def test_upgrade_preserves_choices_and_does_not_enable_extra_targets(self):
        t.write_json(t.DATA/"options.json",{"terminal":True,"paused":False,"style":"muted","codex":False})
        t.write_json(t.DATA/"original.json",{"terminal":{"original":{},"last":{}}})
        before={f.name:f.read_bytes() for f in t.DATA.iterdir()}
        t.prepare_resident()
        w=sync.Watcher()
        self.assertTrue(w.options["terminal"])
        self.assertFalse(w.options["paused"])
        for key in ("windows","codex","discover","frames","tint"):
            self.assertFalse(w.options[key])
        self.assertEqual({f.name:f.read_bytes() for f in t.DATA.iterdir()},before)

    def test_receipts_without_preferences_never_trigger_automatic_restore(self):
        t.write_json(t.DATA/"original.json",{"windows":{"original":{},"last":{}}})
        t.prepare_resident()
        w=sync.Watcher()
        self.assertTrue(w.options["paused"])
        with patch.object(t.Manager,"sync",side_effect=AssertionError("automatic restoration")):
            w.update(force=True)

    def test_corrupt_preferences_block_resident_and_do_not_destroy_evidence(self):
        bad=b'{"terminal":"false"}'
        t.atomic(t.DATA/"options.json",bad)
        with patch.object(sys,"argv",["Inhue.exe","--resident"]),patch("main.instance",return_value=1), \
                patch("main.messagebox.showerror") as error,patch("sync.configure_log") as logs:
            main.main()
            self.assertIn("options.json",error.call_args.args[1])
            logs.assert_not_called()
        self.assertEqual((t.DATA/"options.json").read_bytes(),bad)
        t.write_json(t.DATA/"options.json",{"paused":True})
        t.write_json(t.DATA/"original.json",{"terminal":False})
        with self.assertRaises(ValueError):
            t.prepare_resident()

    def test_stale_cache_can_be_ignored_while_paused(self):
        t.write_json(t.DATA/"options.json",{"paused":True})
        for data in (b'{"palette":', b'{"palette":"outdated"}', b'{"status":{"terminal":false}}'):
            t.atomic(t.DATA/"status.json",data)
            w=sync.Watcher()
            self.assertEqual(w.state,{})
            self.assertTrue(w.options["paused"])

    def test_unpacked_terminal_and_preview_receipt_compatibility(self):
        path=self.root/"Microsoft/Windows Terminal/settings.json"
        t.atomic(path,'{ // unpackaged\n "profiles":{"list":[],},}')
        before=path.read_bytes()
        term.install(self.p,self.pic)
        fragment=term.fragment_path()
        old=fragment.read_bytes()
        self.assertTrue(term.remove())
        self.assertFalse(t.DATA.exists())
        self.assertEqual(path.read_bytes(),before)
        fragment.write_bytes(old)
        with self.assertRaisesRegex(RuntimeError,"保留"):
            term.remove()
        self.assertEqual(fragment.read_bytes(),old)

    def test_other_channel_reference_preserves_fragment(self):
        t.write_json(t.TERMINAL,{"profiles":{}})
        term.install(self.p,self.pic)
        path=self.root/"Microsoft/Windows Terminal/settings.json"
        t.write_json(path,{"profiles":{},"defaultProfile":term.GUID.strip("{}").upper()})
        with self.assertRaisesRegex(RuntimeError,"默认"):
            term.remove()
        self.assertTrue(term.fragment_path().exists())

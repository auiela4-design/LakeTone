"""Only sandboxed legacy files and mock startup paths are used in these tests."""
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"src"))
import main
import palette
import targets as t
if __package__:
    from .fixtures import fixture_folder
else:
    from fixtures import fixture_folder


class MigrationTests(unittest.TestCase):
    def setUp(self):
        root=self.enterContext(fixture_folder())
        self.old=root/"LakeTone"/"data"
        home=root/"Inhue"
        paths=patch.multiple(t,HOME=home,DATA=home/"data",TERMINAL=root/"terminal.json")
        paths.start()
        self.addCleanup(paths.stop)

    def test_clean_only_preview_jsonc(self):
        import terminal_theme as tt
        t.atomic(t.TERMINAL,'{// keep\n"profiles":{"defaults":{"colorScheme":"Inhue Preview Test"},'
                 '"list":[{"colorScheme":"Mine"},{"name":"p","colorScheme":"Inhue Preview Test"},]},'
                 '"schemes":[{"name":"Inhue Preview Test"},{"name":"Mine"},]}')
        self.assertTrue(tt.clear_legacy_preview(t.TERMINAL))
        self.assertFalse(tt.clear_legacy_preview(t.TERMINAL))
        text=t.TERMINAL.read_text()
        self.assertIn("// keep",text)
        self.assertEqual(tt.parse(text),{"profiles":{"defaults":{},"list":[{"colorScheme":"Mine"},{"name":"p"}]},
                                         "schemes":[{"name":"Mine"}]})

    def test_fresh_install_and_one_time_migration(self):
        self.assertFalse(t.migrate_legacy())
        self.assertFalse(t.HOME.exists())
        opts={"style":"fidelity","mode":"auto","paused":True,"excluded":["window/应用.exe"]}
        ledger={"windows":{"original":{"name":None},"last":{"name":[1,"原色"]}}}
        t.write_json(self.old/"options.json",opts)
        t.write_json(self.old/"original.json",ledger)
        t.write_json(self.old/"status.json",{"palette":"obsolete"})
        before={path.name:path.read_bytes() for path in self.old.iterdir()}
        self.assertTrue(t.migrate_legacy())
        self.assertEqual(set(p.name for p in t.DATA.iterdir()),{"options.json","original.json"})
        self.assertEqual(t.read_json(t.DATA/"options.json",{}),opts)
        self.assertEqual(t.Manager().state,ledger)
        self.assertEqual({p.name:p.read_bytes() for p in self.old.iterdir()},before)
        for path in t.DATA.iterdir():
            self.assertFalse(path.read_bytes().startswith(b"\xef\xbb\xbf"))
        t.write_json(t.DATA/"options.json",{"style":"muted"})
        self.assertFalse(t.migrate_legacy())
        self.assertEqual(t.prefs()["style"],"muted")

    def test_existing_data_never_overwritten(self):
        t.write_json(self.old/"original.json",{"terminal":{}})
        t.DATA.mkdir(parents=True)
        self.assertFalse(t.migrate_legacy())
        self.assertFalse(any(t.DATA.iterdir()))

    def test_invalid_or_linked_ledger_never_publishes_partial_preferences(self):
        t.write_json(self.old/"options.json",{"paused":True})
        ledger=self.old/"original.json"
        t.atomic(ledger,'{"incomplete":')
        with self.assertRaises(ValueError):
            t.migrate_legacy()
        self.assertFalse(t.DATA.exists())
        self.assertFalse(any(t.HOME.iterdir()))
        t.write_json(ledger,{})
        with patch.object(t,"linked",side_effect=lambda path:path==ledger):
            with self.assertRaises(OSError):
                t.migrate_legacy()
        self.assertFalse(t.DATA.exists())
        self.assertTrue(t.migrate_legacy())

    def test_self_test_does_not_migrate_or_read_live_preferences(self):
        with patch.object(sys,"argv",["Inhue.exe","--self-test"]),patch.object(main,"smoke") as smoke, \
             patch.object(t,"migrate_legacy") as migrate,patch.object(main.sync,"configure_log") as log:
            main.main()
            smoke.assert_called_once()
            migrate.assert_not_called()
            log.assert_not_called()
        self.assertFalse(t.HOME.exists())

    def install_legacy_terminal(self):
        scheme={"name":"LakeTone","background":"#345678"}
        record={"original":{"scheme":"Original","own":None},
                "last":{"scheme":"LakeTone","own":scheme}}
        t.write_json(self.old/"original.json",{"terminal":record})
        t.write_json(t.TERMINAL,{"profiles":{"defaults":{"colorScheme":"LakeTone","fontSize":15}},
                                 "schemes":[{"name":"Original"},scheme]})
        self.assertTrue(t.migrate_legacy())

    def assert_terminal_restored(self):
        self.assertEqual(t.read_json(t.TERMINAL,{}),
                         {"profiles":{"defaults":{"colorScheme":"Original","fontSize":15}},
                          "schemes":[{"name":"Original"}]})
        self.assertFalse(t.Manager().state)

    def test_restore_legacy_terminal_before_first_sync(self):
        self.install_legacy_terminal()
        t.Manager().file_target("terminal",None)
        self.assert_terminal_restored()

    def test_sync_legacy_terminal_then_restore_original(self):
        self.install_legacy_terminal()
        theme=palette.scheme({"seed":"#804050","mode":"dark"})
        t.Manager().file_target("terminal",theme)
        data=t.read_json(t.TERMINAL,{})
        self.assertEqual(data["profiles"]["defaults"]["colorScheme"],"Inhue")
        self.assertEqual(data["schemes"],[{"name":"Original"},palette.terminal(theme)])
        t.Manager().file_target("terminal",None)
        self.assert_terminal_restored()

    def test_protect_unmanaged_names_on_upgrade(self):
        self.install_legacy_terminal()
        cfg=t.read_json(t.TERMINAL,{})
        user_theme={"name":"Inhue","foreground":"#123456"}
        cfg["schemes"].append(user_theme)
        t.write_json(t.TERMINAL,cfg)
        result=t.Manager().file_target("terminal",palette.scheme({"seed":"#804050","mode":"dark"}))
        self.assertIn("同名",result)
        self.assertEqual(t.read_json(t.TERMINAL,{}),cfg)
        t.Manager().file_target("terminal",None)
        self.assertEqual(t.read_json(t.TERMINAL,{})["schemes"],[{"name":"Original"},user_theme])

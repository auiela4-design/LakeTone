"""Installation metadata is advisory only, independent of writable profiles."""
import sys
import unittest
from contextlib import nullcontext
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import app_catalog as catalog


class FakeRegistry:
    HKEY_CURRENT_USER = 1
    HKEY_LOCAL_MACHINE = 2
    KEY_READ = 0x20019
    KEY_QUERY_VALUE = 1
    KEY_WOW64_32KEY = 0x200
    KEY_WOW64_64KEY = 0x100

    def __init__(self):
        self.by_view = {}
        self.read = []
        self.visits = 0

    def OpenKey(self, root, key, reserved, access):
        if isinstance(root, int):
            assert key == catalog.UNINSTALL
            assert access in (self.KEY_READ | self.KEY_WOW64_32KEY,
                              self.KEY_READ | self.KEY_WOW64_64KEY)
            value = self.by_view.get((root, access & 0x300))
        else:
            assert access in (self.KEY_QUERY_VALUE | self.KEY_WOW64_32KEY,
                              self.KEY_QUERY_VALUE | self.KEY_WOW64_64KEY)
            value = root.get(key)
        if value is None:
            raise FileNotFoundError()
        if isinstance(value, Exception):
            raise value
        return nullcontext(value)

    def QueryInfoKey(self, root):
        return len(root), 0, 0

    def EnumKey(self, root, i):
        self.visits += 1
        return list(root.keys())[i]

    def QueryValueEx(self, item, key):
        self.read.append(key)
        if key not in item:
            raise FileNotFoundError()
        return item[key], 1


class AppCatalogTests(unittest.TestCase):
    def test_scopes_views_and_exclusions_are_read_only(self):
        reg = FakeRegistry()
        shared = {"Same": dict(DisplayName="A\npp", DisplayVersion="2", UninstallString="never",
                               QuietUninstallString="never", DisplayIcon="never", InstallLocation="never")}
        reg.by_view = {
            (1, 0x100): shared, (1, 0x200): shared,
            (2, 0x100): {"Same": dict(DisplayName="App"), "Patch": dict(DisplayName="Patch", ParentKeyName="App")},
            (2, 0x200): {"New": dict(DisplayName="新产品"), "Component": dict(DisplayName="OS", SystemComponent=1),
                         "Hidden": {}, "Too long": dict(DisplayName="A"*300), "Other": dict(DisplayName=42)},
        }
        records, partial = catalog.registrations(reg)
        self.assertFalse(partial)
        self.assertEqual(len(records), 3)
        self.assertEqual({(r.scope, r.name, r.version) for r in records.values()},
                         {("当前用户","App","2"),("计算机","App",""),("计算机","新产品","")})
        self.assertEqual(set(reg.read), {"DisplayName", "DisplayVersion", "SystemComponent", "ParentKeyName"})

    def test_bounded_access_and_partial_views(self):
        reg = FakeRegistry()
        reg.by_view = {(1,0x100):PermissionError(), (2,0x200):{
            "Unreadable":PermissionError(), "Okay":dict(DisplayName="Registered"), "Omitted":dict(DisplayName="Too late")}}
        with patch.object(catalog, "LIMIT_PER_VIEW", 2):
            result, partial = catalog.registrations(reg)
        self.assertEqual(reg.visits, 2)
        self.assertTrue(partial)
        self.assertEqual([row.name for row in result.values()], ["Registered"])

    def test_baseline_new_version_search_removal_and_disable(self):
        watcher = catalog.Catalog()
        a = catalog.Registration("当前用户", "App", "1")
        b = catalog.Registration("当前用户", "App", "2")
        z = catalog.Registration("计算机", "ZX", "100")
        snapshots = [({"a":a},False), ({"a":a,"z":z},False), ({"a":b,"z":z},False),
                     ({"z":z},False), ({},False), ({"a":a},False)]
        with patch.object(catalog,"registrations", side_effect=snapshots) as read:
            self.assertFalse(watcher.refresh(False, 0))
            self.assertTrue(watcher.refresh(True, 1))
            self.assertEqual(watcher.snapshot.changes,0)
            self.assertFalse(watcher.refresh(True, 30))
            self.assertTrue(watcher.refresh(True, 31))
            self.assertEqual(watcher.snapshot.rows[0], ("新发现",z))
            self.assertEqual(len(list(catalog.display_rows(watcher.snapshot, "zx"))),1)
            self.assertTrue(watcher.refresh(True, 61))
            self.assertEqual(watcher.snapshot.rows[0], ("版本变化",b))
            self.assertEqual(watcher.snapshot.changes,2)
            self.assertTrue(watcher.refresh(True, 91))
            self.assertEqual(watcher.snapshot.changes,1)
            self.assertTrue(watcher.refresh(True, 121))
            self.assertFalse(watcher.snapshot.rows)
            self.assertTrue(watcher.refresh(False, 130))
            self.assertIsNone(watcher.snapshot)
            self.assertTrue(watcher.refresh(True, 131))
            self.assertEqual(watcher.snapshot.changes,0)
            self.assertEqual(read.call_count,6)

    def test_partial_failure_does_not_mark_all_rows_as_new(self):
        watcher = catalog.Catalog()
        a = catalog.Registration("当前用户","Example")
        with patch.object(catalog,"registrations",side_effect=[({"a":a},False), PermissionError(), ({"a":a},False)]):
            watcher.refresh(True, 0)
            watcher.refresh(True, 31)
            self.assertTrue(watcher.snapshot.partial)
            watcher.refresh(True, 62)
            self.assertEqual(watcher.snapshot.changes,0)
            self.assertFalse(watcher.snapshot.partial)

    def test_watcher_refresh_does_not_publish_installed_names_to_disk_or_trigger_writes(self):
        import sync
        import targets as t
        from fixtures import fixture_folder
        root = self.enterContext(fixture_folder())
        self.enterContext(patch.multiple(t, DATA=root, prefs=lambda:dict(t.DEFAULT),
                                         high_contrast=lambda:False, reg_get=lambda *_:None))
        self.enterContext(patch("sync.frames.Frames"))
        self.enterContext(patch("sync.discover.browsers",return_value={}))
        app = catalog.Registration("计算机", "Metadata-only product")
        w = sync.Watcher()
        w.state={"palette":{"stub":True}}
        w.next_target_scan=200
        w.next_browser_scan=200
        with patch.object(w.discovery,"scan",return_value={}), \
                patch.object(catalog,"registrations",side_effect=[({},False),({"a":app},False)]) as read, \
                patch("sync.time.monotonic",return_value=100) as now, \
                patch.object(t,"write_json",side_effect=AssertionError("unexpected write")), \
                patch.object(t.Manager,"sync",side_effect=AssertionError("unexpected apply")):
            w.reconcile_apps(100)
            self.assertEqual(w.updates.get_nowait()["catalog"].changes,0)
            now.return_value=130
            w.reconcile_apps(130)
            view=w.updates.get_nowait()
            self.assertEqual(view["catalog"].rows,(("新发现",app),))
            self.assertFalse(view["discovered"])
            self.assertNotIn("catalog",w.state)
            w.options["discover"]=False
            now.return_value=160
            w.reconcile_apps(160)
            self.assertNotIn("catalog",w.updates.get_nowait())
            self.assertEqual(read.call_count,2)

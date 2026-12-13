"""Fresh, isolated regression cases for the 1.1.1 handoff."""
import sys, os, unittest
from pathlib import Path
from unittest.mock import patch
from PIL import Image
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"src"))
import targets as t, adapters as a, plugins, sync, palette, discover, scene
from fixtures import fixture_folder

class Delivery(unittest.TestCase):
    def setUp(self):
        root=self.enterContext(fixture_folder())
        self.enterContext(patch.multiple(a,USER=root,ROAM=root/'roam',LOCAL=root/'local'))
        self.enterContext(patch.multiple(t,DATA=root/'data',TERMINAL=root/'wt.json',
                                        high_contrast=lambda:False,reg_get=lambda *a:None))
        self.enterContext(patch("psutil.process_iter",return_value=[]))
        self.enterContext(patch("sync.frames.Frames"))
        self.enterContext(patch("app_catalog.observe",return_value=[]))
        self.enterContext(patch("app_catalog.registrations",return_value=({},False)))
        t.prepare_resident()
        self.p=palette.palette(Image.new("RGB",(90,60),"#214A80"))
        self.p["scene_asset"]=str(scene.ensure_asset(self.p,t.DATA/"scenes"))
        self.config=a.ROAM/"mintty/config"
        self.theme=self.config.parent/"themes/Inhue"
        t.atomic(self.config,"Other=yes\r\n")
        self.vault=root/"demo/.obsidian"
        self.css=self.vault/"snippets/inhue.css"
        self.key=plugins.Target(self.css.with_name("laketone.css")).key
        t.write_json(self.vault/"appearance.json",dict(enabledCssSnippets=["inhue"]))
        t.write_json(a.ROAM/"obsidian/obsidian.json",dict(vaults={"one":dict(path=str(self.vault.parent))}))
        self.opts=dict(scene_follow=True,discover=False,obsidian_vaults={self.key:True})

    def git(self,**kw):
        return t.Manager().sync(self.p,dict(dict(git=True,scene_follow=True),**kw),only={"git"})["git"]

    def test_theme_collision_precedes_missing_background(self):
        self.git(scene_follow=False)
        self.theme.write_bytes(b"local change")
        a.export_chromium(self.p,t.DATA/"Chromium")
        self.assertNotIn("Background=",self.config.read_text())
        result=self.git()
        self.assertNotIn("Background=",self.config.read_text())
        self.assertIn("themes/Inhue",result)
        self.assertIn("未写背景",result)

    def test_themefile_change_before_image_and_no_partial_theme(self):
        self.git(scene_follow=False)
        self.config.write_bytes(b"ThemeFile=Mine\r\n")
        before=self.theme.read_bytes()
        self.p=palette.palette(Image.new("RGB",(90,60),"#ff5511"))
        result=self.git()
        self.assertEqual(self.theme.read_bytes(),before)
        self.assertIn("ThemeFile",result)

    def test_failure_after_theme_is_compensated(self):
        real=t.atomic
        def fail(path,*args,**kwargs):
            if path==self.config:
                raise PermissionError("locked")
            return real(path,*args,**kwargs)
        with patch.object(t,"atomic",side_effect=fail):
            self.assertIn("失败",self.git())
        self.assertFalse(self.theme.exists())
        self.assertFalse(t.Manager().state)

    def test_deleted_background_is_not_new_consent(self):
        self.git()
        self.config.write_bytes(b"ThemeFile=Inhue\r\nOther=yes\r\n")
        self.assertIn("Background",self.git())
        self.assertNotIn(b"Background=",self.config.read_bytes())

    def test_vault_exclusion_wins(self):
        row=plugins.scan(t.Manager(),self.p,dict(self.opts,excluded=[self.key]))[self.key]
        self.assertFalse(self.css.exists())
        self.assertFalse(row["vault_selected"])

    def test_old_strip_is_not_full_page(self):
        row=plugins.scan(t.Manager(),self.p,dict(self.opts,scene_follow=False,discover=True))[self.key]
        self.assertNotEqual(row["art_status"],"written")
        self.assertEqual(row["scope"],"header")
        self.assertEqual(row["visible"],"unknown")

    def test_ambiguous_wez_and_complex_lua(self):
        files=[a.USER/".wezterm.lua",a.USER/".config/wezterm/wezterm.lua"]
        raw=b"local config = {}\nreturn config\n"
        for f in files:
            t.atomic(f,raw)
        self.opts["obsidian_vaults"]={}
        plugins.scan(t.Manager(),self.p,self.opts)
        self.assertEqual([f.read_bytes() for f in files],[raw,raw])
        files[1].unlink()
        unsafe=b"local config = {}\nrequire('other').apply(config)\nreturn config\n"
        files[0].write_bytes(unsafe)
        plugins.scan(t.Manager(),self.p,self.opts)
        self.assertEqual(files[0].read_bytes(),unsafe)

    def test_same_size_same_time(self):
        path=a.ROAM/"Code/User/settings.json"
        t.atomic(path,'{}')
        reader=discover.Discovery()
        reader.scan(self.p,dict(discover=True),True)
        stat=path.stat()
        path.write_bytes(b"!"*stat.st_size)
        os.utime(path,ns=(stat.st_atime_ns,stat.st_mtime_ns))
        reader.last=None
        reader.scan(self.p,dict(discover=True))
        self.assertTrue(reader.pending)


    def worker(self):
        w=sync.Watcher()
        w.options.update(self.opts)
        w.last=[1]
        w.state=dict(palette=self.p,status={},source="fixture",title="demo")
        return w

    def test_inventory_retry_and_per_vault_withdrawal(self):
        w=self.worker()
        untouched=a.ROAM/"Typora/themes/base.user.css"
        t.atomic(untouched,"/* before */")
        with patch.object(t.Manager,"sync",side_effect=AssertionError("global replay")):
            with patch.object(t,"atomic",side_effect=AssertionError("read-only")):
                w.change("inventory",None)
            self.assertIn(self.key,w.hints)
            choice=("obsidian",self.key,None)
            w.change("retry",choice)
            self.assertEqual(w.history[self.key]["write"],"verified")
            self.assertEqual(w.history[self.key]["visible"],"unknown")
            self.assertTrue(self.css.is_file())
            self.assertEqual(untouched.read_text(),"/* before */")
            self.css.write_bytes(b"/* independent CSS */")
            w.change("retry",choice)
            self.assertEqual(w.history[self.key]["write"],"conflict")
            self.assertTrue(w.history[self.key]["last_ok"])
            self.assertEqual(w.history[self.key]["attempt"],2)
            self.assertEqual(self.css.read_bytes(),b"/* independent CSS */")

    def test_custom_path_only_after_selection_and_consent(self):
        w=self.worker()
        custom=a.USER/"PortableNotes/.obsidian-demo"
        t.write_json(custom/"app.json",{})
        target=plugins.chosen_target("obsidian",custom)
        self.assertFalse(target.path.exists())
        choice=("obsidian",target.key,str(custom))
        w.change("grant",choice)
        self.assertTrue(target.path.exists())
        self.assertFalse(self.css.exists())
        self.assertEqual(w.profiles[target.key]["reason"],"ENABLE_SNIPPET")
        w.options["paused"]=True
        w.change("withdraw",choice)
        self.assertFalse(target.path.exists())
        self.assertFalse(t.Manager().state)
        w.change("withdraw",choice)
        self.assertFalse(t.Manager().state)
        with self.assertRaises(ValueError):
            plugins.chosen_target("obsidian",a.USER)

    def test_unrelated_or_ungranted_targets(self):
        w=self.worker()
        w.options.update(discover=True,obsidian_vaults={})
        guess=a.ROAM/"Random/User/settings.json"
        t.write_json(guess,{"workbench.colorTheme":"My Theme"})
        before=guess.read_bytes()
        w.scan_profiles(self.p,True)
        self.assertFalse(self.css.exists())
        self.assertEqual(guess.read_bytes(),before)
        w.change("retry",("obsidian",self.key,None))
        self.assertFalse(self.css.exists())
        self.assertFalse(t.Manager().state)

    def test_masked_report_and_log(self):
        import json,evidence
        w=self.worker()
        marker="PRIVATE_user_vault_1978"
        with self.assertLogs(level="WARNING") as logs,patch("obsidian_theme.update",side_effect=PermissionError(marker)):
            w.change("retry",("obsidian",self.key,None))
        payload=w.updates.get_nowait()
        payload.update(title=marker,observed=[marker],path="C:/"+marker)
        data=json.dumps(evidence.report(payload))
        self.assertNotIn(marker,data+str(logs.output))
        self.assertNotIn(self.key,data)
        self.assertNotIn(self.p["scene"]["id"],data)
        self.assertIn("PERMISSION",data)

    def test_browser_failure_does_not_hide_applied_scene(self):
        w=self.worker()
        with patch.object(a,"export_chromium",side_effect=OSError("disk")):
            w.commit(self.p,dict(source="fixture",title="demo",path=""))
        self.assertEqual(w.history["chromium"]["write"],"failed")
        self.assertEqual(w.history[self.key]["write"],"verified")
        self.assertTrue(self.css.is_file())

    def test_interruption_restores_only_owned_bytes(self):
        real=t.atomic
        def stop(path,*args,**kwargs):
            if path==self.config:
                raise KeyboardInterrupt
            return real(path,*args,**kwargs)
        with patch.object(t,"atomic",side_effect=stop):
            with self.assertRaises(KeyboardInterrupt):
                self.git()
        self.assertTrue(self.theme.exists())
        self.assertIn("git/transaction",t.Manager().state)
        self.git(git=False)
        self.assertFalse(self.theme.exists())
        self.assertEqual(self.config.read_bytes(),b"Other=yes\r\n")
        self.assertFalse(t.Manager().state)

    def test_mintty_no_create_duplicates_image_only_and_host(self):
        self.config.unlink()
        self.assertIn("未找到",self.git(mintty_existing_only=True))
        self.assertFalse(self.config.exists())
        self.config.write_bytes(b"Background=\nBackground=mine.png\n")
        self.assertIn("重复",self.git())
        self.assertFalse(self.theme.exists())
        raw=b"\xef\xbb\xbf# user\r\nFont=Demo\r\n"
        self.config.write_bytes(raw)
        self.assertIn("未确认 mintty",self.git(mintty_image_only=True))
        self.assertFalse(self.theme.exists())
        self.assertNotIn(b"ThemeFile=",self.config.read_bytes())
        self.git(git=False)
        self.assertEqual(self.config.read_bytes(),raw)
        t.atomic(a.USER/".minttyrc","Other=custom")
        self.assertIn("多个",self.git())
        self.assertEqual(self.config.read_bytes(),raw)

    def test_new_dialog_keyboard_selection_no_write(self):
        import tkinter as tk
        import dialogs
        from types import SimpleNamespace
        root=tk.Tk()
        root.withdraw()
        self.addCleanup(root.destroy)
        w=self.worker()
        def command(kind,value=None):
            w.change(kind,value)
            ui.state=w.updates.get_nowait()
        ui=SimpleNamespace(state=dict(options=w.options),busy=False,root=root,command=command)
        with patch.object(t,"atomic",side_effect=AssertionError("read-only")):
            dlg=dialogs.management(ui)
            root.update_idletasks()
            self.assertIn(self.key,ui.state["hints"])
            self.assertTrue(dlg.winfo_exists())
            dlg.destroy()



    def test_isolated_handoff_full_chain(self):
        import main
        from types import SimpleNamespace
        w=self.worker()
        self.git(scene_follow=False)
        self.theme.write_bytes(b"edited")
        w.options.update(git=True,discover=True,obsidian_vaults={},excluded=["terminal"])
        (a.ROAM/"obsidian/obsidian.json").unlink()
        path=a.LOCAL/"Packages/OtherProduct/LocalState/settings.json"
        t.write_json(path,dict(ColorizationMode="None",CustomThemeColorIntensity=100,
                   CustomThemeColor=dict(A=0,R=255,G=255,B=255),BackdropStyle="Acrylic"))
        old=discover.Discovery().scan(self.p,dict(discover=True),True)
        self.assertEqual([x["kind"] for x in old.values()],["color"])
        self.assertTrue(all(x["art_status"]=="palette" and not x["scene_capable"] for x in old.values()))
        w.commit(self.p,dict(source="fixture",title="demo",path=""))
        view=main.Window.__new__(main.Window)
        view.state=w.updates.get_nowait()
        view.wash=SimpleNamespace(entries={})
        desc={k:d for k,n,d in view.detected_rows()}
        self.assertIn("themes/Inhue",desc["git"])
        self.assertIn("手动",desc["chromium-manual"])
        self.assertEqual(w.history["git"]["write"],"conflict")
        self.assertNotIn("Background=",self.config.read_text())
        self.assertEqual(w.history["chromium"]["write"],"exported")
        self.assertEqual(w.history["chromium"]["visible"],"unknown")
        with Image.open(self.p["scene_asset"]) as image:
            image.load()
            self.assertEqual(image.size,(1440,900))

    def test_watcher_identical_metadata_a_b_a_and_noop(self):
        from visual_check import sample
        w=self.worker()
        w.options.update(excluded=["terminal"],prefer_engine=False)
        path=a.USER/"test.bmp"
        wall=palette.Wallpaper(path,"Windows","example")
        stamps=[]
        with patch("palette.source",return_value=wall):
            for value in "ABA":
                sample(value).save(path)
                os.utime(path,ns=(1710000000000000000,)*2)
                w.last_full=0
                w.update()
                stamps.append((w.state["palette"]["scene_asset"],self.css.read_bytes()))
                before=self.css.stat().st_mtime_ns
                w.update()
                self.assertEqual(before,self.css.stat().st_mtime_ns)
        self.assertNotEqual(stamps[0][0],stamps[1][0])
        self.assertNotEqual(stamps[0][1],stamps[1][1])
        self.assertEqual(stamps[0],stamps[2])

    def test_terminal_legacy_preview_distinct_from_current(self):
        t.write_json(t.TERMINAL,{"profiles":{"defaults":{},"list":[
                {"name":"demo","colorScheme":"Inhue Preview Test","backgroundImageOpacity":0},
                {"name":"hidden","hidden":True,"backgroundImage":"own.png"}]},
                "schemes":[{"name":"Inhue Preview Test"}]})
        state=t.Manager().sync(self.p,dict(terminal=True),only={"terminal"})["terminal"]
        self.assertIn("旧试映",state)
        self.assertIn("1 个配置",state)
        self.assertEqual(state.proof.visible,"unknown")
        self.assertEqual(t.read_json(t.TERMINAL,{})["profiles"]["list"][0]["backgroundImageOpacity"],0)

    def test_same_size_host_rewrite_then_forced_retry(self):
        w=self.worker()
        w.change("retry",("obsidian",self.key,None))
        stat=self.css.stat()
        manual=b"X"*stat.st_size
        self.css.write_bytes(manual)
        os.utime(self.css,ns=(stat.st_atime_ns,stat.st_mtime_ns))
        w.change("retry",("obsidian",self.key,None))
        self.assertEqual(self.css.read_bytes(),manual)
        self.assertEqual(w.history[self.key]["write"],"conflict")

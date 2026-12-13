"""Isolated vault metadata only. Tests never enumerate notes or use a real vault."""
from base64 import b64decode
from io import BytesIO
from pathlib import Path
import re
import sys
import unittest
from unittest.mock import patch, Mock

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"src"))
import adapters as a
import discover
import obsidian_theme as obs
import palette
import plugins
import targets as t
from fixtures import fixture_folder
from PIL import Image


class VaultThemeTests(unittest.TestCase):
    def setUp(self):
        base=self.enterContext(fixture_folder())
        self.base=base
        self.enterContext(patch.multiple(a,ROAM=base,LOCAL=base,USER=base))
        self.enterContext(patch.object(t,"DATA",base/"data"))
        self.enterContext(patch.object(t,"high_contrast",return_value=False))
        self.enterContext(patch("psutil.process_iter",return_value=[]))
        self.config=base/"测试库"/".obsidian"
        self.file=self.config/"snippets"/"inhue.css"
        self.id=plugins.Target(self.file.with_name("laketone.css")).key
        self.app=self.config/"appearance.json"
        self.registry=base/"obsidian"/"obsidian.json"
        self.config.mkdir(parents=True)
        self.p=palette.palette(Image.new("RGB",(32,32),"#162E42"))
        self.new=palette.palette(Image.new("RGB",(32,32),"#A03020"))
        self.scan=discover.Discovery().scan
        t.write_json(self.registry,{"vaults":{"local":{"path":str(self.config.parent)}}})
        self.chosen={"obsidian_vaults":{self.id:True}}

    def test_choose_only_one_vault_and_manual_enable(self):
        peer=self.base/"other"/".obsidian"
        peer.mkdir(parents=True)
        t.write_json(self.registry,{"vaults":{
            "one":{"path":str(self.config.parent)},"two":{"path":str(peer.parent)},
            "bad":{"path":True},"relative":{"path":"not-a-vault"}}})
        note=self.config.parent/"unrelated.md"
        note.write_bytes(b"sentinel")
        settings={"enabledCssSnippets":["other"],"cssTheme":"Current"}
        t.write_json(self.app,settings)
        before=self.app.read_bytes()
        prior=self.scan(self.p,{},True)
        self.assertEqual(len(prior),2)
        self.assertFalse(prior[self.id]["vault_selected"])
        self.assertFalse(self.file.exists())
        entry=self.scan(self.p,self.chosen,True)[self.id]
        self.assertTrue(entry["vault_selected"])
        self.assertIn("启用 inhue",entry["status"])
        self.assertEqual(self.app.read_bytes(),before)
        self.assertFalse((peer/"snippets").exists())
        self.assertEqual(note.read_bytes(),b"sentinel")
        css=self.file.read_bytes()
        settings["enabledCssSnippets"].append("inhue")
        t.write_json(self.app,settings)
        state=self.scan(self.p,self.chosen,True)[self.id]["status"]
        self.assertIn("待确认",state)
        self.assertNotIn("已生效",state)
        self.assertEqual(self.file.read_bytes(),css)
        self.scan(self.p,{"obsidian_vaults":{self.id:False}},True)
        self.assertFalse(self.file.exists())
        self.assertEqual(t.read_json(self.app,None),settings)
        self.assertEqual(t.Manager().state,{})

    def test_untrusted_or_malformed_enable_flags(self):
        for flags in ("inhue",["laketone"],[True],None):
            t.write_json(self.app,{"enabledCssSnippets":flags})
            self.assertFalse(self.scan(self.p,{},True)[self.id]["vault_selected"])
            self.assertFalse(self.file.exists())
        self.app.write_text("{broken",encoding="utf-8")
        self.assertIn("待核对",self.scan(self.p,self.chosen,True)[self.id]["status"])
        self.assertEqual(self.app.read_text(),"{broken")
        self.scan(None,{},True)
        self.assertFalse(self.file.exists())

    def test_embedded_generated_strip_not_original_and_dual_modes(self):
        css=obs.snippet(dict(self.p,scene_asset="https://invalid.example/private-image.png"))
        self.assertNotIn("https:",css)
        self.assertNotIn("file:",css)
        self.assertIn("body.theme-dark",css)
        self.assertIn("body.theme-light",css)
        self.assertIn("@media screen and (forced-colors: none)",css)
        self.assertNotIn("!important",css)
        self.assertIn("--background-modifier-border: "+self.p["dark"]["border"],css)
        self.assertIn("--background-modifier-border: "+self.p["light"]["border"],css)
        art=re.findall(r"data:image/png;base64,([A-Za-z0-9+/=]+)",css)
        self.assertEqual(len(art),2)
        self.assertLess(len(css),185000)
        for raw in art:
            with Image.open(BytesIO(b64decode(raw,validate=True))) as im:
                self.assertEqual(im.size,(480,112))
                im.verify()
        old=palette.scheme({"seed":"#BB5533","mode":"dark"})
        self.assertNotIn("background-image:",obs.snippet(old))

    def test_manual_change_and_failed_write_preserve_previous_receipt(self):
        self.scan(self.p,self.chosen,True)
        before=self.file.read_bytes()
        saved=t.Manager().state
        with patch.object(t,"replace_existing",side_effect=PermissionError("locked")):
            result=self.scan(self.new,self.chosen,True)[self.id]
            self.assertIn("失败",result["status"])
        self.assertEqual(self.file.read_bytes(),before)
        self.assertEqual(t.Manager().state,saved)
        self.file.write_bytes(b"/* hand-edited */")
        self.assertIn("保留",self.scan(self.new,self.chosen,True)[self.id]["status"])
        self.scan(None,{},True)
        self.assertEqual(self.file.read_bytes(),b"/* hand-edited */")

    def test_unowned_legacy_file_and_deleted_snippet(self):
        old=self.file.with_name("laketone.css")
        t.atomic(old,"/* local */")
        self.scan(self.p,self.chosen,True)
        self.assertEqual(old.read_bytes(),b"/* local */")
        self.file.unlink()
        self.assertIn("保留",self.scan(self.new,self.chosen,True)[self.id]["status"])
        self.assertFalse(self.file.exists())
        self.scan(None,{},True)
        self.assertEqual(old.read_bytes(),b"/* local */")

    def test_new_toggle_is_per_vault_not_global(self):
        import main
        state={"options":{"excluded":["window/a.exe"]},
               "discovered":{self.id:{"vault_selected":False}}}
        view=Mock(state=state)
        main.Window.exclusions(view,self.id)
        view.command.assert_called_once_with("option",("obsidian_vaults",{self.id:True}))
        self.assertEqual(state["options"]["excluded"],["window/a.exe"])


if __name__=="__main__":
    unittest.main()

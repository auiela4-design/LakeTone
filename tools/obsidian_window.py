from pathlib import Path
import os,json,sys,ctypes as C,time
from ctypes import wintypes as W
import psutil
if not __debug__ or sys.argv[1] not in ("init","original","A","B","restart","withdraw","close"):
    raise ValueError("use the test launcher")
iso=Path(os.environ["INHUE_FIXTURE"]).resolve()
assert iso.name.startswith("InhueQA-") and Path(os.environ["TEMP"]).resolve()==iso/"temp"
root=iso/"temp/Inhue-Visual-1.2.1/InhueLab"
assert root.is_dir() and not any(p.is_symlink() or p.is_junction() for p in (root,root/".obsidian",*root.parents))
config=root/'.obsidian'
user=Path(os.environ['APPDATA'])/'obsidian'
assert user.resolve().is_relative_to(iso)
def save(file,doc):
    file.parent.mkdir(parents=True,exist_ok=True)
    file.write_text(json.dumps(doc),encoding='utf8')
if sys.argv[1]=='init':
    assert not any(config.iterdir()) and not user.exists()
    save(user/'obsidian.json',{'vaults':{'acdef03100000123':{'path':str(root),'ts':1797012100000,'open':True}}})
    save(config/'appearance.json',{'enabledCssSnippets':['inhue'],'theme':'obsidian'})
    save(config/'app.json',{'showInlineTitle':True,'livePreview':True,'defaultViewMode':'source'})
    save(config/'core-plugins.json',[])
    def pane(name,mode,num):
        return {'id':num,'type':'tabs','children':[{'id':num+'1','type':'leaf','state':{'type':'markdown','state':{'file':name+'.md','mode':mode,'source':False},'icon':'lucide-file','title':name}}]}
    save(config/'workspace.json',{'main':{'id':'ca551210','type':'split','direction':'vertical','children':[pane('North Pier','source','a421dc'),pane('South Pier','preview','b542cd')]},'left':{'type':'split','direction':'horizontal','id':'cc121212','collapsed':True,'children':[]},'right':{'type':'split','direction':'horizontal','id':'dd121212','collapsed':True,'children':[]},'active':'a421dc1','lastOpenFiles':['North Pier.md','South Pier.md']})
    for name in ['North Pier','South Pier']:
        (root/(name+'.md')).write_text('## 观测手记\n\n远处的山脊与水面交汇，天光沿岸线缓缓移动。\n\nThe hills turn blue just before dusk.\n\n- 记录云层的方向\n- 沿着栈桥走到尽头\n- 比较两次光线的位置\n\n> 风渐渐小了，水面映出最后一缕光。\n\n### 返程\n\n在码头等下一班渡轮。 **18:30**  回到灯塔。\n\n\x60north / south\x60   ·   [索引](#返程)\n\n'+('岸边的脚印逐渐被潮水抹平。\n\n'*32),encoding='utf8')
    sys.exit()
u=C.windll.user32
u.SetProcessDpiAwarenessContext(C.c_void_p(-4))
pid=int((iso/'pid').read_text('utf-8-sig').strip())
assert Path(psutil.Process(pid).exe())==Path(os.environ["INHUE_TEST_HOST"])
handles=[]
@C.WINFUNCTYPE(W.BOOL,W.HWND,W.LPARAM)
def check(h,_):
    proc=W.DWORD()
    u.GetWindowThreadProcessId(h,C.byref(proc))
    if proc.value==pid and u.IsWindowVisible(h):
        r=W.RECT()
        u.GetWindowRect(h,C.byref(r))
        if r.right-r.left>450:
            b=C.create_unicode_buffer(256)
            u.GetWindowTextW(h,b,256)
            print('test vault', 'InhueLab' in b.value, r.right-r.left,r.bottom-r.top,u.GetDpiForWindow(h))
            if 'InhueLab' in b.value:
                handles.append(h)
    return True
u.EnumWindows(check,0)
assert len(handles)==1
h=handles[0]
if sys.argv[1]=='close':
    u.PostMessageW(h,16,0,0)
    sys.exit()
u.SetWindowPos(h,0,28,30,1220,820,0x14)
time.sleep(1.0)
from PIL import Image
g=C.windll.gdi32
for f in [u.GetDC,g.CreateCompatibleDC,g.CreateCompatibleBitmap,g.SelectObject]:
    f.restype=C.c_void_p
ptr=C.c_void_p
dc=ptr(u.GetDC(h))
mem=ptr(g.CreateCompatibleDC(dc))
r=W.RECT()
u.GetClientRect(h,C.byref(r))
w,b=r.right,r.bottom
bm=ptr(g.CreateCompatibleBitmap(dc,w,b))
prev=ptr(g.SelectObject(mem,bm))
assert u.PrintWindow(h,mem,3)
g.SelectObject(mem,prev)
bi=(C.c_int*10)(40,w,-b,32*65536+1)
buf=C.create_string_buffer(w*b*4)
assert g.GetDIBits(mem,bm,0,b,buf,bi,0)
im=Image.frombytes("RGB",(w,b),buf.raw,'raw','BGRX')
g.DeleteObject(bm)
g.DeleteDC(mem)
u.ReleaseDC(h,dc)
print(im.size)
assert im.width>=1100 and im.height>=720 and im.getbbox()
im=im.crop((44,78,im.width,im.height-28))
im.save(iso/(sys.argv[1]+'.png'))

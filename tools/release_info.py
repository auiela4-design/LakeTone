"""Inhue Windows product identity. Build-time only; no application imports."""
import struct
import sys
from pathlib import Path

VERSION = '1.3.0'
PARTS = tuple(int(v) for v in VERSION.split('.')) + (0,)
STRINGS = {
    'FileDescription': '入画 · 壁纸主题',
    'FileVersion': VERSION,
    'InternalName': 'Inhue',
    'OriginalFilename': 'Inhue.exe',
    'ProductName': '入画 Inhue',
    'ProductVersion': VERSION,
    'LegalCopyright': 'Copyright (c) 2026 auiela4-design',
}


def windows_version_file():
    """PyInstaller --version-file input, independent of the build machine's language."""
    pairs = ',\n'.join(f'      StringStruct({k!r}, {v!r})' for k, v in STRINGS.items())
    return f"""# UTF-8
VSVersionInfo(
  ffi=FixedFileInfo(filevers={PARTS}, prodvers={PARTS}, mask=63, flags=0, OS=0x40004, fileType=1),
  kids=[
    StringFileInfo([StringTable('080404B0', [
{pairs}
    ])]),
    VarFileInfo([VarStruct('Translation', [2052, 1200])])
  ]
)
"""


def _pad4(data):
    return data + b'\0' * (-len(data) % 4)


def _block(key, value=b'', *, text=False, children=()):
    """DWORD-aligned standard Windows version resource field."""
    data = _pad4(bytes(6) + (key + '\0').encode('utf-16le')) + value
    for child in children:
        data = _pad4(data) + child
    length = len(value) // 2 if text else len(value)
    return struct.pack('<3H', len(data), length, int(text)) + data[6:]


def version_resource():
    """Binary equivalent of the PyInstaller version text for the Linux resource writer."""
    a, b, c, d = PARTS
    ms, ls = (a << 16) | b, (c << 16) | d
    fixed = struct.pack('<13I', 0xfeef04bd, 0x10000, ms, ls, ms, ls, 63, 0, 0x40004, 1, 0, 0, 0)
    values = [_block(k, (v + '\0').encode('utf-16le'), text=True) for k, v in STRINGS.items()]
    table = _block('080404B0', text=True, children=values)
    lang = _block('Translation', struct.pack('<HH', 2052, 1200))
    return _block('VS_VERSION_INFO', fixed, children=[
        _block('StringFileInfo', text=True, children=[table]),
        _block('VarFileInfo', text=True, children=[lang]),
    ])


if __name__ == '__main__':
    Path(sys.argv[1]).write_text(windows_version_file(), encoding='utf-8')

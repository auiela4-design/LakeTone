"""Read-only per-monitor desktop snapshots. No image capture or window access."""
from base64 import b64decode
from dataclasses import dataclass
from hashlib import blake2s
from pathlib import Path
import subprocess
import sys
import time

from PIL import Image, ImageOps


@dataclass(frozen=True)
class Monitor:
    device: str
    rect: tuple[int, int, int, int]
    # None: query failed. "": confirmed solid background. Otherwise: local image.
    image: str | None


@dataclass(frozen=True)
class Desktop:
    screens: tuple[Monitor, ...]
    position: int
    color: str | None

    @property
    def primary(self):
        # Windows defines the primary display's top left as (0,0).
        return next((m for m in self.screens if m.rect[:2] == (0, 0)), None)

    @property
    def bounds(self):
        x, y, right, bottom = zip(*(m.rect for m in self.screens))
        return min(x), min(y), max(right), max(bottom)

    def fingerprint(self):
        # Five-element Wallpaper.stamp is a contract of the existing watcher.
        # Ignore enumeration order, and do not persist monitor IDs or secondary paths.
        topology = sorted((m.device, m.rect) for m in self.screens)
        key = repr((topology, self.position, self.color if not self.primary.image else None))
        return blake2s(key.encode(), digest_size=8).hexdigest()

    def sample(self, path, edge=176):
        """Approximate the visible primary crop, not the whole virtual panorama.

        Fit ignores empty borders. Tile uses one source tile rather than duplicating
        tiny tiles in memory. Span uses centered cover on the virtual desktop.
        """
        left, top, right, bottom = self.primary.rect
        width, height = right - left, bottom - top
        with Image.open(path) as src:
            ow, oh = src.size
            if src.getexif().get(274) in (5, 6, 7, 8):
                ow, oh = oh, ow
            src.draft("RGB", (edge * 4, edge * 4))
            src.thumbnail((edge * 4, edge * 4), Image.Resampling.LANCZOS)
            im = ImageOps.exif_transpose(src).convert("RGB")
        if self.position in (0, 4, 5):  # CENTER, FILL, SPAN
            l, t, r, b = self.bounds if self.position == 5 else self.primary.rect
            scale = 1.0 if self.position == 0 else max((r - l) / ow, (b - t) / oh)
            dx, dy = (l + r - ow * scale) / 2, (t + b - oh * scale) / 2
            def pixel(coord, offset, length, bound):
                return min(bound, max(0, round((coord - offset) * bound / (length * scale))))
            x1, x2 = (pixel(x, dx, ow, im.width) for x in (left, right))
            y1, y2 = (pixel(y, dy, oh, im.height) for y in (top, bottom))
            if x1 < x2 and y1 < y2:
                im = im.crop((x1, y1, x2, y2))
        if self.position == 2:  # STRETCH
            scale = edge / max(width, height)
            return im.resize((max(1, round(width*scale)), max(1, round(height*scale))),
                             Image.Resampling.LANCZOS)
        im.thumbnail((edge, edge), Image.Resampling.LANCZOS)
        return im


def _field(value):
    raw = b64decode(value, validate=True).decode("utf-8")
    if len(raw) > 32767 or any(ord(x) < 32 for x in raw):
        raise ValueError("invalid monitor field")
    return raw


def parse_snapshot(data):
    """Decode the explicit, versioned, all-or-nothing WallpaperQuery protocol."""
    if len(data) > 1_048_576:
        raise ValueError("oversized monitor response")
    rows = data.decode("utf-8-sig").splitlines()
    if not rows:
        raise ValueError("empty monitor response")
    tag, count, position, color = rows[0].split("\t")
    count, position, color = int(count), int(position), int(color)
    if (tag != "INHUE_WP1" or not 1 <= count <= 64 or len(rows) != count + 1
            or position not in range(-1, 6)
            or not (0 <= color <= 0xffffff or color == 0xffffffff)):
        raise ValueError("invalid monitor response")
    screens = []
    seen = set()
    for line in rows[1:]:
        token, left, top, right, bottom, image = line.split("\t")
        device = _field(token)
        rect = tuple(map(int, (left, top, right, bottom)))
        if (not device or device in seen or rect[2] <= rect[0] or rect[3] <= rect[1]
                or any(abs(i) > 1_000_000 for i in rect)):
            raise ValueError("invalid monitor geometry")
        seen.add(device)
        screens.append(Monitor(device, rect, None if image == "-" else _field(image)))
    # COM returns a COLORREF, with red in the low byte.
    rgb = None if color == 0xffffffff else "#" + color.to_bytes(3, "little").hex().upper()
    desktop = Desktop(tuple(screens), position, rgb)
    if desktop.primary is None:
        raise ValueError("no primary monitor")
    return desktop


_cached = None


def snapshot(assets):
    """Coalesce the watcher's quick and full probes. The cache stores no pixels."""
    global _cached
    if sys.platform != "win32":
        return None
    helper = assets / "WallpaperQuery.exe"
    if not helper.is_file():
        helper = assets.parent / ".build" / "WallpaperQuery.exe"
    if not helper.is_file():
        return None
    now = time.monotonic()
    if _cached and _cached[0] == helper and 0 <= now - _cached[1] < 4:
        return _cached[2]
    desktop = None
    try:
        result = subprocess.run([helper, "--monitors"], capture_output=True,
                                creationflags=subprocess.CREATE_NO_WINDOW, timeout=2)
        if result.returncode == 0:
            desktop = parse_snapshot(result.stdout)
    except (OSError, ValueError, subprocess.TimeoutExpired):
        pass
    _cached = (helper, now, desktop)
    return desktop


def usable_file(value):
    # Do not probe remote shares or treat an empty/relative string as an image.
    if not value or value.startswith(("\\\\", "//")) or "\x00" in value:
        return None
    p = Path(value)
    try:
        return p if p.is_absolute() and p.is_file() else None
    except OSError:
        return None

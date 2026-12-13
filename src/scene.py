"""Local, source-directed scene synthesis. No OS state or source image in a recipe."""
import errno
import hashlib
import json
from math import atan2, cos, degrees, exp, hypot, pi, sin
from random import Random
import os
from pathlib import Path
import tempfile

from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageOps, ImageStat, PngImagePlugin

_VERSION = 3
_CACHE_LIMIT = 256 * 1024 * 1024


def _digest(value):
    raw = json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(raw.encode()).hexdigest()[:32]


def _clamp(x, low=0., high=1.):
    return min(high, max(low, x))


def _mix(a, b, t):
    return tuple(round(x + (y - x) * t) for x, y in zip(a, b))


def _lights(weights, n):
    """Keep disconnected pools of light separate, not one fictitious centre.

    Discard isolated pixels and keep only the positions, strength and scale of
    up to four islands. The working occupancy mask is never serialized.
    """
    peak = max(weights)
    if peak < 20:
        return []
    remaining = {i for i,w in enumerate(weights) if w >= .13*peak}
    islands = []
    while remaining:
        first = min(remaining)
        todo = [first]
        remaining.remove(first)
        group = []
        while todo:
            pos = todo.pop()
            group.append(pos)
            x, y = pos%n, pos//n
            for a,b in ((x-1,y),(x+1,y),(x,y-1),(x,y+1)):
                if 0 <= a < n and 0 <= b < n and b*n+a in remaining:
                    todo.append(b*n+a)
                    remaining.remove(b*n+a)
        if len(group) < 3:
            continue
        power = sum(weights[k] for k in group)
        x = sum((k%n+.5)*weights[k] for k in group)/(n*power)
        y = sum((k//n+.5)*weights[k] for k in group)/(n*power)
        islands.append((power, x, y, len(group)**.5/n))
    islands.sort(reverse=True)
    return [[round(x,3), round(y,3), round(radius,3), round((power/islands[0][0])**.5,2)]
            for power,x,y,radius in islands[:4] if power >= .04*islands[0][0]]


def analyze(image):
    """Summarize edges and light; store coarse measurements, not raw pixels."""
    n = 32
    small = image.convert("RGB").resize((n, n), Image.Resampling.BILINEAR)
    # Colour gradients let us distinguish edges with equal luminance.
    pix = small.load()
    xx = yy = xy = 0
    gx = [[0] * n for _ in range(n)]
    gy = [[0] * n for _ in range(n)]
    for y in range(n):
        for x in range(n):
            for v, prev_x, prev_y in zip(pix[x, y], pix[max(0,x-1), y], pix[x, max(0,y-1)]):
                dx, dy = v - prev_x, v - prev_y
                xx += dx * dx
                xy += dx * dy
                yy += dy * dy
                gx[y][x] += abs(dx)
                gy[y][x] += abs(dy)
    energy = xx + yy
    coherence = hypot(xx - yy, 2*xy) / max(1, energy)
    detail = _clamp((energy / (3*n*n))**.5 / 40.)
    # Angle of the edge tangent, rather than its normal, in image space.
    angle = (degrees(.5 * atan2(2*xy, xx - yy)) % 180) - 90
    if detail < .025 or coherence < .16:
        orientation = "diffuse"
    elif abs(angle) < 25:
        orientation = "horizontal"
    elif abs(angle) > 65:
        orientation = "vertical"
    else:
        orientation = "diagonal"

    # Sample the strongest transitions on equally spaced cross-sections.
    vertical = orientation == "vertical"
    lines = gx if vertical else list(zip(*gy))
    def centre(line):
        weights = [max(0, a - 6)**2 for a in line]
        mass = sum(weights)
        return sum(i*w for i,w in enumerate(weights))/(mass*n) if mass else .5
    spans = [centre(line) for line in lines]
    contour = [round((a+b)/2, 3) for a,b in zip(spans[::2], spans[1::2])]

    gray = small.convert("L")
    stats = ImageStat.Stat(gray)
    mean, sigma = stats.mean[0], stats.stddev[0]
    weights = [max(0, l - mean - sigma*.45)**2 for l in gray.get_flattened_data()]
    total = sum(weights)
    if total > 100:
        focus = [sum((i % n + .5)*w for i,w in enumerate(weights))/(n*total),
                 sum((i // n + .5)*w for i,w in enumerate(weights))/(n*total)]
        highlight = tuple(round(sum(w*v for w,v in zip(weights, c.get_flattened_data()))/total)
                          for c in small.split())
    else:
        focus = [.68, .29]
        highlight = tuple(round(v) for v in ImageStat.Stat(small).mean)
    lights = _lights(weights,n)
    if lights and max(light[2] for light in lights) < .31:
        # A circular light compressed to a square thumbnail can look like
        # a column. If nearly all edges belong to compact islands, do not
        # assign a spurious straight axis or collapse them onto their mean.
        total_edges = sum(map(sum,gx))+sum(map(sum,gy))
        local_edges = sum(gx[y][x]+gy[y][x] for y in range(n) for x in range(n)
                          if any(hypot(x/n-u,y/n-v) < radius*.89+.04
                                 for u,v,radius,_ in lights))
        if local_edges > .82*total_edges:
            orientation = "diffuse"
    if (orientation == "diagonal" and max(contour)-min(contour) < .35
            and abs(contour[0]-contour[-1]) < .22):
        # Opposing slopes with little net displacement form a horizon,
        # not a single diagonal. Retain the individual contour samples.
        orientation = "horizontal"
    low = [max(0, mean - l) for l in gray.get_flattened_data()]
    dark_mass = sum(low)
    shadow = tuple(round(sum(w*v for w,v in zip(low, c.get_flattened_data()))/dark_mass)
                   for c in small.split()) if dark_mass else highlight
    # Keep only two dimensions of the light and eight cross-section activity
    # values, never source pixels. Broad windows glow; small lights stay local.
    spread = [.32, .24]
    if total > 100:
        spread = [round((sum(((coord(i) + .5)/n - f)**2 * v
                          for i,v in enumerate(weights))/total)**.5, 3)
                  for coord,f in zip((lambda i: i%n, lambda i: i//n), focus)]
    # A small, warm lantern against a broad pale sky may be less bright than
    # that sky. Preserve a compact, high-chroma accent, not isolated noise.
    mean_rgb = ImageStat.Stat(small).mean
    accents = []
    for i, (rgb, lum) in enumerate(zip(small.get_flattened_data(), gray.get_flattened_data())):
        if (max(rgb)-min(rgb) >= 85 and lum >= mean+max(4., sigma*.1)
                and sum(abs(v-a) for v,a in zip(rgb,mean_rgb)) > 125):
            accents.append(((i%n + .5)/n, (i//n + .5)/n, rgb))
    if 4 <= len(accents) <= n*n*.07:
        xs, ys, colours = zip(*accents)
        if (max(xs)-min(xs) < .28 and max(ys)-min(ys) < .28
                or (orientation == "vertical" and max(xs)-min(xs) < .12
                    and max(ys)-min(ys) < .55)):
            focus = [sum(xs)/len(xs), sum(ys)/len(ys)]
            spread = [round((max(v)-min(v)+1/n)/3., 3) for v in (xs,ys)]
            highlight = tuple(round(sum(c) / len(c)) for c in zip(*colours))
    # Smooth the activity signal so an isolated boundary does not create a seam.
    masses = [sum(sum(row) for row in lines[i:i+4]) for i in range(0, n, 4)]
    peak = max(masses)
    activity = [round((v / max(1, peak)) ** .5, 2) for v in masses]
    data = dict(version=_VERSION, orientation=orientation, angle=round(angle, 1),
                spread=spread, activity=activity, lights=lights,
                coherence=round(coherence, 2), detail=round(detail, 2),
                focus=[round(v, 3) for v in focus], contour=contour,
                shadow="#" + bytes(shadow).hex().upper(),
                highlight="#" + bytes(highlight).hex().upper())
    return dict(data, id=_digest(data))


def _profile(samples, x):
    """Smooth interpolation, including the endpoints of a measured contour."""
    t = _clamp(x) * (len(samples) - 1)
    i = min(int(t), len(samples) - 2)
    a = t - i
    return samples[i] + (samples[i + 1] - samples[i]) * a*a*(3 - 2*a)


def _illumination(w, h, fx, fy, spread):
    # Compute on a small *full-frame* canvas and resample, not by pasting
    # a cropped radial stamp. That stamp had abrupt sides on ultrawide windows.
    sx, sy = spread
    rx = _clamp(.09 + sx*1.45, .12, .57)
    ry = _clamp(.075 + sy*1.55, .1, .58)
    # A little of the radius is isotropic in physical space; near-point
    # highlights thus remain round on wide and portrait crops.
    shortest = min(w,h)
    rx = rx*.68 + .14*shortest/w
    ry = ry*.68 + .14*shortest/h
    iw, ih = min(w, 112), min(h, 112)
    values = []
    for j in range(ih):
        y = ((j+.5)/ih - fy) / ry
        for i in range(iw):
            x = ((i+.5)/iw - fx) / rx
            r2 = x*x + y*y
            values.append(round(255*(.68*exp(-.48*r2)+.32*exp(-2.5*r2))))
    return Image.frombytes("L", (iw,ih), bytes(values)).resize(
        (w,h), Image.Resampling.BICUBIC)


def _gradient(size, start, end, across=False):
    values = Image.linear_gradient("L").point(lambda v: _clamp(start+(end-start)*v/255,0,255))
    if across:
        values = values.transpose(Image.Transpose.TRANSPOSE)
    return values.resize(size)


def _sky(size, fx, fy, spread, across=False):
    light = _illumination(*size, fx, fy, spread)
    sky = _gradient(size, 51, 190, across)
    return Image.composite(Image.new("L", size, 233), sky, light), light


def _orb(field, fx, fy, radius, strength=255):
    # Keep the light circular in pixels rather than in normalized coordinates.
    w,h = field.size
    r = max(1,round(radius*min(w,h)))
    x,y = round(fx*w),round(fy*h)
    ImageDraw.Draw(field).ellipse((x-r,y-r,x+r,y+r),fill=strength)


def _ridges(recipe, size, motion):
    """Contour in the distance, open water below and a pair of foreground banks."""
    w,h = size
    fx,fy = recipe["focus"]
    flip = fy > .5
    fy = _clamp(1-fy if flip else fy, .08,.44)
    fx = _clamp(fx,.065,.935)
    spread = recipe.get("spread", [.24,.20])
    detail = recipe["detail"]
    activity = recipe.get("activity", [.7]*8)
    contour = [(1-v if flip else v) for v in recipe["contour"]]
    centre = sum(contour)/len(contour)
    clean = [(contour[max(i-1,0)] + 2*v + contour[min(i+1,len(contour)-1)])/4
             for i,v in enumerate(contour)]
    horizon = _clamp(max(centre*.65+.30,fy+.22),.50,.79)
    field, light = _sky(size,fx,fy,spread)
    radius = _clamp(.048+min(spread)*.29,.042,.089)
    _orb(field,fx,fy,radius)
    # Suspended slivers of cloud move with the light and the measured ridges.
    draw = ImageDraw.Draw(field)
    rng = Random(627)
    for _ in range(round(12*motion)):
        x,y = rng.random(),rng.uniform(.02,fy+.11)
        long = rng.uniform(.025,.19)
        points = [(x-long,y), (x-.31*long,y-.007), (x+.8*long,y-.002),
                  (x+long,y), (x,y+.004)]
        level = field.getpixel((round(x*(w-1)),round(y*(h-1))))
        draw.polygon([(round(a*w),round(b*h)) for a,b in points], fill=min(245,level+13))
    scale = min(w,h)
    for i in range(4):
        depth = i/3
        phase = i*1.49 + fx*2.1 + fy
        base = horizon - .255 + depth*.23
        points = []
        for j in range(241):
            x = j/240
            busy = _profile(activity,x)
            local = _profile(clean,x) - centre
            shape = local*(.83-.43*depth)
            shape += (.060*sin(x*5+phase)+.022*cos(x*13.1-phase))*(.69+.36*motion)
            shape += busy*(.45+detail)*motion*(.017*sin(x*22.6+phase*2.2)+.007*sin(x*62-phase))
            floor = fy + radius*.50 - 2.5*(x-fx)**2
            y = .5*(base+shape + floor + hypot(base+shape-floor,.036))
            points.append((round(x*(w-1)),round(h*min(y,horizon))))
        mask = Image.new("L", size)
        ImageDraw.Draw(mask).polygon([*points, (w,h),(0,h)],fill=255)
        mask = mask.filter(ImageFilter.GaussianBlur(scale*(.007*(1-depth)+.0008)))
        # The haze rises from the waterline. Each further ridge fades earlier.
        level = 116-103*depth
        layer = _gradient(size, level-64*base, level+64*(1-base))
        layer = ImageChops.add(layer, light.point(lambda v: v*(.32-.19*depth)))
        field.paste(layer,(0,0),mask)
    water = _gradient(size, 89+137*horizon, 89-137*(1-horizon))
    reflection = _illumination(w,h,fx,horizon,(.015,.26))
    water = ImageChops.add(water,reflection.point(lambda v: v*.45))
    draw = ImageDraw.Draw(water)
    for _ in range(round(225*motion)):
        x,y = rng.random(),rng.uniform(horizon,1.)
        width = rng.uniform(.002,.035)*(y-horizon+.18)
        sparkle = exp(-((x-fx)/.072)**2)
        level = water.getpixel((round(x*(w-1)),round(y*(h-1))))
        value = round(level+rng.uniform(-16,17)+sparkle*rng.uniform(30,96))
        draw.line((round((x-width)*w),round(y*h),round((x+width)*w),round(y*h)),
                  fill=max(0,min(248,value)),width=max(1,round(scale*.0015)))
    # Two soft peninsulas preserve a clear line of sight to the reflection.
    for side in (0,1):
        length = (fx if not side else 1-fx)*rng.uniform(.75,.96)
        points = []
        for j in range(121):
            a = j/120
            x = a*length if not side else 1-a*length
            surface = (.23+.84*a + .08*sin(a*6+side*2)+.025*cos(a*17+side)
                       + .015*motion*sin(a*41+side))
            y = horizon+(1-horizon)*surface
            points.append((round(w*x),round(h*y)))
        draw.polygon([*points,(points[-1][0],h),(points[0][0],h)],fill=17+10*side)
    top = round(h*horizon)
    field.paste(water.crop((0,top,w,h)),(0,top))
    return ImageOps.flip(field) if flip else field


def _columns(recipe, size, motion):
    """Faceted skylight: offset panes catch slivers of a tall luminous opening."""
    w,h = size
    fx,fy = recipe["focus"]
    flip = fx > .5
    fx = _clamp(1-fx if flip else fx, .08,.47)
    spread = recipe.get("spread", [.24,.20])
    activity = recipe.get("activity",[.7]*8)
    contour = [(1-v if flip else v) for v in recipe["contour"]]
    centre = sum(contour)/len(contour)
    field,_ = _sky(size,fx,fy,spread,True)
    # Measure lateral movement of the edge down the page. Use that signal
    # to shape the faces: vertical boundaries stay straight within each face.
    left = _clamp(max(centre*.78+.08,fx+.18),.26,.81)
    skew = _clamp((contour[-1]-contour[0])*.66,-.20,.20)
    n = 7 + round(3*recipe["detail"]*motion)
    draw = ImageDraw.Draw(field)
    for i in range(n):
        t = i/(n-1)
        start = left-.13 + t*(1.06-left+.13)
        top = start + .036*sin(6*t+fy*2) - skew*.5
        bottom = start + .046*cos(8*t-fx*4) + skew*.5
        waist = .20+.61*(.5+.5*sin(12*t+fx))
        bend = .034*cos(i*2.7) + .31*(_profile(contour,waist)-centre)
        seam = top+(bottom-top)*waist+bend
        opacity = .74+.26*_profile(activity,waist)
        level = round((145-134*t)*opacity)
        a,b,c = (round(top*w),0),(round(seam*w),round(waist*h)),(round(bottom*w),h)
        draw.polygon((a,b,c,(w,h),(w,0)),fill=level)
        width = (.016+.034*(.5+.5*cos(i)))*w
        draw.polygon((a,b,(round(seam*w+width),round(waist*h)),(round(top*w+width*1.35),0)),
                     fill=min(210,round(level+42*motion)))
        draw.line((a,b,c),fill=min(255,round(level+78*motion)),width=max(1,round(.002*w)))
    # A second foreground flank frames the light without duplicating the
    # main structure by simply rotating the horizontal landscape.
    for i in range(4):
        x = fx*(.90-.27*i)
        level = 69-i*17
        draw.polygon([(0,0),(round(w*x),0),(round(w*(x+.034)),round(h*(.32+.16*i))),
                      (round(w*(x-.025)),h),(0,h)],fill=level)
    light = _illumination(w,h,fx,fy,(.025,.18))
    field = ImageChops.add(field,light.point(lambda v: v*.29))
    return ImageOps.mirror(field) if flip else field


def _streaks(recipe, size, motion):
    """A fan of broad, curving bands follows the diagonal gradient tensor."""
    w,h = size
    fx,fy = recipe["focus"]
    flip = recipe["angle"] < 0
    fx = 1-fx if flip else fx
    field,light = _sky(size,fx,fy,recipe.get("spread",[.24,.20]))
    draw = ImageDraw.Draw(field)
    slope = _clamp(abs(recipe["angle"])/50,.54,1.37)
    waves = recipe["contour"][::-1] if flip else recipe["contour"]
    n = 9+round(recipe["detail"]*5)
    for i in range(n):
        f = i/(n-1)
        base = -.34+f*1.22
        points = []
        for k in range(161):
            x = k/160
            dx = x-fx
            curve = .14*(_profile(waves,x)-.5) + .18*motion*dx*dx*sin(i*1.4+fy)
            y = fy + dx*slope*(.58+.64*f) + base + curve + .039*cos(x*4.1+i)
            points.append((round(x*(w-1)),round(y*h)))
        v = round((172-141*f)*(1+.32*sin(2.1*i)))
        draw.polygon([*points,(w,h),(0,h)],fill=v)
        width = max(1,round(min(size)*.0022*motion))
        draw.line(points,fill=min(245,v+round(motion*(68 if i%2 else 27))),width=width)
    field = ImageChops.add(field,light.point(lambda v: v*.44))
    return ImageOps.mirror(field) if flip else field


def _orbits(recipe, size, motion):
    """Organic shells follow multiple local light wells, not just a centroid."""
    w,h = size
    lights = recipe.get("lights") or [[*recipe["focus"],.38,1.]]
    field = _gradient(size,26,45)
    scale = min(size)
    for fx,fy,radius,power in lights:
        glow = _illumination(w,h,fx,fy,(radius*.46,radius*.45))
        layer = Image.new("L",size,0)
        draw = ImageDraw.Draw(layer)
        phase = fx*4.2-fy*2.1
        count = 8+round(motion*4)
        for i in range(count,0,-1):
            r = i/count
            points = []
            for k in range(221):
                angle = k/220*2*pi
                distortion = (.094*sin(3*angle+phase+1.3*r)
                              + .048*cos(5*angle-phase+1.7*r))*motion
                distance = (.30+radius*.32)*power**.5*r*(1+distortion)
                x = fx+distance*(cos(angle)+.24*r)
                y = fy+distance*(sin(angle)-.24*r)*(.5+.5*w/h)
                points.append((round(x*w),round(y*h)))
            v = round((176-138*r+28*sin(i*1.7))*power**.5)
            draw.polygon(points,fill=v)
            draw.line(points,fill=round(v+31*motion),width=max(1,round(scale*.0017)))
        field = ImageChops.lighter(field, ImageChops.add(layer,glow.point(lambda v: v*.34*power)))
    return field


def _composition(recipe, size, style="balanced"):
    """Translate structure into different drawing grammars using only coarse measurements."""
    motion = {"balanced":1., "fidelity":.82, "muted":.46, "vibrant":1.36}.get(style,1.)
    paint = {"horizontal":_ridges, "vertical":_columns, "diagonal":_streaks,
             "diffuse":_orbits}[recipe["orientation"]]
    field = paint(recipe,size,motion)
    softness = (.00085 + .0016*(1-recipe["detail"])) / motion
    return field.filter(ImageFilter.GaussianBlur(min(size)*softness))


def _reading_zone(field, dark):
    """Feather a quieter prompt area at the left of the actual terminal PNG.

    Avoid hard seams or a rectangular veil. Text *everywhere* still gets the
    same worst-case contrast guarantees from the final palette lookup.
    """
    ramp = Image.linear_gradient("L").transpose(Image.Transpose.TRANSPOSE)
    def amount(v):
        t = _clamp((v/255-.05)/.63)
        return round(255*(.51+.49*t*t*(3-2*t)))
    mask = ramp.point(amount).resize(field.size)
    # Lower texture contrast in the text zone, but preserve the local
    # highlights. A uniform multiply would change warm left lights to blue.
    soft = field.filter(ImageFilter.GaussianBlur(min(field.size)*.012))
    rest = soft.point(lambda v: round(v*.61+(24 if dark else 224)*.39))
    return Image.composite(field,rest,mask)


def _colours(p, recipe, terminal):
    # Import lazily: palette.analyze_image also calls this module.
    import palette
    d = p[p["mode"]]
    def rgb(s):
        return tuple(bytes.fromhex(s[1:]))
    style = {"vibrant": .91, "muted": .22, "fidelity": .68}.get(p.get("style"), .58)
    anchor = rgb(p["seed"])
    peak = rgb(recipe["highlight"])
    shadow = rgb(p["dark"]["canvas"])
    low = rgb(recipe["shadow"])
    mid = _mix(rgb(p["dark"]["accent"]), anchor, .42)
    foil = rgb(p["secondary"])
    # Keep warm accent lights out of the shadows (and vice versa). Let
    # complementary colour survive even in a tightly bounded Terminal gamut.
    if sum(abs(a-b) for a,b in zip(mid, peak)) < sum(abs(a-b) for a,b in zip(foil, peak)):
        mid = foil
    neutral = max(peak)-min(peak) < 12 and max(low)-min(low) < 12
    if neutral:
        # Ignore synthetic companion hues in a genuinely monochrome source.
        mid = _mix(peak,low,.60)
    night = _mix(shadow, low, .44 + style*.44)
    haze = _mix(low, mid, .60)
    stops = [(0, _mix(shadow, (0,0,0), .55)), (62, night),
             (115, haze), (150, _mix(haze, peak, .25)),
             (192, _mix(peak, mid, .15)), (224, peak),
             (255, _mix(peak, (255,251,237), .77))]
    if terminal:
        theme = palette.terminal(p)
        # Conservative luminance interval for every RGB output, not the average
        # of the source. Selection text is already protected by palette.terminal.
        dark = p["mode"] == "dark"
        bounds = []
        for key, value in theme.items():
            if key in ("name", "background", "selectionBackground"):
                continue
            ratio = 7 if key == "foreground" else 3 if key == "cursorColor" else 4.5
            y = palette.luminance(value) + .05
            bounds.append(y/ratio-.05 if dark else y*ratio-.05)
        limit = min(bounds) if dark else max(bounds)
    result = []
    for i in range(256):
        for (lo,start),(hi,end) in zip(stops, stops[1:]):
            if i <= hi:
                c = _mix(start, end, (i-lo)/(hi-lo))
                break
        if terminal:
            # Start from the hue's saturated edge, then choose black or
            # white as the other endpoint. Scaling a desaturated tint from
            # black alone made even a vivid sunset indistinguishably grey.
            span = max(c) - min(c)
            if span and not neutral:
                saturation = _clamp((span-12) / 72) * (.36 + style*.68)
                rgb_edge = tuple(round((a-min(c))*255/span) for a in c)
                c = _mix(c, rgb_edge, saturation)
            fraction = .014 + .966*(i/255)**1.48
            target = limit*fraction if dark else limit+(1-limit)*fraction
            # Search the full triangle of allowable tones, always rounding
            # the result towards the safe endpoint.
            low_edge, high_edge = (0,0,0), (255,255,255)
            if palette.luminance("#"+bytes(c).hex()) <= target:
                low_edge = c
            else:
                high_edge = c
            a,b = 0.,1.
            for _ in range(10):
                t = (a+b)/2
                value = _mix(low_edge,high_edge,t)
                if palette.luminance("#"+bytes(value).hex()) <= target:
                    a = t
                else:
                    b = t
            c = _mix(low_edge,high_edge,a if dark else b)
        elif p["mode"] == "light":
            c = _mix(c, rgb(d["canvas"]), .24)
        result.extend(c)
    return result


def _check(size, variant):
    w,h = size
    if (not all(isinstance(v,int) and 1 <= v <= 8192 for v in size)
            or w*h > 16_000_000 or variant not in ("preview", "terminal")):
        raise ValueError("不支持的场景尺寸或用途")


def render(p, size=(440,180), variant="preview"):
    """Render a source-derived decorative preview or readable terminal backdrop."""
    _check(size, variant)
    recipe = p.get("scene") or analyze(Image.new("RGB", (1, 1), p["seed"]))
    w,h = size
    factor = min(2., 1440/max(w,h))
    field = _composition(recipe, (max(8, round(w*factor)), max(8, round(h*factor))),
                         p.get("style", "balanced"))
    if variant == "terminal":
        field = _reading_zone(field, p["mode"] == "dark")
    field = field.resize(size, Image.Resampling.LANCZOS)
    field.putpalette(_colours(p, recipe, variant == "terminal"))
    return field.convert("RGB")


def _valid(path, size, key):
    try:
        with Image.open(path, formats=["PNG"]) as im:
            if im.size != tuple(size) or im.mode != "RGB" or im.info.get("recipe") != key:
                return False
            return hashlib.sha256(im.tobytes()).hexdigest() == im.info.get("pixels")
    except (OSError, ValueError, Image.DecompressionBombError):
        return False


def ensure_asset(p, root, size=(1440,900), variant="terminal"):
    """Content-addressed PNG. Only publish a decoded, verified complete image."""
    _check(size, variant)
    root = Path(root).absolute()
    if any(f.is_symlink() or f.is_junction() for f in (root, *root.parents)):
        raise OSError("场景缓存目录不能经过链接或联接点")
    root.mkdir(parents=True, exist_ok=True)
    inputs = {k:p.get(k) for k in ("seed", "secondary", "mode", "style", "scene", "dark", "light")}
    key = _digest([_VERSION, inputs, size, variant])
    path = root / f"inhue-{key}.png"
    if path.is_symlink() or path.is_junction() or (path.exists() and not path.is_file()):
        raise OSError("场景缓存路径不是普通文件")
    if _valid(path, size, key):
        return path
    pic = render(p, size, variant)
    info = PngImagePlugin.PngInfo()
    info.add_text("recipe", key)
    info.add_text("pixels", hashlib.sha256(pic.tobytes()).hexdigest())
    # Do not evict old versions silently: other profiles and restore points
    # may still refer to them. Publish only if within the storage budget.
    with tempfile.NamedTemporaryFile(dir=root, suffix=".tmp", delete=False) as file:
        tmp = Path(file.name)
    try:
        pic.save(tmp, format="PNG", pnginfo=info)
        if not _valid(tmp, size, key):
            raise OSError("生成的场景图未通过校验")
        usage = sum(f.stat().st_size for f in root.glob("inhue-*.png")
                    if f != path and not f.is_symlink() and not f.is_junction() and f.is_file())
        if usage + tmp.stat().st_size > _CACHE_LIMIT:
            raise OSError(errno.ENOSPC, "场景缓存已达上限，请先检查未使用的资源")
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)
    return path

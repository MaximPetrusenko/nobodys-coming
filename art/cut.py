"""Cut the magenta background out of art/raw/<name>.png, crop and shrink it to sprites/<name>.webp,
and write each sprite's placement (map pixels relative to the footprint centre) into index.html.
usage: cut.py [NAME ...]   (no names = every guide that has a painting to cut it from)"""
import json, pathlib, re, sys
import cv2, numpy as np
from PIL import Image, ImageEnhance

ART = pathlib.Path(__file__).resolve().parent
ROOT = ART.parent
META = json.loads((ART / "guides" / "meta.json").read_text())
PX = 4  # sprite pixels per map pixel: 2x the sharpest screen the map is drawn for

# Accent panels are recoloured to the product's dark-mode brand palette: (hue in degrees, saturation) per alarm route.
# The painted light and wear are kept, so the hue is exact and the brightness is the painting's.
PALETTE = {"pager": (4, .71), "chat": (130, .54), "scale": (44, .75), "silent": (332, .71), "mark": (193, 1.0)}
PAINTED = {"pager": 14, "chat": 172, "silent": 270, "mark": 222}  # the hue the model painted each accent in
MARK = {"command", "gate", "clock", "tower", "dropship"}          # structures that are not alarms

def source(name):
    """(painting to cut, accent it was painted with, accent it should get); (path, None, None) for art with no accent."""
    kind, _, route = name.rpartition("-")
    if name in MARK:
        return ART / "raw" / f"{name}.png", "mark", "mark"
    if route not in PALETTE or not kind:
        return ART / "raw" / f"{name}.png", None, None
    # bone-white panels cannot be told from bare metal, so the yellow variant is made from a coloured painting of the same type
    for r in ([route] if route != "scale" else []) + ["pager", "chat", "silent"]:
        p = ART / "raw" / f"{kind}-{r}.png"
        if p.exists():
            return p, r, route
    return ART / "raw" / f"{name}.png", None, None

def recolour(im, alpha, painted, wanted):
    hsv = cv2.cvtColor(im.clip(0, 255) / 255, cv2.COLOR_RGB2HSV)  # h 0..360, s and v 0..1
    h, s, v = hsv[..., 0], hsv[..., 1], hsv[..., 2]
    d = np.abs((h - PAINTED[painted] + 180) % 360 - 180)
    w = np.clip((40 - d) / 15, 0, 1) * np.clip((s - .22) / .15, 0, 1) * np.clip((v - .1) / .1, 0, 1) * alpha
    core = w > .9
    if core.sum() < 50:
        return im
    th, ts = PALETTE[wanted]
    lift = .75 if wanted == "mark" else float(np.clip(.72 / np.median(v[core]), 1, 1.5))  # brand colours are bright, the dark blue-green is not
    new = np.stack([np.full_like(h, th), np.clip(s * ts / np.median(s[core]), 0, 1), np.clip(v * lift, 0, 1)], axis=2)
    out = im + (cv2.cvtColor(new, cv2.COLOR_HSV2RGB) * 255 - im) * w[..., None]
    got = np.median(cv2.cvtColor(out.clip(0, 255) / 255, cv2.COLOR_RGB2HSV)[..., 0][core])
    assert abs((got - th + 180) % 360 - 180) < 3, (wanted, got)  # the panels really are the brand hue
    return out

def cut(name):
    path, painted, wanted = source(name)
    im = np.asarray(Image.open(path).convert("RGB")).astype(np.float32)
    r, g, b = im[..., 0], im[..., 1], im[..., 2]
    # magenta has red = blue and no green; the |r-b| term keeps violet paint out of the key
    pink = np.minimum(r, b) - g - np.abs(r - b)
    alpha = np.clip((150 - pink) / 90, 0, 1)
    # a keyed patch that does not reach the border is only background if it is clearly magenta (a gap in a lattice, often shaded)
    n, lab = cv2.connectedComponents((alpha < 0.5).astype(np.uint8), connectivity=8)
    flat = lab.ravel()
    is_bg = np.bincount(flat, weights=pink.ravel(), minlength=n) / np.maximum(np.bincount(flat, minlength=n), 1) >= 110
    is_bg[np.unique(np.concatenate([lab[0], lab[-1], lab[:, 0], lab[:, -1]]))] = True
    is_bg[0] = True  # label 0 is everything that was never keyed
    alpha[~is_bg[lab]] = 1
    alpha = cv2.erode(alpha, np.ones((3, 3), np.uint8))
    # take the magenta cast off the rim next to the background
    rim = cv2.dilate((alpha < 0.5).astype(np.uint8), np.ones((9, 9), np.uint8)) > 0
    spill = np.where(rim, np.clip(pink, 0, None), 0)
    im[..., 0] -= spill
    im[..., 2] -= spill
    if painted:
        im = recolour(im, alpha, painted, wanted)

    ys, xs = np.where(alpha > 0.05)
    x0, x1, y0, y1 = xs.min(), xs.max() + 1, ys.min(), ys.max() + 1
    m = META[name]
    k = im.shape[1] / 1024  # the model may not return exactly the guide's size
    F, ax, ay, gb = m["F"] * k, m["ax"] * k, m["ay"] * k, [v * k for v in m["bb"]]
    top = xs[ys < y0 + 0.03 * (y1 - y0)].mean()  # where the highest point is: smoke rises from there
    # the model likes to add a plinth, so stand every painting on its guide's lowest point (the footprint's front corner)
    place = [round(float(v), 1) for v in ((x0 - ax) / F, (gb[3] - (y1 - y0) - ay) / F, (x1 - x0) / F, (y1 - y0) / F, (top - ax) / F)]
    drift = (((x0 + x1) - (gb[0] + gb[2])) / 2 / F, (y1 - gb[3]) / F, (x1 - x0) / (gb[2] - gb[0]))

    a = alpha[y0:y1, x0:x1, None]
    pre = np.concatenate([im[y0:y1, x0:x1] * a, a * 255], axis=2)  # premultiplied, so shrinking makes no halo
    size = (max(1, round((x1 - x0) * PX / F)), max(1, round((y1 - y0) * PX / F)))
    small = cv2.resize(pre, size, interpolation=cv2.INTER_AREA)
    sa = small[..., 3:4] / 255
    rgb = np.where(sa > 0.003, small[..., :3] / np.maximum(sa, 0.003), 0)
    out = np.concatenate([rgb, small[..., 3:4]], axis=2).clip(0, 255).astype(np.uint8)
    Image.fromarray(out, "RGBA").save(ROOT / "sprites" / f"{name}.webp", quality=90, method=6)
    print(f"{name:16} {size[0]}x{size[1]} place={place} drift: x {drift[0]:+.1f} map px, base {drift[1]:+.1f} map px, width x{drift[2]:.2f}")
    return place

if __name__ == "__main__":
    names = sys.argv[1:] or [n for n in sorted(META) if source(n)[0].exists()]
    table_file = ART / "sprites.json"
    table = json.loads(table_file.read_text()) if table_file.exists() else {}
    for name in names:
        table[name] = cut(name)
    table_file.write_text(json.dumps(table, indent=1))
    raw_ground = ART / "raw" / "ground.png"
    if raw_ground.exists():
        # mirror the texture into a 2x2 block so it tiles without seams
        t = Image.open(raw_ground).convert("RGB").resize((256, 256), Image.LANCZOS)
        tile = Image.new("RGB", (512, 512))
        for i, j in ((0, 0), (1, 0), (0, 1), (1, 1)):
            part = t.transpose(Image.FLIP_LEFT_RIGHT) if i else t
            tile.paste(part.transpose(Image.FLIP_TOP_BOTTOM) if j else part, (256 * i, 256 * j))
        ImageEnhance.Brightness(tile).enhance(1.4).save(ROOT / "sprites" / "ground.webp", quality=85, method=6)  # lifted so dark steel stands out
    page = ROOT / "index.html"
    html = page.read_text()
    if "/*SPR*/" in html:
        page.write_text(re.sub(r"/\*SPR\*/.*?/\*END\*/", lambda _: "/*SPR*/" + json.dumps(table, separators=(",", ":")) + "/*END*/", html, flags=re.S))

"""Generate PhoneMic launcher / application icons.

Design: a rounded-square tile with a deep blue gradient, a soft top-left sheen,
an inner bevel, and a white microphone with a soft drop shadow and subtle grille.

Outputs (run from the repo root):
    docs/icon.png                               README / GitHub logo
    pc/assets/icon.ico                          Windows exe icon (multi-size)
    android/.../mipmap-*/ic_launcher.png        legacy launcher icon
    android/.../mipmap-*/ic_launcher_foreground.png  adaptive icon foreground
    android/.../mipmap-anydpi-v26/ic_launcher.xml    adaptive icon
    android/.../drawable/ic_launcher_background.xml  adaptive background

Requires Pillow.  Usage:  python tools/make_icons.py
"""
from __future__ import annotations

import os

import numpy as np
from PIL import Image, ImageDraw, ImageFilter

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ANDROID_RES = os.path.join(
    ROOT, "android", "app", "src", "main", "res"
)

SS = 2                     # supersampling factor
MASTER = 1024              # final master size in px
W = MASTER * SS            # working canvas size

# ---- palette -------------------------------------------------------------
BLUE_TOP = (58, 140, 255)      # #3A8CFF
BLUE_BOTTOM = (8, 54, 140)     # #08368C
WHITE = (255, 255, 255)
MIC_TOP = (255, 255, 255)
MIC_BOTTOM = (219, 233, 255)   # cool white


def _rounded_mask(size: int, radius: int) -> Image.Image:
    mask = Image.new("L", (size, size), 0)
    ImageDraw.Draw(mask).rounded_rectangle(
        [0, 0, size - 1, size - 1], radius=radius, fill=255
    )
    return mask


def _linear_gradient(size: int, c1, c2) -> Image.Image:
    """Diagonal gradient from top-left to bottom-right."""
    y, x = np.mgrid[0:size, 0:size]
    t = (x + y) / (2.0 * (size - 1))
    arr = np.zeros((size, size, 3), dtype=np.float32)
    for i in range(3):
        arr[..., i] = c1[i] * (1.0 - t) + c2[i] * t
    return Image.fromarray(arr.astype(np.uint8), "RGB").convert("RGBA")


def _radial_alpha(size: int, cx: float, cy: float, radius: float,
                  strength: float, power: float = 2.0) -> Image.Image:
    y, x = np.mgrid[0:size, 0:size]
    dist = np.sqrt((x - cx) ** 2 + (y - cy) ** 2) / max(radius, 1.0)
    alpha = np.clip(1.0 - dist, 0.0, 1.0) ** power * strength
    out = np.zeros((size, size, 4), dtype=np.uint8)
    out[..., :3] = 255
    out[..., 3] = (alpha * 255).astype(np.uint8)
    return Image.fromarray(out, "RGBA")


def _mic_shapes(size: int, scale: float = 1.0):
    """Return geometry for the microphone, in a `size`×`size` box."""
    s = size * scale
    cx = size / 2
    top = size * 0.215
    body_w = s * 0.205
    body_h = s * 0.335
    body_box = [cx - body_w / 2, top, cx + body_w / 2, top + body_h]
    cap_radius = body_w / 2

    # The holder wraps the lower half of the capsule and is drawn *behind* it.
    arc_box = [cx - s * 0.150, top + body_h * 0.55,
               cx + s * 0.150, top + body_h * 0.55 + s * 0.200]
    arc_w = max(2, int(s * 0.027))

    stem_top = arc_box[3] - s * 0.004
    stem_bottom = size * 0.715
    stem_w = max(2, int(s * 0.027))
    base_w = s * 0.225
    return {
        "cx": cx, "top": top, "body_box": body_box, "body_w": body_w,
        "body_h": body_h, "cap_radius": cap_radius,
        "arc_box": arc_box, "arc_w": arc_w,
        "stem_top": stem_top, "stem_bottom": stem_bottom, "stem_w": stem_w,
        "base_w": base_w, "unit": s,
    }


def _draw_mic(canvas: Image.Image, geom: dict, shadow: bool = True) -> Image.Image:
    """Draw shadow + white microphone onto `canvas` (RGBA)."""
    w = canvas.size[0]
    d = ImageDraw.Draw(canvas)
    u = geom["unit"]
    cx = geom["cx"]
    body_box = geom["body_box"]

    if shadow:
        shadow_layer = Image.new("RGBA", canvas.size, (0, 0, 0, 0))
        sd = ImageDraw.Draw(shadow_layer)
        off = max(2, int(u * 0.016))
        # capsule shadow
        sd.rounded_rectangle(
            [body_box[0], body_box[1] + off, body_box[2], body_box[3] + off],
            radius=geom["cap_radius"], fill=(2, 18, 50, 115),
        )
        # holder + stem shadow
        sd.arc(geom["arc_box"], start=-20, end=200, fill=(2, 18, 50, 105),
               width=geom["arc_w"])
        sd.line([(cx, geom["stem_top"] + off), (cx, geom["stem_bottom"] + off)],
                fill=(2, 18, 50, 95), width=geom["stem_w"])
        sd.line([(cx - geom["base_w"] / 2, geom["stem_bottom"] + off),
                 (cx + geom["base_w"] / 2, geom["stem_bottom"] + off)],
                fill=(2, 18, 50, 95), width=geom["stem_w"])
        shadow_layer = shadow_layer.filter(ImageFilter.GaussianBlur(u * 0.022))
        canvas.alpha_composite(shadow_layer)
        d = ImageDraw.Draw(canvas)

    # ---- holder + stand (drawn first so the capsule sits in front) ----
    d.arc(geom["arc_box"], start=-20, end=200, fill=WHITE, width=geom["arc_w"])
    d.line([(cx, geom["stem_top"]), (cx, geom["stem_bottom"])],
           fill=WHITE, width=geom["stem_w"])
    d.line([(cx - geom["base_w"] / 2, geom["stem_bottom"]),
            (cx + geom["base_w"] / 2, geom["stem_bottom"])],
           fill=WHITE, width=geom["stem_w"])
    # rounded caps at stem/base ends
    r = geom["stem_w"] / 2
    for px, py in ((cx, geom["stem_bottom"]), (cx - geom["base_w"] / 2, geom["stem_bottom"]),
                   (cx + geom["base_w"] / 2, geom["stem_bottom"])):
        d.ellipse([px - r, py - r, px + r, py + r], fill=WHITE)

    # ---- capsule with a soft cylindrical gradient ----
    bw = int(body_box[2] - body_box[0])
    bh = int(body_box[3] - body_box[1])
    ys = np.linspace(0.0, 1.0, bh)[:, None]
    base = np.zeros((bh, bw, 3), dtype=np.float32)
    for i in range(3):
        base[..., i] = MIC_TOP[i] * (1.0 - ys) + MIC_BOTTOM[i] * ys
    xs = np.linspace(0.0, 1.0, bw)[None, :]
    # darker on the right, a soft specular band near the left third
    shade = 1.0 - 0.075 * xs + 0.06 * np.exp(-((xs - 0.24) / 0.16) ** 2)
    arr = np.clip(base * shade[..., None], 0, 255).astype(np.uint8)
    cap = Image.fromarray(arr, "RGB").convert("RGBA")
    cap_mask = Image.new("L", (bw, bh), 0)
    ImageDraw.Draw(cap_mask).rounded_rectangle(
        [0, 0, bw - 1, bh - 1], radius=int(geom["cap_radius"]), fill=255
    )
    cap.putalpha(cap_mask)
    canvas.alpha_composite(cap, (int(body_box[0]), int(body_box[1])))

    # ---- grille slots ----
    slots = 3
    slot_w = bw * 0.44
    for i in range(slots):
        yy = body_box[1] + bh * (0.60 + i * 0.105)
        d.rounded_rectangle(
            [cx - slot_w / 2, yy, cx + slot_w / 2, yy + max(2, u * 0.007)],
            radius=max(1, int(u * 0.0035)), fill=(40, 96, 180, 58),
        )
    return canvas


def render_tile() -> Image.Image:
    """Full legacy launcher tile (opaque, rounded corners)."""
    tile = _linear_gradient(W, BLUE_TOP, BLUE_BOTTOM)

    # soft top-left sheen, like light falling on glass
    tile.alpha_composite(_radial_alpha(W, W * 0.30, W * 0.20, W * 0.92, 0.28))
    tile.alpha_composite(_radial_alpha(W, W * 0.16, W * 0.08, W * 0.42, 0.18, power=1.4))
    # gentle vignette bottom-right for depth
    vignette = _radial_alpha(W, W * 0.82, W * 0.92, W * 0.95, 0.30)
    dark = Image.new("RGBA", (W, W), (3, 20, 55, 0))
    dark.putalpha(vignette.getchannel("A"))
    tile.alpha_composite(dark)

    geom = _mic_shapes(W)
    tile = _draw_mic(tile, geom)

    # inner bevel: light top edge + a soft dark shadow along the bottom
    bevel = Image.new("RGBA", (W, W), (0, 0, 0, 0))
    bd = ImageDraw.Draw(bevel)
    inset = max(1, int(W * 0.006))
    radius = int(W * 0.225)
    bd.rounded_rectangle(
        [inset, inset, W - 1 - inset, W - 1 - inset], radius=radius,
        outline=(255, 255, 255, 55), width=max(1, int(W * 0.0035)),
    )
    tile.alpha_composite(bevel)

    bottom_shadow = Image.new("RGBA", (W, W), (0, 0, 0, 0))
    sd = ImageDraw.Draw(bottom_shadow)
    sd.rounded_rectangle(
        [inset, inset, W - 1 - inset, W - 1 - inset], radius=radius,
        outline=(2, 14, 45, 150), width=max(2, int(W * 0.008)),
    )
    bottom_shadow = bottom_shadow.filter(ImageFilter.GaussianBlur(W * 0.006))
    ys = np.linspace(0.0, 1.0, W)[:, None]
    fade = np.clip((ys - 0.45) / 0.55, 0.0, 1.0) ** 1.5
    alpha = (np.asarray(bottom_shadow.getchannel("A"), dtype=np.float32) * fade)
    bottom_shadow.putalpha(Image.fromarray(alpha.astype(np.uint8), "L"))
    tile.alpha_composite(bottom_shadow)

    tile.putalpha(_rounded_mask(W, radius))
    return tile.resize((MASTER, MASTER), Image.LANCZOS)


def render_foreground() -> Image.Image:
    """Adaptive-icon foreground: transparent, mic + glow only."""
    fg = Image.new("RGBA", (W, W), (0, 0, 0, 0))
    # subtle halo so the mic does not sit flat on the gradient
    fg.alpha_composite(_radial_alpha(W, W * 0.5, W * 0.47, W * 0.40, 0.16, power=1.6))
    geom = _mic_shapes(W, scale=0.92)
    fg = _draw_mic(fg, geom)
    return fg.resize((MASTER, MASTER), Image.LANCZOS)


def save_android() -> None:
    legacy_sizes = {"mdpi": 48, "hdpi": 72, "xhdpi": 96, "xxhdpi": 144, "xxxhdpi": 192}
    fg_sizes = {"mdpi": 108, "hdpi": 162, "xhdpi": 216, "xxhdpi": 324, "xxxhdpi": 432}

    master = render_tile()
    fg_master = render_foreground()
    os.makedirs(os.path.join(ANDROID_RES, "mipmap-anydpi-v26"), exist_ok=True)
    os.makedirs(os.path.join(ANDROID_RES, "drawable"), exist_ok=True)

    for dpi, px in legacy_sizes.items():
        folder = os.path.join(ANDROID_RES, f"mipmap-{dpi}")
        os.makedirs(folder, exist_ok=True)
        master.resize((px, px), Image.LANCZOS).save(
            os.path.join(folder, "ic_launcher.png")
        )
    for dpi, px in fg_sizes.items():
        folder = os.path.join(ANDROID_RES, f"mipmap-{dpi}")
        fg_master.resize((px, px), Image.LANCZOS).save(
            os.path.join(folder, "ic_launcher_foreground.png")
        )

    with open(os.path.join(ANDROID_RES, "mipmap-anydpi-v26", "ic_launcher.xml"),
              "w", encoding="utf-8", newline="\n") as fh:
        fh.write(
            '<?xml version="1.0" encoding="utf-8"?>\n'
            '<adaptive-icon xmlns:android="http://schemas.android.com/apk/res/android">\n'
            '    <background android:drawable="@drawable/ic_launcher_background" />\n'
            '    <foreground android:drawable="@mipmap/ic_launcher_foreground" />\n'
            '</adaptive-icon>\n'
        )

    with open(os.path.join(ANDROID_RES, "drawable", "ic_launcher_background.xml"),
              "w", encoding="utf-8", newline="\n") as fh:
        fh.write(
            '<?xml version="1.0" encoding="utf-8"?>\n'
            '<shape xmlns:android="http://schemas.android.com/apk/res/android"\n'
            '    android:shape="rectangle">\n'
            '    <gradient\n'
            '        android:angle="315"\n'
            '        android:startColor="#3A8CFF"\n'
            '        android:endColor="#08368C"\n'
            '        android:type="linear" />\n'
            '</shape>\n'
        )

    master.resize((512, 512), Image.LANCZOS).save(
        os.path.join(ROOT, "docs", "icon.png")
    )
    master.save(
        os.path.join(ROOT, "pc", "assets", "icon.ico"),
        sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)],
    )
    print("icons written")


if __name__ == "__main__":
    save_android()

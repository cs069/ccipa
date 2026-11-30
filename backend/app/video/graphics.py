"""Original graphics drawn with Pillow: scene cards, intro/outro, thumbnails.

Nothing here uses frames from the source video: every visual is generated from the script
(scene text and visual description) and the channel branding.
"""

from __future__ import annotations

import os
import re
from functools import lru_cache

from PIL import Image, ImageDraw, ImageFont

from app.core.config import get_settings

DEMO_MARK = "DEMO - NOT FOR PUBLISHING"


def _rgb(hex_color: str) -> tuple[int, int, int]:
    h = hex_color.lstrip("#")
    if len(h) != 6:
        return (18, 53, 91)
    return (int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16))


# Fonts that can draw Chinese creator names in attributions (first one found is used).
CJK_FONT_CANDIDATES = (
    r"C:\Windows\Fonts\msyh.ttc",
    r"C:\Windows\Fonts\simhei.ttf",
    r"C:\Windows\Fonts\simsun.ttc",
    "/System/Library/Fonts/PingFang.ttc",
    "/System/Library/Fonts/STHeiti Light.ttc",
    "/Library/Fonts/Arial Unicode.ttf",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/noto-cjk/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/google-noto-cjk/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc",
    "/usr/share/fonts/truetype/wqy/wqy-microhei.ttc",
)
_CJK = re.compile(r"[\u2e80-\u9fff\uf900-\ufaff\uff00-\uffef]")


def has_cjk(text: str) -> bool:
    return bool(_CJK.search(text))


@lru_cache(maxsize=1)
def cjk_font_path() -> str | None:
    s = get_settings()
    for path in (s.cjk_font_path, *CJK_FONT_CANDIDATES):
        if path and os.path.isfile(path):
            return path
    return None


@lru_cache(maxsize=64)
def font(size: int, cjk: bool = False) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    size = max(8, size)
    paths = [cjk_font_path()] if cjk else []
    paths.append(get_settings().font_path)
    for path in paths:
        if path:
            try:
                return ImageFont.truetype(path, size)
            except OSError:
                continue
    return ImageFont.load_default(size)


def drawable(text: str) -> str:
    """Text safe to draw: CJK is kept only when a CJK-capable font is available; otherwise
    it is removed and the viewer is pointed to the full credit in the description."""
    if not has_cjk(text) or cjk_font_path():
        return text
    cleaned = re.sub(r"\s{2,}", " ", _CJK.sub("", text)).strip()
    return f"{cleaned} (full credit in the description)"


def wrap(draw: ImageDraw.ImageDraw, text: str, fnt, max_width: int, max_lines: int) -> list[str]:
    words: list[str] = []
    for word in text.split():
        if draw.textlength(word, font=fnt) <= max_width:
            words.append(word)
            continue
        piece = ""
        for ch in word:  # break unspaced text (e.g. Chinese) by character
            if piece and draw.textlength(piece + ch, font=fnt) > max_width:
                words.append(piece)
                piece = ""
            piece += ch
        if piece:
            words.append(piece)
    lines: list[str] = []
    current = ""
    for word in words:
        trial = f"{current} {word}".strip()
        if draw.textlength(trial, font=fnt) <= max_width or not current:
            current = trial
        else:
            lines.append(current)
            current = word
    if current:
        lines.append(current)
    if len(lines) > max_lines:
        lines = lines[:max_lines]
        lines[-1] = lines[-1].rstrip(".,;: ") + "..."
    return lines


def _background(w: int, h: int) -> Image.Image:
    s = get_settings()
    top = _rgb(s.brand_primary_color)
    bottom = tuple(max(0, int(c * 0.35)) for c in top)
    img = Image.new("RGB", (w, h), top)
    draw = ImageDraw.Draw(img)
    for y in range(h):
        t = y / max(1, h - 1)
        draw.line(
            [(0, y), (w, y)],
            fill=tuple(int(a + (b - a) * t) for a, b in zip(top, bottom, strict=True)),
        )
    return img


def _centered(draw, lines, fnt, w, y, fill, spacing) -> int:
    for line in lines:
        lw = draw.textlength(line, font=fnt)
        draw.text(((w - lw) / 2, y), line, font=fnt, fill=fill)
        y += spacing
    return y


def _demo_mark(draw: ImageDraw.ImageDraw, w: int, h: int) -> None:
    fnt = font(max(10, w // 30))
    tw = draw.textlength(DEMO_MARK, font=fnt)
    draw.rectangle([0, 0, w, int(w / 30 * 1.6)], fill=(180, 0, 0))
    draw.text(((w - tw) / 2, int(w / 30 * 0.25)), DEMO_MARK, font=fnt, fill="white")


def scene_frame(
    w: int,
    h: int,
    *,
    heading: str,
    visual: str,
    caption: str | None,
    index: int,
    total: int,
    demo: bool,
) -> Image.Image:
    s = get_settings()
    accent = _rgb(s.brand_accent_color)
    img = _background(w, h)
    draw = ImageDraw.Draw(img)
    unit = min(w, h)
    pad = unit // 14
    # Channel name and progress.
    small = font(unit // 30)
    draw.text((pad, pad), s.channel_name, font=small, fill=(235, 235, 235))
    bar_y = pad + unit // 22
    draw.rectangle([pad, bar_y, w - pad, bar_y + max(2, unit // 160)], fill=(90, 110, 140))
    done = pad + int((w - 2 * pad) * (index + 1) / max(1, total))
    draw.rectangle([pad, bar_y, done, bar_y + max(2, unit // 160)], fill=accent)
    # Heading.
    heading, visual = drawable(heading), drawable(visual)
    caption = drawable(caption) if caption else caption
    hfont = font(unit // 16, cjk=has_cjk(heading))
    y = bar_y + unit // 18
    for line in wrap(draw, heading, hfont, w - 2 * pad, 2):
        draw.text((pad, y), line, font=hfont, fill="white")
        y += int(unit / 16 * 1.25)
    # Original "graphic": a numbered concept card describing the visual.
    card_top = y + unit // 25
    card_bottom = int(h * (0.62 if h > w else 0.70))
    draw.rounded_rectangle(
        [pad, card_top, w - pad, card_bottom],
        radius=unit // 30,
        fill=(255, 255, 255),
        outline=accent,
        width=max(2, unit // 120),
    )
    r = unit // 12
    cx, cy = pad + r + unit // 30, card_top + r + unit // 30
    draw.ellipse([cx - r, cy - r, cx + r, cy + r], fill=accent)
    num = str(index + 1)
    nf = font(int(r * 1.1))
    draw.text(
        (cx - draw.textlength(num, font=nf) / 2, cy - r * 0.62),
        num,
        font=nf,
        fill=_rgb(s.brand_primary_color),
    )
    vfont = font(unit // 20, cjk=has_cjk(visual))
    vy = cy + r + unit // 30
    for line in wrap(draw, visual, vfont, w - 2 * pad - unit // 15, 6):
        if vy > card_bottom - unit // 15:
            break
        draw.text((pad + unit // 30, vy), line, font=vfont, fill=(30, 30, 30))
        vy += int(unit / 20 * 1.3)
    # Burned-in caption.
    if caption:
        cfont = font(unit // 17, cjk=has_cjk(caption))
        lines = wrap(draw, caption, cfont, w - 2 * pad - unit // 20, 3)
        line_h = int(unit / 17 * 1.3)
        box_h = line_h * len(lines) + unit // 25
        box_top = h - pad - box_h - (unit // 6 if h > w else 0)
        draw.rounded_rectangle(
            [pad, box_top, w - pad, box_top + box_h], radius=unit // 40, fill=(0, 0, 0)
        )
        _centered(draw, lines, cfont, w, box_top + unit // 50, (255, 255, 255), line_h)
    if demo:
        _demo_mark(draw, w, h)
    return img


def title_card(w: int, h: int, *, title: str, subtitle: str, demo: bool) -> Image.Image:
    s = get_settings()
    img = _background(w, h)
    draw = ImageDraw.Draw(img)
    unit = min(w, h)
    pad = unit // 12
    title = drawable(title)
    tfont = font(unit // 11, cjk=has_cjk(title))
    lines = wrap(draw, title, tfont, w - 2 * pad, 4)
    line_h = int(unit / 11 * 1.2)
    y = (h - line_h * len(lines)) // 2 - unit // 12
    y = _centered(draw, lines, tfont, w, y, "white", line_h)
    accent = _rgb(s.brand_accent_color)
    draw.rectangle(
        [
            w // 2 - unit // 6,
            y + unit // 40,
            w // 2 + unit // 6,
            y + unit // 40 + max(3, unit // 90),
        ],
        fill=accent,
    )
    subtitle = drawable(subtitle)
    sfont = font(unit // 26, cjk=has_cjk(subtitle))
    _centered(
        draw,
        wrap(draw, subtitle, sfont, w - 2 * pad, 6),
        sfont,
        w,
        y + unit // 15,
        (230, 230, 230),
        int(unit / 26 * 1.35),
    )
    if demo:
        _demo_mark(draw, w, h)
    return img


def thumbnail(w: int, h: int, *, title: str, demo: bool) -> Image.Image:
    s = get_settings()
    img = _background(w, h)
    draw = ImageDraw.Draw(img)
    unit = min(w, h)
    pad = unit // 14
    accent = _rgb(s.brand_accent_color)
    draw.rectangle([0, h - unit // 10, w, h], fill=accent)
    title = drawable(title)
    tfont = font(unit // 7, cjk=has_cjk(title))
    lines = wrap(draw, title.upper(), tfont, w - 2 * pad, 4)
    line_h = int(unit / 7 * 1.12)
    y = (h - line_h * len(lines)) // 2 - unit // 20
    for line in lines:
        lw = draw.textlength(line, font=tfont)
        x = (w - lw) / 2
        draw.text((x + unit // 120, y + unit // 120), line, font=tfont, fill=(0, 0, 0))
        draw.text((x, y), line, font=tfont, fill="white")
        y += line_h
    cfont = font(unit // 24)
    draw.text(
        (pad, h - unit // 10 + unit // 40),
        s.channel_name,
        font=cfont,
        fill=_rgb(s.brand_primary_color),
    )
    if demo:
        _demo_mark(draw, w, h)
    return img

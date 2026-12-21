"""Platform-neutral Pillow rendering of the floating dictation pill."""

from __future__ import annotations

import math
import os
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont

LOGICAL_W = 460
LOGICAL_H = 68
PILL = (8, 6, 452, 58)
CENTER_Y = 32
SUPERSAMPLE = 2

BG = (22, 25, 32, 251)
BORDER = (49, 55, 69, 255)
TEXT = (244, 246, 250, 255)
MUTED = (156, 165, 181, 255)
RED = (255, 92, 98, 255)
RED_BAR = (255, 122, 128, 255)
ACCENT = (122, 162, 255, 255)
GREEN = (61, 220, 151, 255)
AMBER = (255, 179, 71, 255)
GREY = (128, 137, 153, 255)
TRACK = (62, 69, 84, 255)

def _resolve_fonts() -> tuple[Path, Path]:
    """Return (semibold, regular) font paths for the current platform."""
    if os.name == "nt":
        base = Path("C:/Windows/Fonts")
        return base / "seguisb.ttf", base / "segoeui.ttf"
    for base in (
        Path("/usr/share/fonts/truetype/dejavu"),
        Path("/usr/share/fonts/truetype/noto"),
        Path("/usr/share/fonts/truetype/liberation"),
        Path("/usr/share/fonts"),
    ):
        for bold_name, reg_name in (
            ("DejaVuSans-Bold.ttf", "DejaVuSans.ttf"),
            ("NotoSans-Bold.ttf", "NotoSans-Regular.ttf"),
        ):
            b = base / bold_name
            r = base / reg_name
            if b.exists() and r.exists():
                return b, r
    # No known font: let Pillow use its bundled default (TrueType) font.
    return Path("DejaVuSans-Bold.ttf"), Path("DejaVuSans.ttf")


_SEMIBOLD, _REGULAR = _resolve_fonts()


class PillRenderer:
    def __init__(self, scale: float) -> None:
        self.scale = scale
        self.logical_scale = scale * SUPERSAMPLE
        self.phys_w = max(1, int(round(LOGICAL_W * scale)))
        self.phys_h = max(1, int(round(LOGICAL_H * scale)))
        self.w = max(1, int(round(LOGICAL_W * self.logical_scale)))
        self.h = max(1, int(round(LOGICAL_H * self.logical_scale)))
        self._fonts: dict[tuple[str, int], ImageFont.FreeTypeFont] = {}
        self._bg = self._build_background()

    def _px(self, value: float) -> float:
        return value * self.logical_scale

    def _xy(self, x: float, y: float) -> tuple[float, float]:
        return x * self.logical_scale, y * self.logical_scale

    def _box(self, box: tuple[float, float, float, float]):
        return tuple(self._px(v) for v in box)

    def _font(self, path: Path, logical_px: float) -> ImageFont.FreeTypeFont:
        size = max(6, int(round(self._px(logical_px))))
        key = (str(path), size)
        font = self._fonts.get(key)
        if font is None:
            kwargs: dict = {}
            if os.name != "nt":
                # With GTK initialised in the same process, Pillow's RAQM text
                # layout returns absurd advances (millions of px), which makes
                # the glyph bitmap a "decompression bomb".  BASIC layout is
                # correct (and this UI only renders plain Latin text).
                try:
                    kwargs["layout_engine"] = ImageFont.Layout.BASIC
                except AttributeError:
                    pass
            try:
                font = ImageFont.truetype(str(path), size, **kwargs)
            except OSError:
                font = ImageFont.load_default(size) if hasattr(ImageFont, "load_default") else ImageFont.load_default()
            self._fonts[key] = font
        return font

    def _build_background(self) -> Image.Image:
        shadow = Image.new("RGBA", (self.w, self.h), (0, 0, 0, 0))
        sd = ImageDraw.Draw(shadow)
        sd.rounded_rectangle(
            self._box((PILL[0] + 1, PILL[1] + 2, PILL[2] - 1, PILL[3] + 2)),
            radius=self._px(25),
            fill=(0, 0, 0, 150),
        )
        shadow = shadow.filter(ImageFilter.GaussianBlur(self._px(5.5)))
        img = Image.new("RGBA", (self.w, self.h), (0, 0, 0, 0))
        img = Image.alpha_composite(img, shadow)
        d = ImageDraw.Draw(img)
        d.rounded_rectangle(
            self._box(PILL),
            radius=self._px(26),
            fill=BG,
            outline=BORDER,
            width=max(1, int(round(self._px(1)))),
        )
        return img

    def render(
        self,
        mode: str,
        t: float = 0.0,
        elapsed: float = 0.0,
        levels: list[float] | None = None,
        title: str | None = None,
        detail: str | None = None,
        hint: str | None = None,
    ) -> Image.Image:
        img = self._bg.copy()
        draw = ImageDraw.Draw(img, "RGBA")
        cx, cy = 34.0, float(CENTER_Y)

        if mode == "recording":
            title = title or "Listening"
            pulse = (math.sin(t * 4.6) + 1.0) / 2.0
            glow = Image.new("RGBA", img.size, (0, 0, 0, 0))
            gd = ImageDraw.Draw(glow)
            gr = 8.0 + 1.8 * pulse
            gd.ellipse(self._box((cx - gr, cy - gr, cx + gr, cy + gr)), fill=(255, 92, 98, int(42 + 46 * pulse)))
            img = Image.alpha_composite(img, glow)
            draw = ImageDraw.Draw(img, "RGBA")
            r = 5.0
            draw.ellipse(self._box((cx - r, cy - r, cx + r, cy + r)), fill=RED)
        elif mode == "busy":
            title = title or "Transcribing…"
            track_r = 6.2
            draw.arc(
                self._box((cx - track_r, cy - track_r, cx + track_r, cy + track_r)),
                start=0,
                end=360,
                fill=TRACK,
                width=max(2, int(round(self._px(2.0)))),
            )
            start = (t * 320.0) % 360.0
            draw.arc(
                self._box((cx - track_r, cy - track_r, cx + track_r, cy + track_r)),
                start=start,
                end=start + 250,
                fill=ACCENT,
                width=max(2, int(round(self._px(2.3)))),
            )
        elif mode == "success":
            title = title or "Inserted"
            r = 7.4
            draw.ellipse(self._box((cx - r, cy - r, cx + r, cy + r)), fill=GREEN)
            pts = [self._xy(30.4, 32.4), self._xy(33.2, 35.2), self._xy(37.8, 29.6)]
            draw.line(pts, fill=(12, 24, 20, 255), width=max(2, int(round(self._px(2.2)))), joint="curve")
        elif mode in ("error", "warning"):
            title = title or ("Something went wrong" if mode == "error" else "No speech detected")
            color = RED if mode == "error" else AMBER
            r = 7.4
            draw.ellipse(self._box((cx - r, cy - r, cx + r, cy + r)), fill=color)
            ex_font = self._font(_SEMIBOLD, 12.0)
            draw.text(self._xy(cx, cy + 0.5), "!", font=ex_font, fill=(20, 18, 16, 255), anchor="mm")
        elif mode == "muted":
            title = title or "Cancelled"
            r = 7.2
            draw.ellipse(self._box((cx - r, cy - r, cx + r, cy + r)), fill=(72, 80, 96, 255))
            draw.line([self._xy(cx - 3.2, cy), self._xy(cx + 3.2, cy)], fill=(225, 230, 238, 255), width=max(2, int(round(self._px(2.0)))))
        else:
            title = title or ""

        title_font = self._font(_SEMIBOLD, 15.0)
        detail_font = self._font(_REGULAR, 13.5)
        hint_font = self._font(_REGULAR, 11.5)

        title_x = 50.0
        draw.text(self._xy(title_x, CENTER_Y), title, font=title_font, fill=TEXT, anchor="lm")
        title_w = draw.textlength(title, font=title_font) / self.logical_scale

        if detail is None and mode == "recording":
            detail = f"{int(elapsed) // 60}:{int(elapsed) % 60:02d}"
        if detail:
            detail_x = title_x + title_w + 10.0
            draw.text(self._xy(detail_x, CENTER_Y + 0.5), detail, font=detail_font, fill=MUTED, anchor="lm")

        if hint is None and mode == "recording":
            hint = "Win+H stop · Esc cancel"
        elif hint is None and mode == "busy":
            hint = "On-device"
        if hint:
            draw.text(self._xy(PILL[2] - 20.0, CENTER_Y + 0.5), hint, font=hint_font, fill=MUTED, anchor="rm")

        if mode == "recording":
            vals = list(levels or [])[-5:]
            vals = ([0.0] * (5 - len(vals))) + vals
            base_x = 226.0
            spacing = 8.0
            for i, lv in enumerate(vals):
                lv = min(1.0, max(0.0, float(lv)))
                h = 4.0 + lv * 17.0
                x = base_x + (i - 2) * spacing
                draw.rounded_rectangle(
                    self._box((x - 1.6, CENTER_Y - h / 2.0, x + 1.6, CENTER_Y + h / 2.0)),
                    radius=self._px(1.6),
                    fill=RED_BAR,
                )

        if img.size != (self.phys_w, self.phys_h):
            img = img.resize((self.phys_w, self.phys_h), Image.Resampling.LANCZOS)
        return img



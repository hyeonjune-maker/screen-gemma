from __future__ import annotations

import ctypes
import sys
import tkinter as tk
from tkinter import font as tkfont

from .capture import virtual_screen_rect
from .translator import OverlayLine


TRANSPARENT = "#ff00ff"


class OverlayWindow:
    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        self.window = tk.Toplevel(root)
        self.window.withdraw()
        self.window.overrideredirect(True)
        self.window.attributes("-topmost", True)
        try:
            self.window.attributes("-transparentcolor", TRANSPARENT)
        except tk.TclError:
            self.window.attributes("-alpha", 0.88)
        self.canvas = tk.Canvas(self.window, bg=TRANSPARENT, highlightthickness=0, bd=0)
        self.canvas.pack(fill="both", expand=True)
        self.virtual = virtual_screen_rect()
        self._layout()
        self.text_font = tkfont.Font(family="Malgun Gothic", size=20, weight="bold")
        self.source_font = tkfont.Font(family="Malgun Gothic", size=11)
        self._font_cache: dict[int, tkfont.Font] = {}
        self.capture_excluded = False
        self._suspend_was_visible = False
        self.root.after(50, self._exclude_from_capture)

    def _exclude_from_capture(self) -> None:
        if sys.platform != "win32":
            return
        try:
            self.window.update_idletasks()
            raw_hwnd = int(self.window.winfo_id())
            user32 = ctypes.WinDLL("user32", use_last_error=True)
            user32.GetAncestor.argtypes = [ctypes.c_void_p, ctypes.c_uint]
            user32.GetAncestor.restype = ctypes.c_void_p
            user32.SetWindowDisplayAffinity.argtypes = [ctypes.c_void_p, ctypes.c_uint]
            user32.SetWindowDisplayAffinity.restype = ctypes.c_bool
            hwnd = user32.GetAncestor(raw_hwnd, 2) or raw_hwnd
            wda_exclude_from_capture = 0x00000011
            wda_monitor = 0x00000001
            ok = bool(user32.SetWindowDisplayAffinity(hwnd, wda_exclude_from_capture))
            if not ok:
                ok = bool(user32.SetWindowDisplayAffinity(hwnd, wda_monitor))
            self.capture_excluded = ok
        except Exception:
            self.capture_excluded = False

    def _layout(self) -> None:
        self.virtual = virtual_screen_rect()
        width = self.virtual.width
        height = self.virtual.height
        self.window.geometry(f"{width}x{height}+{self.virtual.left}+{self.virtual.top}")

    def _x(self, absolute_x: int) -> int:
        return absolute_x - self.virtual.left

    def _y(self, absolute_y: int) -> int:
        return absolute_y - self.virtual.top

    def hide(self) -> None:
        self.canvas.delete("all")
        self.window.withdraw()

    def suspend_for_capture(self) -> None:
        if self.capture_excluded:
            self._suspend_was_visible = False
            return
        self._suspend_was_visible = self.window.state() != "withdrawn"
        if self._suspend_was_visible:
            self.window.withdraw()
            self.window.update_idletasks()

    def resume_after_capture(self) -> None:
        if self._suspend_was_visible:
            self.window.deiconify()
            self.window.update_idletasks()
        self._suspend_was_visible = False

    def _font_for_size(self, size: int) -> tkfont.Font:
        font = self._font_cache.get(size)
        if font is None:
            font = tkfont.Font(family="Malgun Gothic", size=size, weight="normal")
            self._font_cache[size] = font
        return font

    def _font_for_box(self, text: str, width: int, height: int) -> tkfont.Font:
        size = max(8, min(26, int(height * 0.72)))
        max_width = max(24, width - 6)
        while size > 7:
            font = self._font_for_size(size)
            line_height = font.metrics("linespace")
            if font.measure(text) <= max_width and line_height <= height + 2:
                return font
            size -= 1
        return self._font_for_size(7)

    def show_lines(self, region: tuple[int, int, int, int], lines: tuple[OverlayLine, ...]) -> None:
        visible = [line for line in lines if line.translated_text.strip()]
        if not visible:
            self.hide()
            return
        self._layout()
        self.window.deiconify()
        if not self.capture_excluded:
            self._exclude_from_capture()
        self.canvas.delete("all")

        region_left, region_top, region_right, region_bottom = region
        canvas_region_left = self._x(region_left)
        canvas_region_top = self._y(region_top)
        canvas_region_right = self._x(region_right)
        canvas_region_bottom = self._y(region_bottom)

        for line in visible:
            x, y, width, height = line.bbox
            text = line.translated_text.strip()
            font = self._font_for_box(text, width, height)
            text_width = font.measure(text)

            left = canvas_region_left + x - 2
            top = canvas_region_top + y - 1
            max_right = canvas_region_right - 4
            box_width = min(max_right - left, max(width + 4, text_width + 8))
            right = min(max_right, left + box_width)
            wrap_width = max(24, right - left - 6)

            line_height = font.metrics("linespace")
            box_height = max(height + 2, line_height + 2)
            bottom = min(canvas_region_bottom, top + box_height)
            if bottom - top < line_height + 3:
                top = max(canvas_region_top, bottom - line_height - 4)

            self.canvas.create_rectangle(
                left,
                top,
                right,
                bottom,
                fill="#e8f5ee",
                outline="#9fcfbc",
                width=1,
                stipple="gray75",
            )
            self.canvas.create_text(
                left + 3,
                top + 1,
                text=text,
                fill="#20342d",
                font=font,
                anchor="nw",
                width=wrap_width,
            )

    def show_panel(self, region: tuple[int, int, int, int], translated: str, source: str = "") -> None:
        if not translated.strip():
            self.hide()
            return
        self._layout()
        self.window.deiconify()
        if not self.capture_excluded:
            self._exclude_from_capture()
        self.canvas.delete("all")

        left, top, right, bottom = region
        width = max(260, right - left)
        margin = 18
        wrap_width = max(220, width - margin * 2)
        approx_lines = max(2, min(7, translated.count("\n") + len(translated) // 34 + 1))
        panel_height = 34 + approx_lines * 31
        if source:
            panel_height += 28

        panel_left = self._x(left) + 8
        panel_right = self._x(right) - 8
        panel_bottom = self._y(bottom) - 12
        panel_top = max(self._y(top) + 8, panel_bottom - panel_height)

        self.canvas.create_rectangle(
            panel_left,
            panel_top,
            panel_right,
            panel_bottom,
            fill="#eef3ff",
            outline="#adc4ef",
            width=2,
            stipple="gray75",
        )
        if source:
            self.canvas.create_text(
                panel_left + margin,
                panel_top + 16,
                text=source[:180],
                fill="#6d7582",
                font=self.source_font,
                anchor="nw",
                width=wrap_width,
            )
            text_y = panel_top + 43
        else:
            text_y = panel_top + 22
        self.canvas.create_text(
            panel_left + margin,
            text_y,
            text=translated,
            fill="#263248",
            font=self.text_font,
            anchor="nw",
            width=wrap_width,
        )

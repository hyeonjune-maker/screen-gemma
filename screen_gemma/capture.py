from __future__ import annotations

import base64
from dataclasses import dataclass
from io import BytesIO
import sys
from typing import Iterable

from PIL import Image, ImageGrab


@dataclass(frozen=True, slots=True)
class Rect:
    left: int
    top: int
    right: int
    bottom: int

    @property
    def width(self) -> int:
        return max(0, self.right - self.left)

    @property
    def height(self) -> int:
        return max(0, self.bottom - self.top)

    def normalized(self) -> "Rect":
        left, right = sorted((self.left, self.right))
        top, bottom = sorted((self.top, self.bottom))
        return Rect(left, top, right, bottom)

    def as_bbox(self) -> tuple[int, int, int, int]:
        rect = self.normalized()
        return (rect.left, rect.top, rect.right, rect.bottom)


def set_dpi_awareness() -> None:
    if sys.platform != "win32":
        return
    try:
        import ctypes

        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(2)
        except Exception:
            ctypes.windll.user32.SetProcessDPIAware()
    except Exception:
        pass


def virtual_screen_rect() -> Rect:
    if sys.platform == "win32":
        try:
            import ctypes

            user32 = ctypes.windll.user32
            left = int(user32.GetSystemMetrics(76))
            top = int(user32.GetSystemMetrics(77))
            width = int(user32.GetSystemMetrics(78))
            height = int(user32.GetSystemMetrics(79))
            if width > 0 and height > 0:
                return Rect(left, top, left + width, top + height)
        except Exception:
            pass

    image = ImageGrab.grab(all_screens=True)
    return Rect(0, 0, image.width, image.height)


def grab_region(region: tuple[int, int, int, int]) -> Image.Image:
    image = ImageGrab.grab(bbox=region, all_screens=True)
    return image.convert("RGB")


def image_signature(image: Image.Image, size: tuple[int, int] = (32, 18)) -> str:
    small = image.convert("L").resize(size, Image.Resampling.BILINEAR)
    pixels = small.tobytes()
    mean = sum(pixels) / max(1, len(pixels))
    bits: list[str] = []
    value = 0
    count = 0
    for pixel in pixels:
        value = (value << 1) | (1 if pixel >= mean else 0)
        count += 1
        if count == 8:
            bits.append(f"{value:02x}")
            value = 0
            count = 0
    if count:
        bits.append(f"{value << (8 - count):02x}")
    return "".join(bits)


def scaled_for_transport(image: Image.Image, max_edge: int = 1280) -> Image.Image:
    if max(image.size) <= max_edge:
        return image
    scale = max_edge / max(image.size)
    new_size = (max(1, int(image.width * scale)), max(1, int(image.height * scale)))
    return image.resize(new_size, Image.Resampling.LANCZOS)


def image_to_base64_jpeg(image: Image.Image, quality: int = 78, max_edge: int = 1280) -> str:
    prepared = scaled_for_transport(image, max_edge=max_edge).convert("RGB")
    buffer = BytesIO()
    prepared.save(buffer, format="JPEG", quality=quality, optimize=True)
    return base64.b64encode(buffer.getvalue()).decode("ascii")


def clamp_region_to_virtual(region: Iterable[int]) -> tuple[int, int, int, int]:
    left, top, right, bottom = (int(v) for v in region)
    rect = Rect(left, top, right, bottom).normalized()
    virtual = virtual_screen_rect()
    left = min(max(rect.left, virtual.left), virtual.right - 1)
    top = min(max(rect.top, virtual.top), virtual.bottom - 1)
    right = min(max(rect.right, left + 1), virtual.right)
    bottom = min(max(rect.bottom, top + 1), virtual.bottom)
    return (left, top, right, bottom)

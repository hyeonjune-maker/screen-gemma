from __future__ import annotations

import asyncio
from dataclasses import dataclass
import os
from pathlib import Path
import tempfile
from typing import Any

from PIL import Image


@dataclass(frozen=True, slots=True)
class OcrLine:
    text: str
    bbox: tuple[int, int, int, int]


class OcrUnavailable(RuntimeError):
    pass


class WinRTOcr:
    def __init__(self) -> None:
        self._loaded = False
        self._ocr_engine: Any = None
        self._language: Any = None
        self._storage_file: Any = None
        self._file_access_mode: Any = None
        self._bitmap_decoder: Any = None
        self._engines: dict[str, Any] = {}
        self._max_dimension = 2600

    def _load(self) -> None:
        if self._loaded:
            return
        try:
            from winrt.windows.globalization import Language
            from winrt.windows.graphics.imaging import BitmapDecoder
            from winrt.windows.media.ocr import OcrEngine
            from winrt.windows.storage import FileAccessMode, StorageFile
        except ImportError as exc:
            try:
                from winsdk.windows.globalization import Language
                from winsdk.windows.graphics.imaging import BitmapDecoder
                from winsdk.windows.media.ocr import OcrEngine
                from winsdk.windows.storage import FileAccessMode, StorageFile
            except ImportError:
                raise OcrUnavailable(
                    "Windows OCR 모듈이 없습니다. `pip install -r requirements.txt`를 먼저 실행하세요."
                ) from exc

        self._language = Language
        self._bitmap_decoder = BitmapDecoder
        self._ocr_engine = OcrEngine
        self._storage_file = StorageFile
        self._file_access_mode = FileAccessMode
        try:
            self._max_dimension = int(OcrEngine.max_image_dimension)
        except Exception:
            self._max_dimension = 2600
        self._loaded = True

    @property
    def max_dimension(self) -> int:
        self._load()
        return self._max_dimension

    def installed_ocr_folders(self) -> list[str]:
        root = Path(os.environ.get("SystemRoot", "C:\\Windows")) / "OCR"
        if not root.exists():
            return []
        return sorted(path.name for path in root.iterdir() if path.is_dir())

    async def _engine_for(self, lang_code: str) -> Any:
        self._load()
        normalized = lang_code.strip()
        if normalized in self._engines:
            engine = self._engines[normalized]
            if engine is None:
                raise OcrUnavailable(f"Windows OCR 언어팩이 없거나 사용할 수 없습니다: {normalized}")
            return engine
        language = self._language(normalized)
        engine = self._ocr_engine.try_create_from_language(language)
        self._engines[normalized] = engine
        if engine is None:
            folders = ", ".join(self.installed_ocr_folders()) or "확인 안 됨"
            raise OcrUnavailable(
                f"Windows OCR 언어팩을 만들 수 없습니다: {normalized}. 설치된 OCR 폴더: {folders}"
            )
        return engine

    async def _bitmap_from_path(self, path: str) -> Any:
        file = await self._storage_file.get_file_from_path_async(path)
        access_mode = getattr(self._file_access_mode, "READ", None)
        if access_mode is None:
            access_mode = getattr(self._file_access_mode, "read")
        stream = await file.open_async(access_mode)
        decoder = await self._bitmap_decoder.create_async(stream)
        return await decoder.get_software_bitmap_async()

    async def _recognize_file(self, path: str, lang_code: str, scale_x: float, scale_y: float) -> list[OcrLine]:
        engine = await self._engine_for(lang_code)
        bitmap = await self._bitmap_from_path(path)
        result = await engine.recognize_async(bitmap)
        lines: list[OcrLine] = []
        for line in getattr(result, "lines", []) or []:
            text = str(getattr(line, "text", "")).strip()
            if not text:
                continue
            words = getattr(line, "words", []) or []
            boxes = []
            for word in words:
                rect = getattr(word, "bounding_rect", None)
                if rect is None:
                    continue
                boxes.append(
                    (
                        float(rect.x),
                        float(rect.y),
                        float(rect.x + rect.width),
                        float(rect.y + rect.height),
                    )
                )
            if boxes:
                left = min(box[0] for box in boxes)
                top = min(box[1] for box in boxes)
                right = max(box[2] for box in boxes)
                bottom = max(box[3] for box in boxes)
                bbox = (
                    int(left * scale_x),
                    int(top * scale_y),
                    int((right - left) * scale_x),
                    int((bottom - top) * scale_y),
                )
            else:
                bbox = (0, 0, 0, 0)
            lines.append(OcrLine(text=text, bbox=bbox))
        return lines

    def recognize_image(self, image: Image.Image, lang_code: str) -> list[OcrLine]:
        self._load()
        prepared = image.convert("RGB")
        scale_x = 1.0
        scale_y = 1.0
        max_dimension = max(128, self._max_dimension)
        if max(prepared.size) > max_dimension:
            ratio = max_dimension / max(prepared.size)
            resized = (
                max(1, int(prepared.width * ratio)),
                max(1, int(prepared.height * ratio)),
            )
            scale_x = prepared.width / resized[0]
            scale_y = prepared.height / resized[1]
            prepared = prepared.resize(resized, Image.Resampling.LANCZOS)

        path = ""
        try:
            with tempfile.NamedTemporaryFile(prefix="screen_gemma_ocr_", suffix=".bmp", delete=False) as tmp:
                path = tmp.name
            prepared.save(path, format="BMP")
            return asyncio.run(self._recognize_file(path, lang_code, scale_x, scale_y))
        finally:
            if path:
                try:
                    os.remove(path)
                except OSError:
                    pass


def normalize_ocr_text(lines: list[OcrLine]) -> str:
    return "\n".join(line.text.strip() for line in lines if line.text.strip()).strip()

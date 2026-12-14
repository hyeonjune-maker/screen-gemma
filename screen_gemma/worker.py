from __future__ import annotations

from dataclasses import dataclass
import threading
import time
from typing import Callable

from PIL import Image

from .capture import grab_region, image_signature
from .config import AppConfig
from .ocr import OcrUnavailable, WinRTOcr, normalize_ocr_text
from .translator import OverlayLine, TranslationError, TranslationOutput, create_translator


StatusCallback = Callable[[str], None]
UpdateCallback = Callable[[TranslationOutput], None]
CaptureCallback = Callable[[tuple[int, int, int, int]], Image.Image]


@dataclass(slots=True)
class WorkerStats:
    frames: int = 0
    skipped: int = 0
    translated: int = 0


class TranslationWorker:
    def __init__(
        self,
        config: AppConfig,
        on_status: StatusCallback,
        on_update: UpdateCallback,
        capture_region: CaptureCallback | None = None,
    ) -> None:
        self.config = config
        self.on_status = on_status
        self.on_update = on_update
        self.capture_region = capture_region or grab_region
        self.stop_event = threading.Event()
        self.thread: threading.Thread | None = None
        self.stats = WorkerStats()

    def start(self) -> None:
        if self.thread and self.thread.is_alive():
            return
        self.stop_event.clear()
        self.thread = threading.Thread(target=self._run, name="ScreenGemmaWorker", daemon=True)
        self.thread.start()

    def stop(self) -> None:
        self.stop_event.set()

    def _run(self) -> None:
        if not self.config.region:
            self.on_status("영역을 먼저 선택하세요.")
            return
        try:
            translator = create_translator(self.config)
            ocr = WinRTOcr() if self.config.mode == "ocr" else None
        except Exception as exc:
            self.on_status(f"초기화 실패: {exc}")
            return

        last_signature = ""
        last_text = ""
        self.on_status("번역 루프 시작")
        while not self.stop_event.is_set():
            loop_started = time.perf_counter()
            try:
                image = self.capture_region(self.config.region)
                signature = image_signature(image)
                self.stats.frames += 1
                if signature == last_signature:
                    self.stats.skipped += 1
                    self._wait(loop_started)
                    continue
                last_signature = signature

                if self.config.mode == "image":
                    output = translator.translate_image(
                        image,
                        self.config.source_lang_code,
                        self.config.target_lang_code,
                    )
                else:
                    assert ocr is not None
                    lines = ocr.recognize_image(image, self.config.ocr_lang_code)
                    source_text = normalize_ocr_text(lines)
                    if not source_text:
                        self.on_status("OCR 텍스트 없음")
                        self._wait(loop_started)
                        continue
                    if source_text == last_text:
                        self.stats.skipped += 1
                        self._wait(loop_started)
                        continue
                    last_text = source_text
                    overlay_lines: list[OverlayLine] = []
                    translated_lines: list[str] = []
                    elapsed_ms = 0
                    model = ""
                    for line in lines:
                        line_text = line.text.strip()
                        if not line_text:
                            continue
                        line_output = translator.translate_text(
                            line_text,
                            self.config.source_lang_code,
                            self.config.target_lang_code,
                        )
                        model = line_output.model
                        elapsed_ms += line_output.elapsed_ms
                        translated_lines.append(line_output.translated_text)
                        overlay_lines.append(
                            OverlayLine(
                                source_text=line_text,
                                translated_text=line_output.translated_text,
                                bbox=line.bbox,
                            )
                        )
                    output = TranslationOutput(
                        source_text=source_text,
                        translated_text="\n".join(translated_lines).strip(),
                        model=model,
                        elapsed_ms=elapsed_ms,
                        overlay_lines=tuple(overlay_lines),
                    )

                self.stats.translated += 1
                self.on_update(output)
                timing = "cache" if output.elapsed_ms == 0 else f"{output.elapsed_ms}ms"
                self.on_status(f"{output.model} 번역 완료 ({timing})")
            except OcrUnavailable as exc:
                self.on_status(f"OCR 사용 불가: {exc}")
                self.stop_event.set()
            except TranslationError as exc:
                self.on_status(f"번역 실패: {exc}")
                self.stop_event.set()
            except Exception as exc:
                self.on_status(f"루프 오류: {type(exc).__name__}: {exc}")
            self._wait(loop_started)
        self.on_status("정지됨")

    def _wait(self, loop_started: float) -> None:
        elapsed = time.perf_counter() - loop_started
        interval = max(0.05, self.config.interval_ms / 1000)
        self.stop_event.wait(max(0.01, interval - elapsed))

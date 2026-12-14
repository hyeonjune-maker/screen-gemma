from __future__ import annotations

from dataclasses import replace
from pathlib import Path
import queue
import threading
import tkinter as tk
from tkinter import ttk
from typing import Any
import os

from .capture import Rect, clamp_region_to_virtual, grab_region, set_dpi_awareness, virtual_screen_rect
from .config import AppConfig, load_config, save_config
from .overlay import OverlayWindow
from .translator import TranslationOutput
from .worker import TranslationWorker


class RegionSelector:
    def __init__(self, root: tk.Tk, on_selected) -> None:
        self.root = root
        self.on_selected = on_selected
        self.virtual = virtual_screen_rect()
        self.start_x = 0
        self.start_y = 0
        self.rect_id: int | None = None
        self.window = tk.Toplevel(root)
        self.window.overrideredirect(True)
        self.window.attributes("-topmost", True)
        self.window.attributes("-alpha", 0.28)
        self.window.geometry(
            f"{self.virtual.width}x{self.virtual.height}+{self.virtual.left}+{self.virtual.top}"
        )
        self.canvas = tk.Canvas(self.window, bg="#101820", highlightthickness=0, cursor="crosshair")
        self.canvas.pack(fill="both", expand=True)
        self.canvas.create_text(
            self.virtual.width // 2,
            40,
            text="번역할 영역을 드래그하세요. ESC 취소",
            fill="white",
            font=("Malgun Gothic", 18, "bold"),
        )
        self.canvas.bind("<ButtonPress-1>", self._down)
        self.canvas.bind("<B1-Motion>", self._move)
        self.canvas.bind("<ButtonRelease-1>", self._up)
        self.window.bind("<Escape>", lambda _event: self.window.destroy())
        self.window.focus_force()

    def _down(self, event: tk.Event) -> None:
        self.start_x = int(event.x)
        self.start_y = int(event.y)
        if self.rect_id is not None:
            self.canvas.delete(self.rect_id)
        self.rect_id = self.canvas.create_rectangle(
            self.start_x,
            self.start_y,
            self.start_x,
            self.start_y,
            outline="#f5d35b",
            width=3,
        )

    def _move(self, event: tk.Event) -> None:
        if self.rect_id is None:
            return
        self.canvas.coords(self.rect_id, self.start_x, self.start_y, int(event.x), int(event.y))

    def _up(self, event: tk.Event) -> None:
        end_x = int(event.x)
        end_y = int(event.y)
        rect = Rect(
            self.start_x + self.virtual.left,
            self.start_y + self.virtual.top,
            end_x + self.virtual.left,
            end_y + self.virtual.top,
        ).normalized()
        self.window.destroy()
        if rect.width < 20 or rect.height < 20:
            return
        self.on_selected(clamp_region_to_virtual(rect.as_bbox()))


class ScreenGemmaApp:
    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        self.root.title("ScreenGemma")
        self.root.geometry("560x640")
        self.config = load_config()
        self.overlay = OverlayWindow(root)
        self.worker: TranslationWorker | None = None
        self.messages: queue.Queue[tuple[str, Any]] = queue.Queue()

        self.source_var = tk.StringVar(value=self.config.source_lang_code)
        self.target_var = tk.StringVar(value=self.config.target_lang_code)
        self.ocr_var = tk.StringVar(value=self.config.ocr_lang_code)
        self.mode_var = tk.StringVar(value=self.config.mode)
        self.backend_var = tk.StringVar(value=self.config.backend)
        self.interval_var = tk.IntVar(value=self.config.interval_ms)
        self.tokens_var = tk.IntVar(value=self.config.max_new_tokens)
        self.ollama_url_var = tk.StringVar(value=self.config.ollama_url)
        self.ollama_model_var = tk.StringVar(value=self.config.ollama_model)
        self.region_var = tk.StringVar(value=self._region_text(self.config.region))
        self.status_var = tk.StringVar(value="준비됨")
        self.show_source_var = tk.BooleanVar(value=self.config.show_source_preview)

        self._build()
        self.root.protocol("WM_DELETE_WINDOW", self.close)
        self.root.after(250, self._startup_checks)
        self.root.after(100, self._pump_messages)

    def _build(self) -> None:
        frame = ttk.Frame(self.root, padding=14)
        frame.pack(fill="both", expand=True)

        title = ttk.Label(frame, text="ScreenGemma 실시간 화면 번역", font=("Malgun Gothic", 16, "bold"))
        title.pack(anchor="w")

        region_row = ttk.Frame(frame)
        region_row.pack(fill="x", pady=(14, 8))
        ttk.Button(region_row, text="영역 선택", command=self.select_region).pack(side="left")
        ttk.Label(region_row, textvariable=self.region_var).pack(side="left", padx=10)

        grid = ttk.Frame(frame)
        grid.pack(fill="x", pady=6)
        self._labeled_entry(grid, "원문", self.source_var, 0, 0, width=12)
        self._labeled_entry(grid, "번역", self.target_var, 0, 2, width=12)
        self._labeled_entry(grid, "OCR", self.ocr_var, 1, 0, width=12)
        self._labeled_spin(grid, "간격 ms", self.interval_var, 1, 2, 150, 3000)
        self._labeled_spin(grid, "최대 토큰", self.tokens_var, 2, 0, 40, 900)

        ttk.Label(grid, text="모드").grid(row=2, column=2, sticky="w", padx=(16, 6), pady=5)
        ttk.Combobox(
            grid,
            textvariable=self.mode_var,
            values=("ocr", "image"),
            width=10,
            state="readonly",
        ).grid(row=2, column=3, sticky="w", pady=5)

        backend = ttk.LabelFrame(frame, text="번역 엔진")
        backend.pack(fill="x", pady=10)
        backend_grid = ttk.Frame(backend, padding=8)
        backend_grid.pack(fill="x")
        ttk.Label(backend_grid, text="백엔드").grid(row=0, column=0, sticky="w", pady=4)
        ttk.Combobox(
            backend_grid,
            textvariable=self.backend_var,
            values=("ollama", "transformers", "echo"),
            width=14,
            state="readonly",
        ).grid(row=0, column=1, sticky="w", pady=4)
        ttk.Label(backend_grid, text="Ollama URL").grid(row=1, column=0, sticky="w", pady=4)
        ttk.Entry(backend_grid, textvariable=self.ollama_url_var, width=38).grid(
            row=1,
            column=1,
            columnspan=3,
            sticky="we",
            pady=4,
        )
        ttk.Label(backend_grid, text="모델").grid(row=2, column=0, sticky="w", pady=4)
        ttk.Entry(backend_grid, textvariable=self.ollama_model_var, width=38).grid(
            row=2,
            column=1,
            columnspan=3,
            sticky="we",
            pady=4,
        )
        ttk.Label(backend_grid, text="비워두면 설치된 TranslateGemma 모델 자동 선택").grid(
            row=3,
            column=1,
            columnspan=3,
            sticky="w",
        )

        controls = ttk.Frame(frame)
        controls.pack(fill="x", pady=8)
        ttk.Button(controls, text="시작", command=self.start).pack(side="left")
        ttk.Button(controls, text="정지", command=self.stop).pack(side="left", padx=6)
        ttk.Button(controls, text="오버레이 숨김", command=self.overlay.hide).pack(side="left", padx=6)
        ttk.Checkbutton(controls, text="원문 미리보기", variable=self.show_source_var).pack(side="left", padx=10)

        ttk.Label(frame, textvariable=self.status_var, foreground="#365f91").pack(anchor="w", pady=(6, 8))

        preview = ttk.PanedWindow(frame, orient="vertical")
        preview.pack(fill="both", expand=True)
        self.source_text = tk.Text(preview, height=7, wrap="word", font=("Malgun Gothic", 10))
        self.translated_text = tk.Text(preview, height=9, wrap="word", font=("Malgun Gothic", 12))
        preview.add(self.source_text, weight=1)
        preview.add(self.translated_text, weight=2)

        hint = ttk.Label(
            frame,
            text="일본어 OCR이 안 되면 관리자 PowerShell에서 scripts\\install_ocr_language.ps1 ja-JP 실행",
            foreground="#6b7280",
        )
        hint.pack(anchor="w", pady=(8, 0))

    def _labeled_entry(
        self,
        parent: ttk.Frame,
        label: str,
        variable: tk.StringVar,
        row: int,
        col: int,
        width: int,
    ) -> None:
        ttk.Label(parent, text=label).grid(row=row, column=col, sticky="w", padx=(0 if col == 0 else 16, 6), pady=5)
        ttk.Entry(parent, textvariable=variable, width=width).grid(row=row, column=col + 1, sticky="w", pady=5)

    def _labeled_spin(
        self,
        parent: ttk.Frame,
        label: str,
        variable: tk.IntVar,
        row: int,
        col: int,
        low: int,
        high: int,
    ) -> None:
        ttk.Label(parent, text=label).grid(row=row, column=col, sticky="w", padx=(0 if col == 0 else 16, 6), pady=5)
        ttk.Spinbox(parent, textvariable=variable, from_=low, to=high, increment=50, width=10).grid(
            row=row,
            column=col + 1,
            sticky="w",
            pady=5,
        )

    def _snapshot_config(self) -> AppConfig:
        return replace(
            self.config,
            source_lang_code=self.source_var.get().strip() or "ja",
            target_lang_code=self.target_var.get().strip() or "ko",
            ocr_lang_code=self.ocr_var.get().strip() or "ja-JP",
            mode=self.mode_var.get().strip() or "ocr",
            backend=self.backend_var.get().strip() or "ollama",
            interval_ms=max(100, int(self.interval_var.get())),
            max_new_tokens=max(20, int(self.tokens_var.get())),
            ollama_url=self.ollama_url_var.get().strip() or "http://127.0.0.1:11434",
            ollama_model=self.ollama_model_var.get().strip(),
            show_source_preview=bool(self.show_source_var.get()),
        )

    def _region_text(self, region: tuple[int, int, int, int] | None) -> str:
        if not region:
            return "영역 없음"
        left, top, right, bottom = region
        return f"{left},{top} - {right},{bottom} ({right-left}x{bottom-top})"

    def select_region(self) -> None:
        RegionSelector(self.root, self._set_region)

    def _set_region(self, region: tuple[int, int, int, int]) -> None:
        self.config = replace(self.config, region=region)
        self.region_var.set(self._region_text(region))
        self._save_current_config()

    def start(self) -> None:
        self.stop()
        self.config = self._snapshot_config()
        if not self.config.region:
            self.status_var.set("영역을 먼저 선택하세요.")
            return
        self._save_current_config()
        self.worker = TranslationWorker(
            self.config,
            on_status=lambda msg: self.messages.put(("status", msg)),
            on_update=lambda output: self.messages.put(("update", output)),
            capture_region=self._capture_region_for_worker,
        )
        self.worker.start()
        self.status_var.set("시작 중")

    def stop(self) -> None:
        if self.worker:
            self.worker.stop()
            self.worker = None

    def _save_current_config(self) -> None:
        try:
            save_config(self.config)
        except OSError as exc:
            self.status_var.set(f"설정 저장 실패: {exc}")

    def _startup_checks(self) -> None:
        if self.mode_var.get() != "ocr":
            return
        lang_folder = self.ocr_var.get().strip().lower()
        ocr_path = Path(os.environ.get("SystemRoot", "C:\\Windows")) / "OCR" / lang_folder
        if not ocr_path.exists():
            self.status_var.set(
                f"{self.ocr_var.get()} OCR 언어팩이 없습니다. 이미지 직접 모드 또는 install_ocr_language.ps1 사용"
            )

    def _capture_region_for_worker(self, region: tuple[int, int, int, int]):
        if self.overlay.capture_excluded:
            return grab_region(region)

        done = threading.Event()
        result: dict[str, Any] = {}

        def finish_capture() -> None:
            try:
                result["image"] = grab_region(region)
            except Exception as exc:
                result["error"] = exc
            finally:
                try:
                    self.overlay.resume_after_capture()
                finally:
                    done.set()

        def begin_capture() -> None:
            try:
                self.overlay.suspend_for_capture()
                self.root.after(35, finish_capture)
            except Exception as exc:
                result["error"] = exc
                done.set()

        try:
            self.root.after(0, begin_capture)
        except Exception:
            return grab_region(region)

        if not done.wait(2.5):
            return grab_region(region)
        if "error" in result:
            raise result["error"]
        return result["image"]

    def _pump_messages(self) -> None:
        try:
            while True:
                kind, payload = self.messages.get_nowait()
                if kind == "status":
                    self.status_var.set(str(payload))
                elif kind == "update":
                    self._show_update(payload)
        except queue.Empty:
            pass
        self.root.after(100, self._pump_messages)

    def _show_update(self, output: TranslationOutput) -> None:
        self.source_text.delete("1.0", "end")
        self.source_text.insert("1.0", output.source_text)
        self.translated_text.delete("1.0", "end")
        self.translated_text.insert("1.0", output.translated_text)
        source_preview = output.source_text if self.config.show_source_preview and output.source_text != "[image]" else ""
        if self.config.region:
            if output.overlay_lines:
                self.overlay.show_lines(self.config.region, output.overlay_lines)
            else:
                self.overlay.show_panel(self.config.region, output.translated_text, source_preview)

    def close(self) -> None:
        self.stop()
        self.overlay.hide()
        self._save_current_config()
        self.root.destroy()


def main() -> None:
    set_dpi_awareness()
    root = tk.Tk()
    try:
        root.tk.call("source", "azure.tcl")
        root.tk.call("set_theme", "light")
    except tk.TclError:
        pass
    app = ScreenGemmaApp(root)
    root.mainloop()

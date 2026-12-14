# ScreenGemma
Windows에서 선택 영역의 문자를 인식하고 로컬 모델을 통해 한국어 번역을 표시합니다.

A Windows desktop overlay for translating a selected screen region. Use Windows OCR and an installed local TranslateGemma model served by Ollama. The optional image mode sends the selected pixels to the local model instead of extracting text first.

## Run from source on Windows

Use Python 3.11 or 3.12 with Tk, the Windows OCR language pack for the source language and a local Ollama installation. Run from the extracted project root in PowerShell.

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m unittest
.\.venv\Scripts\python.exe -m screen_gemma
```

Choose an installed local model and source language. Select a small region of non-sensitive sample text, then start translation. Try the echo backend first to check OCR without loading a model. Keep the overlay clear of the capture region.

## Privacy and limits

Capture repeats while translation is running. Stop before switching to private windows. Windows OCR briefly uses a temporary bitmap. Settings including the region are saved locally. The Ollama client accepts loopback HTTP addresses only and may start Ollama. Use a trusted local model and server. A server may log prompts. Optional Transformers use requires a compatible PyTorch installation and additional dependencies and may download model files.

No weights, screenshots, settings or bundled third-party binaries are included. Model terms apply separately. For a local Windows build, install PyInstaller and run `python -m PyInstaller ScreenGemma.spec` in your environment. Report the Windows version, language pack and backend with synthetic examples only.

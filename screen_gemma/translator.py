from __future__ import annotations

from collections import OrderedDict
from dataclasses import dataclass
import os
import shutil
import subprocess
import time
from typing import Protocol

from PIL import Image
import requests

from .capture import image_to_base64_jpeg
from .config import AppConfig


class TranslationError(RuntimeError):
    pass


@dataclass(frozen=True, slots=True)
class OverlayLine:
    source_text: str
    translated_text: str
    bbox: tuple[int, int, int, int]


@dataclass(frozen=True, slots=True)
class TranslationOutput:
    source_text: str
    translated_text: str
    model: str
    elapsed_ms: int
    overlay_lines: tuple[OverlayLine, ...] = ()


class Translator(Protocol):
    def translate_text(self, text: str, source_code: str, target_code: str) -> TranslationOutput:
        ...

    def translate_image(self, image: Image.Image, source_code: str, target_code: str) -> TranslationOutput:
        ...


class LruCache:
    def __init__(self, limit: int = 256) -> None:
        self.limit = limit
        self._items: OrderedDict[tuple[str, str, str], str] = OrderedDict()

    def get(self, key: tuple[str, str, str]) -> str | None:
        if key not in self._items:
            return None
        value = self._items.pop(key)
        self._items[key] = value
        return value

    def set(self, key: tuple[str, str, str], value: str) -> None:
        if key in self._items:
            self._items.pop(key)
        self._items[key] = value
        while len(self._items) > self.limit:
            self._items.popitem(last=False)


def build_text_prompt(text: str, source_code: str, target_code: str, source_name: str, target_name: str) -> str:
    return (
        f"You are a professional {source_name} ({source_code}) to {target_name} ({target_code}) translator. "
        f"Your goal is to accurately convey the meaning and nuances of the original {source_name} text while "
        f"adhering to {target_name} grammar, vocabulary, and cultural sensitivities.\n"
        f"Produce only the {target_name} translation, without any additional explanations or commentary. "
        f"Please translate the following {source_name} text into {target_name}:\n\n\n{text}"
    )


def build_image_prompt(source_code: str, target_code: str, source_name: str, target_name: str) -> str:
    return (
        f"You are a professional {source_name} ({source_code}) to {target_name} ({target_code}) translator. "
        f"Translate all visible {source_name} text in this screenshot into {target_name}. "
        f"Preserve line breaks when useful. Produce only the {target_name} translation, without commentary."
    )


class OllamaTranslator:
    def __init__(self, config: AppConfig) -> None:
        from urllib.parse import urlsplit
        self.url = config.ollama_url.rstrip("/")
        endpoint = urlsplit(self.url)
        if (endpoint.scheme != "http" or endpoint.hostname not in {"127.0.0.1", "localhost", "::1"}
                or endpoint.username is not None or endpoint.path or endpoint.query or endpoint.fragment):
            raise TranslationError("로컬 Ollama 주소를 사용하세요.")
        self.session = requests.Session()
        self.session.trust_env = False
        self.config = config
        self.model = config.ollama_model.strip()
        self.cache = LruCache()
        self._server_started = False

    def _try_start_server(self) -> None:
        if self._server_started:
            return
        candidates = [
            shutil.which("ollama"),
            os.path.join(os.environ.get("LOCALAPPDATA", ""), "Programs", "Ollama", "ollama.exe"),
            os.path.join(os.environ.get("ProgramFiles", ""), "Ollama", "ollama.exe"),
        ]
        exe = next((path for path in candidates if path and os.path.exists(path)), None)
        if not exe:
            self._server_started = True
            return
        try:
            creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            subprocess.Popen(
                [exe, "serve"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                creationflags=creationflags,
            )
            time.sleep(1.2)
        except Exception:
            pass
        self._server_started = True

    def _request(self, method: str, path: str, **kwargs) -> requests.Response:
        endpoint = f"{self.url}{path}"
        timeout = kwargs.pop("timeout", 8)
        try:
            response = self.session.request(method, endpoint, timeout=timeout, allow_redirects=False, **kwargs)
        except requests.RequestException:
            self._try_start_server()
            try:
                response = self.session.request(method, endpoint, timeout=timeout, allow_redirects=False, **kwargs)
            except requests.RequestException as exc:
                raise TranslationError(
                    "Ollama 서버에 연결할 수 없습니다. Ollama 앱을 실행하거나 `ollama serve`를 켜주세요."
                ) from exc
        return response

    def detect_model(self) -> str:
        if self.model:
            return self.model
        response = self._request("GET", "/api/tags")
        if response.status_code != 200:
            raise TranslationError(f"Ollama 모델 목록을 읽지 못했습니다: HTTP {response.status_code}")
        data = response.json()
        names = []
        for item in data.get("models", []):
            name = item.get("model") or item.get("name")
            if isinstance(name, str):
                names.append(name)
        preferred = [name for name in names if "translategemma" in name.lower()]
        if preferred:
            self.model = preferred[0]
        else:
            self.model = "translategemma:4b"
        return self.model

    def _chat(self, message: dict, max_new_tokens: int) -> str:
        model = self.detect_model()
        payload = {
            "model": model,
            "messages": [message],
            "stream": False,
            "options": {
                "temperature": 0,
                "num_predict": max_new_tokens,
                "num_ctx": 2048,
            },
        }
        response = self._request("POST", "/api/chat", json=payload, timeout=180)
        if response.status_code == 404:
            raise TranslationError(
                f"Ollama 모델이 없습니다: {model}. `ollama pull translategemma:4b`를 실행하세요."
            )
        if response.status_code >= 400:
            raise TranslationError(f"Ollama 번역 실패: HTTP {response.status_code} {response.text[:300]}")
        data = response.json()
        message_data = data.get("message", {})
        content = message_data.get("content", "")
        if not isinstance(content, str):
            return ""
        return content.strip()

    def translate_text(self, text: str, source_code: str, target_code: str) -> TranslationOutput:
        cleaned = text.strip()
        if not cleaned:
            return TranslationOutput(text, "", self.detect_model(), 0)
        key = (source_code, target_code, cleaned)
        cached = self.cache.get(key)
        if cached is not None:
            return TranslationOutput(cleaned, cached, self.detect_model(), 0)
        prompt = build_text_prompt(
            cleaned,
            source_code,
            target_code,
            self.config.source_lang_name,
            self.config.target_lang_name,
        )
        start = time.perf_counter()
        translated = self._chat({"role": "user", "content": prompt}, self.config.max_new_tokens)
        elapsed_ms = int((time.perf_counter() - start) * 1000)
        self.cache.set(key, translated)
        return TranslationOutput(cleaned, translated, self.detect_model(), elapsed_ms)

    def translate_image(self, image: Image.Image, source_code: str, target_code: str) -> TranslationOutput:
        image_key = image_to_base64_jpeg(image, quality=65, max_edge=960)
        key = (source_code, target_code, image_key[:512])
        cached = self.cache.get(key)
        if cached is not None:
            return TranslationOutput("[image]", cached, self.detect_model(), 0)
        prompt = build_image_prompt(
            source_code,
            target_code,
            self.config.source_lang_name,
            self.config.target_lang_name,
        )
        start = time.perf_counter()
        translated = self._chat(
            {"role": "user", "content": prompt, "images": [image_key]},
            self.config.max_new_tokens,
        )
        elapsed_ms = int((time.perf_counter() - start) * 1000)
        self.cache.set(key, translated)
        return TranslationOutput("[image]", translated, self.detect_model(), elapsed_ms)


class EchoTranslator:
    def __init__(self, config: AppConfig) -> None:
        self.config = config

    def translate_text(self, text: str, source_code: str, target_code: str) -> TranslationOutput:
        return TranslationOutput(text, f"[{source_code}->{target_code}] {text}", "echo", 0)

    def translate_image(self, image: Image.Image, source_code: str, target_code: str) -> TranslationOutput:
        return TranslationOutput("[image]", f"[{source_code}->{target_code}] image mode test", "echo", 0)


class TransformersTranslator:
    def __init__(self, config: AppConfig) -> None:
        self.config = config
        self.model_id = config.transformers_model
        self.cache = LruCache(limit=64)
        self._processor = None
        self._model = None
        self._torch = None

    def _load(self) -> None:
        if self._model is not None:
            return
        try:
            import torch
            from transformers import AutoModelForImageTextToText, AutoProcessor
        except ImportError as exc:
            raise TranslationError(
                "Transformers 백엔드가 설치되어 있지 않습니다. `pip install -r requirements-transformers.txt`와 PyTorch 설치가 필요합니다."
            ) from exc
        self._torch = torch
        self._processor = AutoProcessor.from_pretrained(self.model_id)
        kwargs = {"device_map": "auto"}
        if torch.cuda.is_available():
            kwargs["dtype"] = torch.bfloat16
        try:
            self._model = AutoModelForImageTextToText.from_pretrained(self.model_id, **kwargs)
        except TypeError:
            dtype = kwargs.pop("dtype", None)
            if dtype is not None:
                kwargs["torch_dtype"] = dtype
            self._model = AutoModelForImageTextToText.from_pretrained(self.model_id, **kwargs)

    def translate_text(self, text: str, source_code: str, target_code: str) -> TranslationOutput:
        cleaned = text.strip()
        if not cleaned:
            return TranslationOutput(text, "", self.model_id, 0)
        key = (source_code, target_code, cleaned)
        cached = self.cache.get(key)
        if cached is not None:
            return TranslationOutput(cleaned, cached, self.model_id, 0)
        self._load()
        messages = [
            {
                "role": "user",
                "content": [
                    {
                        "type": "text",
                        "source_lang_code": source_code,
                        "target_lang_code": target_code,
                        "text": cleaned,
                    }
                ],
            }
        ]
        start = time.perf_counter()
        inputs = self._processor.apply_chat_template(
            messages,
            tokenize=True,
            add_generation_prompt=True,
            return_dict=True,
            return_tensors="pt",
        )
        model_device = getattr(self._model, "device", None)
        if model_device is not None:
            inputs = inputs.to(model_device)
        input_len = len(inputs["input_ids"][0])
        with self._torch.inference_mode():
            output = self._model.generate(
                **inputs,
                do_sample=False,
                max_new_tokens=self.config.max_new_tokens,
            )[0][input_len:]
        translated = self._processor.decode(output, skip_special_tokens=True).strip()
        elapsed_ms = int((time.perf_counter() - start) * 1000)
        self.cache.set(key, translated)
        return TranslationOutput(cleaned, translated, self.model_id, elapsed_ms)

    def translate_image(self, image: Image.Image, source_code: str, target_code: str) -> TranslationOutput:
        raise TranslationError("Transformers 이미지 모드는 아직 이 앱에서 기본 제공하지 않습니다. Ollama 이미지 직접 모드를 사용하세요.")


def create_translator(config: AppConfig) -> Translator:
    if config.backend == "echo":
        return EchoTranslator(config)
    if config.backend == "transformers":
        return TransformersTranslator(config)
    return OllamaTranslator(config)

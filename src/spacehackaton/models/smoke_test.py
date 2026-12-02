"""Smoke-тест запущенного Voice API.

Синтезирует фразу через TTS, затем прогоняет полученный WAV через VAD и STT.
Так проверяется весь цикл без внешних аудиофайлов.

    uv run python smoke_test.py
    VOICE_API_URL=http://127.0.0.1:8100 uv run python smoke_test.py
"""

from __future__ import annotations

import os
import sys

import httpx

BASE_URL = os.getenv("VOICE_API_URL", "http://127.0.0.1:8100")
TEXT = "Здравствуйте! Это проверка голосового сервера."


def main() -> int:
    with httpx.Client(base_url=BASE_URL, timeout=300.0) as client:
        health = client.get("/health")
        health.raise_for_status()
        print("health:", health.json())

        models = client.get("/v1/models")
        models.raise_for_status()
        print("models:", models.json())

        tts = client.post(
            "/v1/tts",
            json={"text": TEXT, "speaker": "aiden", "language": "Russian"},
        )
        tts.raise_for_status()
        wav = tts.content
        print(
            f"tts: ok, {len(wav)} bytes, "
            f"sample_rate={tts.headers.get('x-sample-rate')}"
        )

        files = {"file": ("smoke.wav", wav, "audio/wav")}
        vad = client.post("/v1/vad", files=files)
        vad.raise_for_status()
        print("vad:", vad.json())

        stt = client.post("/v1/stt", files=files)
        stt.raise_for_status()
        print("stt:", stt.json())

    print("\nOK: весь цикл TTS -> VAD -> STT отработал")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except httpx.HTTPStatusError as exc:
        print(f"HTTP {exc.response.status_code}: {exc.response.text}", file=sys.stderr)
        sys.exit(1)
    except httpx.HTTPError as exc:
        print(f"Сервер недоступен ({BASE_URL}): {exc}", file=sys.stderr)
        sys.exit(1)

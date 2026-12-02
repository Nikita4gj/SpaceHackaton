# Voice API — GigaAM + Qwen3-TTS + Silero VAD

Локальный FastAPI-сервер с тремя моделями:

| Модель | Задача | Эндпоинт |
|---|---|---|
| **GigaAM v4_rnnt** | распознавание речи (STT) | `POST /v1/stt` |
| **Qwen3-TTS 12Hz 0.6B CustomVoice** | синтез речи (TTS) | `POST /v1/tts` |
| **Silero VAD** | детекция речи | `POST /v1/vad` |

Модели грузятся лениво: сервер стартует сразу, а первый запрос к каждой модели
чуть дольше (идёт загрузка весов в память). При `PRELOAD=1` (по умолчанию)
прогрев запускается в фоне при старте.

## Требования

- Python 3.12 и [uv](https://docs.astral.sh/uv/)
- `ffmpeg` в `PATH` (нужен GigaAM для чтения аудио)
- ~4 ГБ свободного места (GigaAM ~0.5 ГБ + Qwen3-TTS ~2.5 ГБ)
- GPU не обязателен: на CUDA быстрее, на CPU тоже работает

## Установка

```bash
cd src/spacehackaton/models

uv sync                       # окружение из pyproject.toml
uv run python download_models.py   # скачать веса (~3 ГБ, один раз)
```

`download_models.py` можно запускать повторно — уже скачанное не качается.
Флаги: `--skip-stt`, `--skip-tts`, `--tts-dir`, `--stt-cache`.

## Запуск

```bash
uv run python server.py
# или
uv run uvicorn server:app --host 0.0.0.0 --port 8100
```

Открыть документацию: <http://127.0.0.1:8100/docs>

## Проверка

```bash
uv run python smoke_test.py
```

Скрипт синтезирует фразу через TTS, затем прогоняет её через VAD и STT —
так проверяется весь цикл без внешних аудиофайлов.

## Эндпоинты

### `GET /health`

Статус сервера и моделей.

```bash
curl -s http://127.0.0.1:8100/health
```

### `GET /v1/models`

Доступные спикеры и языки TTS.

```bash
curl -s http://127.0.0.1:8100/v1/models
```

### `POST /v1/stt` — аудио → текст

Multipart-поле `file` (wav/ogg/mp3/…):

```bash
curl -s -X POST http://127.0.0.1:8100/v1/stt \
  -F "file=@speech.wav"
```

Ответ:

```json
{
  "text": "привет, как дела",
  "texts": {"e2e": "привет, как дела", "raw": "привет как дела"},
  "duration_s": 2.31,
  "latency_ms": 540.2
}
```

### `POST /v1/tts` — текст → WAV

JSON-тело, ответ — `audio/wav`:

```bash
curl -s -X POST http://127.0.0.1:8100/v1/tts \
  -H "Content-Type: application/json" \
  -d '{"text":"Здравствуйте! Чем могу помочь?","speaker":"aiden","language":"Russian"}' \
  -o answer.wav
```

Поля: `text` (обязательно), `speaker`, `language`, `instruct`.
Спикеры: `aiden`, `dylan`, `eric`, `ono_anna`, `ryan`, `serena`, `sohee`,
`uncle_fu`, `vivian`. Язык `Russian` поддерживается.

### `POST /v1/vad` — аудио → сегменты речи

```bash
curl -s -X POST http://127.0.0.1:8100/v1/vad \
  -F "file=@speech.wav" \
  -F "threshold=0.5" -F "min_silence_ms=300" -F "speech_pad_ms=60"
```

Ответ:

```json
{
  "duration_s": 11.29,
  "speech_s": 10.69,
  "segments": [{"start": 0.0, "end": 8.6}, {"start": 9.2, "end": 11.29}],
  "latency_ms": 125.5
}
```

## Переменные окружения

| Переменная | По умолчанию | Описание |
|---|---|---|
| `VOICE_DEVICE` | `auto` | `auto` / `cpu` / `cuda` |
| `VOICE_HOST` | `127.0.0.1` | хост (для доступа с других машин — `0.0.0.0`) |
| `VOICE_PORT` | `8100` | порт |
| `PRELOAD` | `1` | прогревать модели в фоне при старте |
| `STT_MODEL` | `v4_rnnt` | имя модели GigaAM |
| `STT_CACHE` | `~/.cache/gigaam` | куда качать веса GigaAM |
| `TTS_MODEL_DIR` | `weights/Qwen3-TTS-12Hz-0.6B-CustomVoice` | каталог весов Qwen3-TTS |
| `TTS_SPEAKER` | `aiden` | спикер по умолчанию |
| `TTS_LANGUAGE` | `Russian` | язык по умолчанию |
| `VAD_THRESHOLD` | `0.5` | порог VAD |
| `VAD_MIN_SILENCE_MS` | `300` | минимальная тишина для разреза |
| `VAD_SPEECH_PAD_MS` | `60` | отступ вокруг речи |

## Пример на Python

```python
import httpx

# STT
with open("speech.wav", "rb") as f:
    r = httpx.post("http://127.0.0.1:8100/v1/stt", files={"file": f})
print(r.json()["text"])

# TTS
r = httpx.post(
    "http://127.0.0.1:8100/v1/tts",
    json={"text": "Здравствуйте!", "speaker": "aiden", "language": "Russian"},
)
open("answer.wav", "wb").write(r.content)
```

## Замечания

- Если `ffmpeg` не установлен, `/v1/stt` и `/v1/vad` вернут ошибку с подсказкой.
- На CPU TTS заметно медленнее; для демо лучше `VOICE_DEVICE=cuda`.
- На CUDA TTS автоматически использует `bfloat16`: `float16` даёт `inf/nan` в code predictor.
- Веса GigaAM качаются с CDN SberDevices в `~/.cache/gigaam`.
- Qwen3-TTS качается с Hugging Face в `weights/`.

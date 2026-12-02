"""Локальный FastAPI-сервер голосовых моделей.

Поднимает HTTP-API над тремя моделями:
  * GigaAM  — распознавание речи (STT);
  * Qwen3-TTS — синтез речи (TTS, CustomVoice);
  * Silero VAD — детекция речи (VAD).

Запуск (из каталога `src/spacehackaton/models`):
    uv run python server.py
или:
    uv run uvicorn server:app --host 0.0.0.0 --port 8100

Все модели грузятся лениво в фоне, поэтому сервер стартует быстро, а первые
запросы ждут прогрева. Прогрев можно отключить через PRELOAD=0.
"""

from __future__ import annotations

import io
import logging
import os
import subprocess
import tempfile
import threading
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import numpy as np
import soundfile as sf
import torch
from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import Response
from pydantic import BaseModel, Field

logging.basicConfig(
    level=os.getenv("LOG_LEVEL", "INFO"),
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)
logger = logging.getLogger("voice_server")

os.environ.setdefault("TOKENIZERS_PARALLELISM", "false")

_HERE = Path(__file__).resolve().parent
_DEFAULT_TTS_DIR = _HERE / "weights" / "Qwen3-TTS-12Hz-0.6B-CustomVoice"

SAMPLE_RATE = 16000

# Значения по умолчанию, если модель ещё не загружена (совпадают с config.json).
_DEFAULT_SPEAKERS = [
    "aiden",
    "dylan",
    "eric",
    "ono_anna",
    "ryan",
    "serena",
    "sohee",
    "uncle_fu",
    "vivian",
]
_DEFAULT_LANGUAGES = [
    "auto",
    "chinese",
    "english",
    "german",
    "italian",
    "portuguese",
    "spanish",
    "japanese",
    "korean",
    "french",
    "russian",
    "beijing_dialect",
    "sichuan_dialect",
]


def _env_bool(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _resolve_device(value: str) -> str:
    """auto -> cuda, если доступна, иначе cpu; cuda без GPU откатывается в cpu."""
    value = (value or "auto").strip()
    if value == "auto":
        return "cuda" if torch.cuda.is_available() else "cpu"
    if value.startswith("cuda") and not torch.cuda.is_available():
        logger.warning("Запрошено устройство %s, но CUDA недоступна — использую cpu", value)
        return "cpu"
    return value


class Settings:
    """Настройки сервера из переменных окружения."""

    def __init__(self) -> None:
        self.device = _resolve_device(os.getenv("VOICE_DEVICE", "auto"))
        self.host = os.getenv("VOICE_HOST", "127.0.0.1")
        self.port = int(os.getenv("VOICE_PORT", "8100"))
        self.preload = _env_bool("PRELOAD", True)

        self.stt_model = os.getenv("STT_MODEL", "v4_rnnt")
        self.stt_cache = os.getenv("STT_CACHE") or None

        self.tts_model_dir = Path(
            os.getenv("TTS_MODEL_DIR", str(_DEFAULT_TTS_DIR))
        ).expanduser()
        self.tts_default_speaker = os.getenv("TTS_SPEAKER", "aiden")
        self.tts_default_language = os.getenv("TTS_LANGUAGE", "Russian")

        self.vad_threshold = float(os.getenv("VAD_THRESHOLD", "0.5"))
        self.vad_min_silence_ms = int(os.getenv("VAD_MIN_SILENCE_MS", "300"))
        self.vad_speech_pad_ms = int(os.getenv("VAD_SPEECH_PAD_MS", "60"))


def _extract_text(result: Any) -> tuple[str, dict[str, str]]:
    """Достаёт текст из результата GigaAM (dict голов или один TranscriptionResult)."""
    if isinstance(result, dict):
        texts: dict[str, str] = {}
        for key, value in result.items():
            text = getattr(value, "text", None)
            if text is not None:
                texts[key] = text.strip()
        primary = texts.get("e2e") or texts.get("raw") or next(iter(texts.values()), "")
        return primary, texts
    text = getattr(result, "text", None)
    return (text.strip() if text else str(result).strip()), {}


def _ffmpeg_decode(path: str) -> tuple[np.ndarray, int]:
    """Декодирует любой формат через ffmpeg в 16 кГц моно float32."""
    cmd = [
        "ffmpeg",
        "-nostdin",
        "-threads",
        "0",
        "-i",
        path,
        "-f",
        "f32le",
        "-ac",
        "1",
        "-acodec",
        "pcm_f32le",
        "-ar",
        str(SAMPLE_RATE),
        "-",
    ]
    try:
        proc = subprocess.run(cmd, capture_output=True, check=True)
    except FileNotFoundError as exc:
        raise RuntimeError(
            "ffmpeg не найден. Установите ffmpeg (он нужен GigaAM для чтения аудио)."
        ) from exc
    except subprocess.CalledProcessError as exc:
        detail = exc.stderr.decode("utf-8", "ignore")[-500:]
        raise RuntimeError(f"Не удалось декодировать аудио: {detail}") from exc
    return np.frombuffer(proc.stdout, dtype=np.float32).copy(), SAMPLE_RATE


def decode_audio(data: bytes, filename: str | None = None) -> tuple[np.ndarray, int]:
    """Байты загруженного файла -> (mono float32 16 кГц, длительность в секундах)."""
    suffix = Path(filename or "audio.wav").suffix or ".wav"
    with tempfile.NamedTemporaryFile(suffix=suffix, delete=False) as fh:
        fh.write(data)
        path = fh.name
    try:
        try:
            wav, sr = sf.read(path, dtype="float32", always_2d=False)
        except Exception:
            wav, sr = _ffmpeg_decode(path)
        wav = np.asarray(wav, dtype=np.float32)
        if wav.ndim > 1:
            wav = wav.mean(axis=1)
        if sr != SAMPLE_RATE:
            import librosa

            wav = librosa.resample(wav, orig_sr=sr, target_sr=SAMPLE_RATE)
        wav = np.ascontiguousarray(wav, dtype=np.float32)
        return wav, len(wav) / SAMPLE_RATE
    finally:
        try:
            os.unlink(path)
        except OSError:
            pass


def _wav_bytes(wav: np.ndarray, sample_rate: int) -> bytes:
    buf = io.BytesIO()
    sf.write(buf, np.asarray(wav, dtype=np.float32), sample_rate, format="WAV", subtype="PCM_16")
    return buf.getvalue()


def _tts_files_ready(model_dir: Path) -> bool:
    """Веса считаются готовыми, только когда на месте оба safetensors."""
    return (model_dir / "model.safetensors").is_file() and (
        model_dir / "speech_tokenizer" / "model.safetensors"
    ).is_file()



class VoiceEngine:
    """Ленивая загрузка и потокобезопасный инференс трёх моделей."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.device = settings.device
        self._stt: Any = None
        self._tts: Any = None
        self._vad: Any = None
        self._stt_lock = threading.Lock()
        self._tts_lock = threading.Lock()
        self._vad_lock = threading.Lock()
        self._errors: dict[str, str] = {}

    # ---------- загрузка ----------

    def load_stt(self) -> Any:
        if self._stt is None:
            with self._stt_lock:
                if self._stt is None:
                    import gigaam

                    logger.info("Загружаю GigaAM %s на %s…", self.settings.stt_model, self.device)
                    t0 = time.perf_counter()
                    self._stt = gigaam.load_model(
                        self.settings.stt_model,
                        device=self.device,
                        fp16_encoder=self.device.startswith("cuda"),
                        download_root=self.settings.stt_cache,
                    )
                    logger.info("GigaAM загружен за %.1f c", time.perf_counter() - t0)
                    self._errors.pop("stt", None)
        return self._stt

    def load_tts(self) -> Any:
        if self._tts is None:
            with self._tts_lock:
                if self._tts is None:
                    from qwen_tts import Qwen3TTSModel

                    model_dir = self.settings.tts_model_dir
                    if not _tts_files_ready(model_dir):
                        raise FileNotFoundError(
                            f"Веса TTS-модели не найдены в {model_dir}. "
                            "Скачайте их: uv run python download_models.py"
                        )
                    # float16 на CUDA даёт inf/nan в code predictor (multinomial),
                    # поэтому на GPU используем bfloat16, на CPU — float32.
                    dtype = torch.bfloat16 if self.device.startswith("cuda") else torch.float32
                    logger.info("Загружаю Qwen3-TTS из %s на %s…", model_dir, self.device)
                    t0 = time.perf_counter()
                    self._tts = Qwen3TTSModel.from_pretrained(
                        str(model_dir), device_map=self.device, dtype=dtype
                    )
                    logger.info("Qwen3-TTS загружен за %.1f c", time.perf_counter() - t0)
                    self._errors.pop("tts", None)
        return self._tts

    def load_vad(self) -> Any:
        if self._vad is None:
            with self._vad_lock:
                if self._vad is None:
                    from silero_vad import load_silero_vad

                    logger.info("Загружаю Silero VAD…")
                    self._vad = load_silero_vad(onnx=True)
                    self._errors.pop("vad", None)
        return self._vad

    def warmup(self) -> None:
        for name, loader in (("vad", self.load_vad), ("stt", self.load_stt), ("tts", self.load_tts)):
            try:
                loader()
            except Exception as exc:  # noqa: BLE001 — прогрев не должен ронять сервер
                self._errors[name] = str(exc)
                logger.exception("Не удалось прогреть %s", name)

    # ---------- инференс ----------

    def transcribe(self, wav: np.ndarray) -> tuple[str, dict[str, str]]:
        model = self.load_stt()
        with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as fh:
            path = fh.name
        try:
            sf.write(path, wav, SAMPLE_RATE, subtype="PCM_16")
            with self._stt_lock:
                with torch.inference_mode():
                    result = model.transcribe(path)
            return _extract_text(result)
        finally:
            try:
                os.unlink(path)
            except OSError:
                pass

    def synthesize(
        self,
        text: str,
        speaker: str,
        language: str,
        instruct: str | None = None,
    ) -> tuple[np.ndarray, int]:
        model = self.load_tts()
        with self._tts_lock:
            with torch.inference_mode():
                wavs, sample_rate = model.generate_custom_voice(
                    text=text,
                    speaker=speaker,
                    language=language,
                    instruct=instruct or "",
                )
        wav = np.asarray(wavs[0], dtype=np.float32).squeeze()
        return wav, int(sample_rate)

    def speech_segments(
        self,
        wav: np.ndarray,
        *,
        threshold: float,
        min_silence_ms: int,
        speech_pad_ms: int,
    ) -> list[dict[str, float]]:
        from silero_vad import get_speech_timestamps

        model = self.load_vad()
        with self._vad_lock:
            segments = get_speech_timestamps(
                torch.from_numpy(wav),
                model,
                threshold=threshold,
                sampling_rate=SAMPLE_RATE,
                min_silence_duration_ms=min_silence_ms,
                speech_pad_ms=speech_pad_ms,
                return_seconds=True,
            )
        return [{"start": round(s["start"], 3), "end": round(s["end"], 3)} for s in segments]

    # ---------- статус ----------

    def status(self) -> dict[str, Any]:
        tts_dir = self.settings.tts_model_dir
        return {
            "device": self.device,
            "cuda": torch.cuda.is_available(),
            "stt": {
                "loaded": self._stt is not None,
                "model": self.settings.stt_model,
                "cache": self.settings.stt_cache or "~/.cache/gigaam",
            },
            "tts": {
                "loaded": self._tts is not None,
                "path": str(tts_dir),
                "exists": _tts_files_ready(tts_dir),
            },
            "vad": {"loaded": self._vad is not None, "backend": "onnx"},
            "errors": dict(self._errors),
        }

    def describe(self) -> dict[str, Any]:
        speakers = list(_DEFAULT_SPEAKERS)
        languages = list(_DEFAULT_LANGUAGES)
        if self._tts is not None:
            try:
                speakers = [str(s) for s in self._tts.model.get_supported_speakers()]
                languages = [str(s) for s in self._tts.model.get_supported_languages()]
            except Exception:  # noqa: BLE001
                pass
        return {
            "stt_model": self.settings.stt_model,
            "tts_model": self.settings.tts_model_dir.name,
            "tts_default_speaker": self.settings.tts_default_speaker,
            "tts_default_language": self.settings.tts_default_language,
            "speakers": speakers,
            "languages": languages,
        }


class TTSRequest(BaseModel):
    text: str = Field(min_length=1, max_length=5000)
    speaker: str | None = None
    language: str | None = None
    instruct: str | None = None


def create_app(engine: VoiceEngine | None = None) -> FastAPI:
    settings = Settings()
    voice = engine or VoiceEngine(settings)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        if settings.preload:
            threading.Thread(target=voice.warmup, name="warmup", daemon=True).start()
        yield

    app = FastAPI(
        title="SpaceHackaton Voice API",
        version="0.1.0",
        description="Локальные GigaAM (STT), Qwen3-TTS (TTS) и Silero VAD.",
        lifespan=lifespan,
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_methods=["*"],
        allow_headers=["*"],
    )
    app.state.voice_engine = voice

    @app.get("/")
    def root() -> dict[str, Any]:
        return {
            "service": "SpaceHackaton Voice API",
            "docs": "/docs",
            "health": "/health",
            "endpoints": ["/v1/stt", "/v1/tts", "/v1/vad", "/v1/models"],
        }

    @app.get("/health")
    def health() -> dict[str, Any]:
        return {"ok": True, **voice.status()}

    @app.get("/v1/models")
    def models() -> dict[str, Any]:
        return voice.describe()

    @app.post("/v1/stt")
    async def stt(file: UploadFile = File(...)) -> dict[str, Any]:
        """Аудиофайл (wav/ogg/mp3/…) -> распознанный текст."""
        data = await file.read()
        if not data:
            raise HTTPException(status_code=400, detail="Пустой файл")
        try:
            wav, duration = decode_audio(data, file.filename)
            t0 = time.perf_counter()
            text, texts = voice.transcribe(wav)
            latency_ms = (time.perf_counter() - t0) * 1000
        except Exception as exc:  # noqa: BLE001
            logger.exception("STT error")
            raise HTTPException(status_code=500, detail=str(exc)) from exc
        return {
            "text": text,
            "texts": texts,
            "duration_s": round(duration, 3),
            "latency_ms": round(latency_ms, 1),
        }

    @app.post("/v1/tts")
    def tts(body: TTSRequest) -> Response:
        """Текст -> WAV-аудио (audio/wav)."""
        speaker = body.speaker or settings.tts_default_speaker
        language = body.language or settings.tts_default_language
        try:
            wav, sample_rate = voice.synthesize(
                body.text, speaker=speaker, language=language, instruct=body.instruct
            )
        except FileNotFoundError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        except Exception as exc:  # noqa: BLE001
            logger.exception("TTS error")
            raise HTTPException(status_code=500, detail=str(exc)) from exc
        return Response(
            content=_wav_bytes(wav, sample_rate),
            media_type="audio/wav",
            headers={
                "Content-Disposition": 'inline; filename="tts.wav"',
                "X-Sample-Rate": str(sample_rate),
                "X-Speaker": speaker,
                "X-Language": language,
            },
        )

    @app.post("/v1/vad")
    async def vad(
        file: UploadFile = File(...),
        threshold: float = Form(settings.vad_threshold),
        min_silence_ms: int = Form(settings.vad_min_silence_ms),
        speech_pad_ms: int = Form(settings.vad_speech_pad_ms),
    ) -> dict[str, Any]:
        """Аудиофайл -> сегменты речи (в секундах)."""
        data = await file.read()
        if not data:
            raise HTTPException(status_code=400, detail="Пустой файл")
        try:
            wav, duration = decode_audio(data, file.filename)
            t0 = time.perf_counter()
            segments = voice.speech_segments(
                wav,
                threshold=threshold,
                min_silence_ms=min_silence_ms,
                speech_pad_ms=speech_pad_ms,
            )
            latency_ms = (time.perf_counter() - t0) * 1000
        except Exception as exc:  # noqa: BLE001
            logger.exception("VAD error")
            raise HTTPException(status_code=500, detail=str(exc)) from exc
        speech_s = sum(s["end"] - s["start"] for s in segments)
        return {
            "duration_s": round(duration, 3),
            "speech_s": round(speech_s, 3),
            "segments": segments,
            "latency_ms": round(latency_ms, 1),
        }

    return app


app = create_app()


if __name__ == "__main__":
    import uvicorn

    settings = Settings()
    uvicorn.run(app, host=settings.host, port=settings.port)

"""Скачивает веса GigaAM (STT) и Qwen3-TTS (TTS) в локальные каталоги.

Запуск (из каталога `src/spacehackaton/models`):
    uv run python download_models.py

GigaAM кладётся в ~/.cache/gigaam (или в STT_CACHE), Qwen3-TTS — в
`weights/Qwen3-TTS-12Hz-0.6B-CustomVoice`. Повторный запуск ничего не качает.
"""

from __future__ import annotations

import argparse
import gc
import os
from pathlib import Path

HERE = Path(__file__).resolve().parent
DEFAULT_TTS_DIR = HERE / "weights" / "Qwen3-TTS-12Hz-0.6B-CustomVoice"
DEFAULT_TTS_REPO = "Qwen/Qwen3-TTS-12Hz-0.6B-CustomVoice"
TTS_ALLOW_PATTERNS = ["*.json", "*.txt", "*.safetensors", "README.md"]


def download_stt(model_name: str, cache: str | None) -> Path:
    import gigaam

    cache_dir = Path(cache or os.path.expanduser("~/.cache/gigaam")).expanduser()
    cache_dir.mkdir(parents=True, exist_ok=True)
    print(f"[STT] GigaAM {model_name} -> {cache_dir}")

    # load_model сам скачивает .ckpt и токенизаторы (если их ещё нет).
    model = gigaam.load_model(
        model_name,
        device="cpu",
        fp16_encoder=False,
        download_root=str(cache_dir),
    )
    del model
    gc.collect()

    ckpt = cache_dir / f"{model_name}.ckpt"
    size = ckpt.stat().st_size / 1e6 if ckpt.exists() else 0.0
    print(f"[STT] готово: {ckpt} ({size:.0f} MB)")
    return cache_dir


def download_tts(repo_id: str, dest: Path) -> Path:
    from huggingface_hub import snapshot_download

    print(f"[TTS] {repo_id} -> {dest}")
    snapshot_download(
        repo_id=repo_id,
        local_dir=str(dest),
        allow_patterns=TTS_ALLOW_PATTERNS,
    )
    print(f"[TTS] готово: {dest}")
    return dest


def main() -> None:
    parser = argparse.ArgumentParser(description="Скачать веса GigaAM и Qwen3-TTS")
    parser.add_argument("--stt-model", default=os.getenv("STT_MODEL", "v4_rnnt"))
    parser.add_argument("--stt-cache", default=os.getenv("STT_CACHE") or None)
    parser.add_argument("--tts-repo", default=DEFAULT_TTS_REPO)
    parser.add_argument(
        "--tts-dir",
        default=os.getenv("TTS_MODEL_DIR", str(DEFAULT_TTS_DIR)),
        type=Path,
    )
    parser.add_argument("--skip-stt", action="store_true")
    parser.add_argument("--skip-tts", action="store_true")
    args = parser.parse_args()

    if not args.skip_stt:
        download_stt(args.stt_model, args.stt_cache)
    if not args.skip_tts:
        download_tts(args.tts_repo, Path(args.tts_dir).expanduser())

    print("\nВсе модели на месте. Запуск сервера: uv run python server.py")


if __name__ == "__main__":
    main()

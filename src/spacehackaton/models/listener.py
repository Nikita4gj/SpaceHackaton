import json, os, queue, tempfile, time
import httpx, numpy as np, sounddevice as sd, soundfile as sf

SR = 16000
OLLAMA = os.getenv("OLLAMA_HOST", "http://127.0.0.1:11434")
MODEL = os.getenv("LLM_MODEL", "qwen3.5:4b")
TTS_DIR = os.getenv("TTS_MODEL", "models/Qwen3-TTS-12Hz-0.6B-CustomVoice")
SYSTEM = "Ты голосовой ассистент банка. Отвечай по-русски одной-двумя короткими фразами."


def stt_text(result):
    if isinstance(result, dict):
        for key in ("e2e", "raw"):
            text = getattr(result.get(key), "text", None)
            if text:
                return text.strip()
        for value in result.values():
            text = getattr(value, "text", None)
            if text:
                return text.strip()
    return str(result).strip()


def main():
    import gigaam, torch
    from silero_vad import VADIterator, load_silero_vad

    print("загружаю VAD и GigaAM…")
    vad = VADIterator(load_silero_vad(), sampling_rate=SR, threshold=0.5,
                      min_silence_duration_ms=700, speech_pad_ms=120)
    asr = gigaam.load_model("v4_rnnt", device="cpu", fp16_encoder=False)

    tts = None
    if os.getenv("NO_TTS") != "1":
        print("загружаю Qwen3-TTS…")
        from qwen_tts import Qwen3TTSModel
        tts = Qwen3TTSModel.from_pretrained(TTS_DIR, device_map="cpu", dtype=torch.float32)

    audio_q: queue.Queue = queue.Queue()

    def on_audio(indata, frames, time_info, status):
        audio_q.put(indata[:, 0].copy())

    print("слушаю… (Ctrl+C — выход)")
    with sd.InputStream(samplerate=SR, channels=1, dtype="float32",
                        blocksize=512, callback=on_audio):
        buf, speaking = [], False
        while True:
            chunk = audio_q.get()
            event = vad(torch.from_numpy(chunk))
            if event and "start" in event:
                speaking, buf = True, [chunk]
            elif speaking:
                buf.append(chunk)
            if not (event and "end" in event and speaking):
                continue

            speaking = False
            audio = np.concatenate(buf)
            if len(audio) / SR < 0.4:
                continue

            t0 = time.perf_counter()
            with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as fh:
                path = fh.name
            sf.write(path, audio, SR)
            text = stt_text(asr.transcribe(path))
            os.unlink(path)
            if not text:
                continue
            print(f"\nвы: {text}  (STT {(time.perf_counter() - t0) * 1000:.0f} мс)")

            t1 = time.perf_counter()
            resp = httpx.post(f"{OLLAMA}/api/chat", timeout=180, json={
                "model": MODEL, "stream": False,
                "messages": [{"role": "system", "content": SYSTEM},
                             {"role": "user", "content": text}],
            }).json()
            answer = (resp.get("message") or {}).get("content", "").strip()
            print(f"агент: {answer}  (LLM {(time.perf_counter() - t1) * 1000:.0f} мс)")

            if tts and answer:
                t2 = time.perf_counter()
                wavs, sr = tts.generate_custom_voice(text=answer, language="Russian",
                                                     speaker="Aiden", instruct="")
                print(f"  TTS {(time.perf_counter() - t2) * 1000:.0f} мс")
                sd.play(np.asarray(wavs[0]).squeeze(), sr)
                sd.wait()


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\nвыход")
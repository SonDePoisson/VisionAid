"""Reconnaissance vocale sur le PC (Whisper, `transformers`) des demandes enregistrées par le
téléphone (« je cherche ma gourde »).

Le téléphone enregistre quelques secondes (MediaRecorder : audio/mp4 sur iPhone, audio/webm
ailleurs) et envoie le fichier ; PyAV le décode en mémoire (mono, 16 kHz). Le programme ffmpeg
n'est plus nécessaire : l'application installée ne l'a pas, et lancée depuis le Finder elle ne
voit pas celui de Homebrew (toute demande finissait en « je n'ai pas compris », 29/11). Le modèle
est chargé en arrière-plan au démarrage du direct (téléchargé une seule fois, ~1 Go).
"""

from __future__ import annotations

import io
import tempfile
import threading
import time
from pathlib import Path

import numpy as np

from visionaid.utils.logging import get_logger

log = get_logger("stt")

SUFFIX = {
    "mp4": ".m4a",
    "aac": ".m4a",
    "m4a": ".m4a",
    "webm": ".webm",
    "ogg": ".ogg",
    "wav": ".wav",
}


SAMPLE_RATE = 16000  # fréquence attendue par Whisper


def decode_audio(audio: bytes, rate: int = SAMPLE_RATE) -> np.ndarray:
    """Fichier audio (octets : AAC/mp4, webm/opus, ogg, wav…) → signal mono float32 à `rate` Hz.

    PyAV embarque les bibliothèques de ffmpeg : aucun programme externe n'est nécessaire.
    """
    import av

    chunks = []
    with av.open(io.BytesIO(audio)) as container:
        stream = next(s for s in container.streams if s.type == "audio")
        resampler = av.AudioResampler(format="flt", layout="mono", rate=rate)
        for frame in container.decode(stream):
            for out in resampler.resample(frame):
                chunks.append(out.to_ndarray().reshape(-1))
        for out in resampler.resample(None):  # vide le rééchantillonneur
            chunks.append(out.to_ndarray().reshape(-1))
    if not chunks:
        return np.zeros(0, np.float32)
    return np.concatenate(chunks).astype(np.float32)


class WhisperSTT:
    """Transcription de courtes phrases, modèle chargé une fois (fil d'arrière-plan)."""

    def __init__(self, model: str = "openai/whisper-small", language: str = "fr") -> None:
        self.model_name = model
        self.language = {"fr": "french", "en": "english"}.get(language, language)
        self.pipe = None
        self.error: str | None = None
        self._ready = threading.Event()
        self._lock = threading.Lock()
        self.times: list[float] = []

    def preload(self) -> WhisperSTT:
        threading.Thread(target=self._load, name="whisper-load", daemon=True).start()
        return self

    def _load(self) -> None:
        try:
            import torch
            from transformers import pipeline

            dev = "mps" if torch.backends.mps.is_available() else "cpu"
            t0 = time.time()
            self.pipe = pipeline("automatic-speech-recognition", model=self.model_name, device=dev)
            log.info("Whisper prêt (%s sur %s, %.0f s)", self.model_name, dev, time.time() - t0)
        except Exception as e:  # noqa: BLE001 - modèle absent, pas de réseau…
            self.error = repr(e)[:300]
            log.error("Whisper indisponible : %s", self.error)
        finally:
            self._ready.set()

    def transcribe(self, audio: bytes, mime: str = "audio/mp4", timeout: float = 180.0) -> str:
        """Fichier audio (octets) → texte ; chaîne vide si échec."""
        if self.pipe is None and not self._ready.is_set():
            if not any(t.name == "whisper-load" for t in threading.enumerate()):
                self.preload()
            self._ready.wait(timeout)
        if self.pipe is None:
            return ""
        kw = {"generate_kwargs": {"language": self.language, "task": "transcribe"}}
        try:
            pcm = decode_audio(audio)
        except ImportError:
            pcm = None  # sans PyAV : ancien chemin (fichier décodé par le programme ffmpeg)
        except Exception as e:  # noqa: BLE001 - fichier illisible
            log.warning("Audio illisible (%s, %d octets) : %s", mime, len(audio), e)
            return ""
        if pcm is not None:
            if not len(pcm):
                log.warning("Audio vide (%s, %d octets)", mime, len(audio))
                return ""
            t0 = time.time()
            try:
                with self._lock:
                    r = self.pipe({"raw": pcm, "sampling_rate": SAMPLE_RATE}, **kw)
            except Exception as e:  # noqa: BLE001
                log.warning("Transcription impossible : %s", e)
                return ""
            self.times.append(time.time() - t0)
            text = str(r.get("text", "")).strip()
            log.info("Transcrit (%.1f s d'audio) : « %s »", len(pcm) / SAMPLE_RATE, text)
            return text
        sub = (mime or "").split("/")[-1].split(";")[0].strip().lower()
        suffix = SUFFIX.get(sub, ".m4a")
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / f"demande{suffix}"
            f.write_bytes(audio)
            t0 = time.time()
            try:
                with self._lock:
                    r = self.pipe(
                        str(f), generate_kwargs={"language": self.language, "task": "transcribe"}
                    )
            except Exception as e:  # noqa: BLE001 - fichier illisible
                log.warning("Transcription impossible : %s", e)
                return ""
            self.times.append(time.time() - t0)
        return str(r.get("text", "")).strip()

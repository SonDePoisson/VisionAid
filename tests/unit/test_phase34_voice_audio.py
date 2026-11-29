"""Phase 34 : la voix envoyée par le téléphone est décodée sans le programme ffmpeg.

L'application installée n'embarque pas ffmpeg et, lancée depuis le Finder, ne voit pas celui de
Homebrew : toute demande à la voix finissait en « je n'ai pas compris » (essai du 29/11).
"""

from __future__ import annotations

import io

import numpy as np
import pytest

from visionaid.phone.stt import SAMPLE_RATE, WhisperSTT, decode_audio

pytestmark = pytest.mark.unit
av = pytest.importorskip("av")


def _encode(fmt: str, codec: str, seconds: float = 1.0, rate: int = 48000) -> bytes:
    """Son de test encodé comme par le téléphone (AAC/mp4 sur iPhone, opus/webm ailleurs)."""
    buf = io.BytesIO()
    with av.open(buf, "w", format=fmt) as out:
        st = out.add_stream(codec, rate=rate)
        st.layout = "mono"
        n = int(seconds * rate)
        sig = (0.3 * np.sin(2 * np.pi * 440 * np.arange(n) / rate)).astype(np.float32)
        step = 1024
        for k in range(0, n, step):
            fr = av.AudioFrame.from_ndarray(sig[None, k : k + step], format="flt", layout="mono")
            fr.sample_rate = rate
            for p in st.encode(fr):
                out.mux(p)
        for p in st.encode(None):
            out.mux(p)
    return buf.getvalue()


@pytest.mark.parametrize(("fmt", "codec"), [("mp4", "aac"), ("webm", "libopus")])
def test_decode_phone_audio_without_ffmpeg_program(monkeypatch, fmt, codec):
    if codec not in av.codecs_available:
        pytest.skip(f"codec {codec} absent de PyAV")
    monkeypatch.setenv("PATH", "/nonexistent")  # comme une application lancée depuis le Finder
    pcm = decode_audio(_encode(fmt, codec))
    assert pcm.dtype == np.float32
    assert abs(len(pcm) / SAMPLE_RATE - 1.0) < 0.1  # 1 s, rééchantillonnée à 16 kHz
    assert 0.1 < np.abs(pcm).max() < 1.0


def test_transcribe_passes_decoded_audio_to_whisper(monkeypatch):
    monkeypatch.setenv("PATH", "/nonexistent")
    seen = {}

    def fake_pipe(inp, **kw):
        seen.update(inp)
        return {"text": " Je cherche mes lunettes. "}

    s = WhisperSTT()
    s.pipe = fake_pipe
    s._ready.set()
    assert s.transcribe(_encode("mp4", "aac"), "audio/mp4") == "Je cherche mes lunettes."
    assert seen["sampling_rate"] == SAMPLE_RATE and len(seen["raw"]) > 0.9 * SAMPLE_RATE


def test_unreadable_audio_gives_empty_text():
    s = WhisperSTT()
    s.pipe = lambda inp, **kw: {"text": "ne doit pas être appelé"}
    s._ready.set()
    assert s.transcribe(b"pas du son", "audio/mp4") == ""

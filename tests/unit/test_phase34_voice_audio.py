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


def _child_logs():
    from visionaid.utils.logging import get_logger

    get_logger("stt").info("Transcrit : « je cherche mes lunettes »")


def test_installed_app_log_includes_child_processes(tmp_path):
    """Sans terminal (Finder), les processus du guidage écrivent aussi dans le journal (29/11)."""
    import os
    import subprocess
    import sys
    from pathlib import Path

    entry = Path(__file__).parents[2] / "packaging" / "entry.py"
    code = f"""
import importlib.util, multiprocessing as mp, sys
sys.path.insert(0, {str(Path(__file__).parent)!r})
spec = importlib.util.spec_from_file_location("entry", {str(entry)!r})
m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
m._setup_frozen_env()
from test_phase34_voice_audio import _child_logs
if __name__ == "__main__":
    p = mp.get_context("spawn").Process(target=_child_logs); p.start(); p.join()
"""
    script = tmp_path / "run.py"
    script.write_text(code)
    env = dict(os.environ, VISIONAID_HOME=str(tmp_path / "home"))
    subprocess.run(
        [sys.executable, str(script)],
        env=env,
        stdout=subprocess.DEVNULL,  # comme une application lancée depuis le Finder
        stderr=subprocess.DEVNULL,
        timeout=120,
        check=True,
    )
    log = (tmp_path / "home" / "logs" / "visionaid.log").read_text(encoding="utf-8")
    assert "je cherche mes lunettes" in log


def test_glasses_sheet_uses_the_word_that_fires():
    """Seul « glasses case » sortait sur de vraies lunettes posées (essai du 29/11)."""
    from visionaid.perception.target import load_config_for_target

    cfg = load_config_for_target("je cherche des lunettes")
    assert cfg.target.name == "lunettes"
    assert "glasses case" in cfg.detector.text_prompts
    assert cfg.reid.textonly_conf == pytest.approx(0.45)

"""Point d'entrée de l'application empaquetée (PyInstaller).

Différences avec `visionaid` lancé depuis les sources :
- `multiprocessing.freeze_support()` : le guidage et la préparation des modèles lancent des
  processus « spawn » ; dans l'exécutable figé, ce sont des copies de ce programme qu'il faut
  rediriger vers le bon code au lieu de relancer l'application.
- les caches écrits par les bibliothèques (numba, Hugging Face, torch, Ultralytics) vont dans le
  dossier de l'utilisateur : le dossier de l'application est en lecture seule (surtout sur Mac).
- les modèles (~2,6 Go) vont dans `<dossier VisionAId>/models`, pas dans les caches partagés
  (~/.cache/huggingface, ~/.cache/torch) : tout ce qui est lourd part à la désinstallation.
- `--uninstall` supprime ce dossier (réglages, certificats, journal, modèles).
"""

from __future__ import annotations

import multiprocessing
import os
import sys


def _no_console(f) -> bool:
    """Pas de vrai terminal : None (Windows), ou /dev/null (Mac lancé depuis le Finder)."""
    try:
        return f is None or not f.isatty()
    except (AttributeError, ValueError):
        return True


def _send_output_to(fh) -> None:
    """Sorties sans terminal → journal, au niveau Python **et** des descripteurs 1 et 2.

    Le guidage tourne dans des processus séparés : ils héritent des descripteurs du système, pas
    des objets `sys.stdout` / `sys.stderr`. Sans `dup2`, seul le processus principal écrivait
    dans le journal ; les demandes entendues et les détections n'y figuraient pas (29/11).
    """
    for fd, name in ((1, "stdout"), (2, "stderr")):
        if not _no_console(getattr(sys, name)):
            continue
        try:
            os.dup2(fh.fileno(), fd)
        except OSError:
            pass
        setattr(sys, name, fh)


def _setup_frozen_env() -> None:
    from visionaid.utils.config import user_dir

    home = user_dir()
    cache = home / ".cache"
    # modèles téléchargés : dans le dossier de VisionAId, supprimé à la désinstallation
    os.environ.setdefault("HF_HOME", str(home / "models" / "huggingface"))
    os.environ.setdefault("TORCH_HOME", str(home / "models" / "torch"))
    os.environ.setdefault("NUMBA_CACHE_DIR", str(cache / "numba"))
    os.environ.setdefault("YOLO_CONFIG_DIR", str(cache / "ultralytics"))
    os.environ.setdefault("MPLCONFIGDIR", str(cache / "matplotlib"))
    os.environ.setdefault("MPLBACKEND", "Agg")  # pas de Tk dans l'application
    # Ultralytics ne doit pas tenter de `pip install` dans l'exécutable figé
    os.environ.setdefault("YOLO_AUTOINSTALL", "False")
    home.mkdir(parents=True, exist_ok=True)
    for d in ("numba", "ultralytics", "matplotlib"):
        (cache / d).mkdir(parents=True, exist_ok=True)

    # Sans console, le journal va dans un fichier, utile en cas de problème. Sous Windows,
    # stdout/stderr valent None ; sur Mac lancé depuis le Finder, ils existent mais vont vers
    # /dev/null (aucun journal n'était écrit, 29/11) : seul un vrai terminal garde la console.
    if _no_console(sys.stdout) or _no_console(sys.stderr):
        logs = home / "logs"
        logs.mkdir(parents=True, exist_ok=True)
        fh = open(logs / "visionaid.log", "a", buffering=1, encoding="utf-8")  # noqa: SIM115
        _send_output_to(fh)
    # Lancé depuis le Finder / le menu Démarrer : le répertoire courant peut être « / »
    try:
        os.chdir(home)
    except OSError:
        pass


def uninstall() -> int:
    """`--uninstall` : supprime les données de VisionAId (réglages, certificats, journal, caches,
    modèles). Appelé par les désinstalleurs (Windows, Mac) ; sous Linux, supprime aussi l'AppImage.
    Le programme lui-même (dossier d'installation, VisionAId.app) est retiré par le désinstalleur.
    """
    import shutil
    from pathlib import Path

    from visionaid.utils.config import user_dir

    if sys.stdout is None:  # exécutable sans console (Windows)
        sys.stdout = open(os.devnull, "w")  # noqa: SIM115
    home = user_dir().resolve()
    # garde-fou : jamais la racine, le dossier personnel, ni un dossier qui n'est pas à VisionAId
    # (`VISIONAID_HOME` peut pointer n'importe où)
    if home in (Path.home().resolve(), Path(home.anchor)) or "visionaid" not in home.name.lower():
        print(f"Dossier non reconnu comme celui de VisionAId, rien supprimé : {home}")
        return 2
    if home.exists():
        shutil.rmtree(home, ignore_errors=True)
    print(("Supprimé : " if not home.exists() else "Suppression incomplète : ") + str(home))
    appimage = os.environ.get("APPIMAGE")  # défini quand on est lancé depuis l'AppImage
    if appimage and Path(appimage).name.lower().startswith("visionaid"):
        Path(appimage).unlink(missing_ok=True)
        print(f"Supprimé : {appimage}")
    return 0 if not home.exists() else 1


def self_test() -> int:
    """`--self-test` : charge chaque bibliothèque lourde comme le fera l'application (sans
    télécharger de modèle). Sert à vérifier l'exécutable figé (CI, packaging/smoke_test.py)."""
    import importlib
    import traceback

    import numpy as np

    def numba_kernels() -> None:
        from visionaid.audio.binaural import spatialize
        from visionaid.planning.astar import warmup

        warmup()
        spatialize(np.zeros(4800, dtype=np.float32), np.zeros(4800), 48000)

    def yolo() -> None:
        from ultralytics import YOLO  # noqa: F401
        from ultralytics.utils import AUTOINSTALL

        assert not AUTOINSTALL, "Ultralytics ne doit pas installer de paquets"

    def hf() -> None:
        from transformers import (  # noqa: F401
            AutoModel,
            AutoModelForDepthEstimation,
            CLIPModel,
            CLIPTokenizer,
            pipeline,
        )

    def pyav() -> None:
        # décode un vrai fichier (WAV en mémoire) comme la voix envoyée par le téléphone
        import io
        import wave

        from visionaid.phone.stt import decode_audio

        buf = io.BytesIO()
        with wave.open(buf, "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(48000)
            w.writeframes((np.sin(np.arange(4800) / 10) * 8000).astype(np.int16).tobytes())
        pcm = decode_audio(buf.getvalue())
        assert 1500 < len(pcm) < 1700, len(pcm)  # 0,1 s à 16 kHz

    checks = {
        "torch": lambda: importlib.import_module("torch").zeros(2).sum(),
        "cv2": lambda: importlib.import_module("cv2"),
        "numba": numba_kernels,
        "ultralytics": yolo,
        "transformers": hf,
        "pocket_tts": lambda: importlib.import_module("pocket_tts"),
        "webview": lambda: importlib.import_module("webview"),
        "zeroconf": lambda: importlib.import_module("zeroconf"),
        "voix (PyAV)": pyav,
        "ressources": lambda: importlib.import_module("visionaid.utils.config").load_raw(),
        "graphe": lambda: importlib.import_module("visionaid.apps.live_blocks"),
    }
    failed = 0
    for name, fn in checks.items():
        try:
            fn()
            print(f"[ok]     {name}", flush=True)
        except Exception:  # noqa: BLE001
            failed += 1
            print(f"[ÉCHEC]  {name}\n{traceback.format_exc()}", flush=True)
    print("auto-test :", "OK" if not failed else f"{failed} échec(s)", flush=True)
    return 1 if failed else 0


if __name__ == "__main__":
    multiprocessing.freeze_support()
    if "--uninstall" in sys.argv[1:]:
        # avant _setup_frozen_env : ni journal ouvert ni répertoire courant dans le dossier
        # à supprimer (Windows refuse de supprimer un dossier en cours d'utilisation)
        raise SystemExit(uninstall())
    if getattr(sys, "frozen", False):
        _setup_frozen_env()
    if "--self-test" in sys.argv[1:]:
        raise SystemExit(self_test())
    from visionaid.app.__main__ import main

    raise SystemExit(main())

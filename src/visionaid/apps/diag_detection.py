"""Diagnostic de la reconnaissance de l'objet sur des sessions réelles : quand l'objet est vu, quand
le système le reconnaît, quelle part des images où il est visible est reconnue, et sur quoi
d'autre il se trompe.

Vérité terrain approchée : un premier passage du détecteur seul (seuil très bas, prompts de la
cible), sans suivi ni ReID, garde les boîtes dont la couleur correspond à la gourde de nos essais
(orange + gris, `reid.orange_*` / `gray_*`). Ce passage ne dépend pas du code évalué et il est mis
en cache (.cache/diag_detection). Il ne vaut que pour les sessions « gourde » enregistrées.

Exemples :
    uv run python -m visionaid.apps.diag_detection --all --out outputs/diag_detection
    uv run python -m visionaid.apps.diag_detection data/sessions/20261122-105341_gourde_demo2
    uv run python -m visionaid.apps.diag_detection --compare outputs/diag_det_avant outputs/diag_detection
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import numpy as np

from visionaid.utils.config import resolve_path

GT_MIN_CONF = 0.05  # boîte brute retenue comme vérité terrain…
GT_MIN_COLOR = 0.30  # …si sa proportion orange + gris le confirme


def _iou(a, b) -> float:
    x0, y0 = max(a[0], b[0]), max(a[1], b[1])
    x1, y1 = min(a[2], b[2]), min(a[3], b[3])
    inter = max(0.0, x1 - x0) * max(0.0, y1 - y0)
    ua = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - inter
    return inter / max(ua, 1e-9)


def _matches(box, gts) -> bool:
    """Même objet : recouvrement, ou centre de l'une dans l'autre (boîtes minuscules)."""
    cx, cy = (box[0] + box[2]) / 2, (box[1] + box[3]) / 2
    for g in gts:
        if _iou(box, g) >= 0.3:
            return True
        gx, gy = (g[0] + g[2]) / 2, (g[1] + g[3]) / 2
        if (
            g[0] <= cx <= g[2]
            and g[1] <= cy <= g[3]
            or box[0] <= gx <= box[2]
            and box[1] <= gy <= box[3]
        ):
            return True
    return False


def ground_truth(cfg, session_dir: Path) -> dict[int, list[list[float]]]:
    """Boîtes de la gourde par image (passage du détecteur seul + couleur), en cache."""
    from visionaid.io.session import SessionSource, load_session
    from visionaid.perception.detector import YoloDetector
    from visionaid.perception.reid import ColorModel, masked_crop

    s = load_session(session_dir)
    cpath = resolve_path(cfg.paths.cache) / "diag_detection" / f"{s.dir.name}_gt.json"
    if cpath.exists():
        return {int(k): v for k, v in json.loads(cpath.read_text()).items()}
    det = YoloDetector(cfg)
    det.conf = GT_MIN_CONF
    cm = ColorModel.from_cfg(cfg.reid)
    gt: dict[int, list[list[float]]] = {}
    for f in SessionSource.from_config(cfg, s.dir):
        d = det.detect(f.image, f.t, f.frame_idx)
        boxes = []
        for i, b in enumerate(d.boxes):
            crop, mask = masked_crop(f.image, b, None if d.masks is None else d.masks[i])
            if cm.proportion_score(crop, mask) >= GT_MIN_COLOR:
                boxes.append([float(x) for x in b])
        gt[int(f.frame_idx)] = boxes
    cpath.parent.mkdir(parents=True, exist_ok=True)
    cpath.write_text(json.dumps(gt))
    return gt


def diag_session(session_dir, cfg=None) -> tuple[dict, list[dict]]:
    """Rejoue la perception de production et la compare à la vérité terrain."""
    from visionaid.io.session import SessionSource, load_session
    from visionaid.perception.pipeline import PerceptionBlock
    from visionaid.perception.target import load_config_for_target

    s = load_session(session_dir)
    cfg = cfg or load_config_for_target(s.meta.get("target") or "où est ma gourde")
    gt = ground_truth(cfg, s.dir)
    block = PerceptionBlock(cfg)
    frames: list[dict] = []
    t0 = None
    for f in SessionSource.from_config(cfg, s.dir):
        t0 = f.t if t0 is None else t0
        d = block(f)
        k = d.target_idx if d.target_idx >= 0 else getattr(d, "candidate_idx", -1)
        box = [float(x) for x in d.boxes[k]] if k >= 0 else None
        g = gt.get(int(f.frame_idx), [])
        frames.append(
            {
                "t": float(f.t - t0),
                "visible": bool(g),
                "known": box is not None,
                "kind": "confirmed" if d.target_idx >= 0 else ("candidate" if box else None),
                "good": bool(box is not None and _matches(box, g)),
                "track": int(d.target_track_id),
            }
        )
    return summarize(s.dir.name, frames, block), frames


def summarize(name: str, frames: list[dict], block=None) -> dict:
    vis = [f for f in frames if f["visible"]]
    first_vis = next((f["t"] for f in vis), None)
    first_ok = next((f["t"] for f in frames if f["good"]), None)
    wrong = [f for f in frames if f["known"] and not f["good"] and not f["visible"]]
    tracks = [f["track"] for f in frames if f["track"] >= 0]
    switches = sum(1 for a, b in zip(tracks, tracks[1:], strict=False) if a != b)
    return {
        "session": name,
        "duration_s": frames[-1]["t"] if frames else 0.0,
        "visible_frames": len(vis),
        "first_visible_s": first_vis,
        "first_recognized_s": first_ok,
        "delay_s": None if first_vis is None or first_ok is None else first_ok - first_vis,
        "recall": float(np.mean([f["good"] for f in vis])) if vis else None,
        "wrong_frames": len(wrong),
        "target_switches": switches,
        "reid": getattr(getattr(block, "reid", None), "backend", None),
    }


def print_table(rows: list[dict], title: str = "") -> None:
    if title:
        print(title)
    print(
        f"{'session':34s} {'vue':>6s} {'reconnue':>9s} {'délai':>6s} {'rappel':>7s} {'fausses':>8s} {'chgts':>6s}"
    )
    fmt = lambda x, p="{:.1f}": "-" if x is None else p.format(x)  # noqa: E731
    for r in rows:
        print(
            f"{r['session'][-34:]:34s} {fmt(r['first_visible_s']):>6s} {fmt(r['first_recognized_s']):>9s}"
            f" {fmt(r['delay_s']):>6s} {fmt(r['recall'], '{:.0%}'):>7s} {r['wrong_frames']:>8d}"
            f" {r['target_switches']:>6d}"
        )
    d = [r["delay_s"] for r in rows if r["delay_s"] is not None]
    rc = [r["recall"] for r in rows if r["recall"] is not None]
    print(
        f"{'médiane':34s} {'':>6s} {'':>9s} {np.median(d) if d else float('nan'):>6.1f}"
        f" {np.median(rc) if rc else float('nan'):>7.0%} {sum(r['wrong_frames'] for r in rows):>8d}"
        f" {sum(r['target_switches'] for r in rows):>6d}"
    )


GOURDE_SESSIONS = (
    "gourde_piece",
    "gourde_son_live2",
    "gourde_son_live",
    "gourde_demo",
    "gourde_direct2",
)


def main(argv=None) -> list[dict]:
    from visionaid.apps.session_info import list_sessions
    from visionaid.utils.config import load_config

    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("sessions", nargs="*")
    ap.add_argument("--all", action="store_true", help="toutes les sessions « gourde » avec images")
    ap.add_argument("--out", default="outputs/diag_detection")
    ap.add_argument("--compare", nargs=2, metavar=("AVANT", "APRES"))
    ap.add_argument("--set", action="append", default=[], help="surcharge de config clé=valeur")
    args = ap.parse_args(argv)
    if args.compare:
        for label, d in zip(("Avant", "Après"), args.compare, strict=True):
            rows = [json.loads(p.read_text()) for p in sorted(Path(d).glob("*_summary.json"))]
            print_table(rows, f"\n{label} ({d})")
        return []
    dirs = [Path(p) for p in args.sessions]
    if args.all:
        for p in list_sessions(resolve_path(load_config().session.dir)):
            p = Path(p)
            if any(k in p.name for k in GOURDE_SESSIONS) and any((p / "frames").glob("*.jpg")):
                dirs.append(p)
    ov = {}
    for kv in args.set:
        k, v = kv.split("=", 1)
        try:
            ov[k] = json.loads(v)
        except json.JSONDecodeError:
            ov[k] = v
    out = resolve_path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    rows = []
    for d in dirs:
        from visionaid.io.session import load_session
        from visionaid.perception.target import load_config_for_target

        s = load_session(d)
        cfg = load_config_for_target(
            s.meta.get("target") or "où est ma gourde", overrides=ov or None
        )
        summ, frames = diag_session(d, cfg)
        (out / f"{d.name}_summary.json").write_text(json.dumps(summ, indent=1))
        (out / f"{d.name}_frames.json").write_text(json.dumps(frames))
        rows.append(summ)
        print_table([summ])
    print_table(rows, "\nRésumé")
    return rows


if __name__ == "__main__":
    main()

"""Suivi multi-objets (IoU + vitesse constante, affectation hongroise) et décision « cible » par piste."""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
from scipy.optimize import linear_sum_assignment

from visionaid.bus.messages import Detections


def iou_matrix(a: np.ndarray, b: np.ndarray) -> np.ndarray:
    """IoU entre boîtes xyxy (N,4) et (M,4)."""
    if len(a) == 0 or len(b) == 0:
        return np.zeros((len(a), len(b)))
    x0 = np.maximum(a[:, None, 0], b[None, :, 0])
    y0 = np.maximum(a[:, None, 1], b[None, :, 1])
    x1 = np.minimum(a[:, None, 2], b[None, :, 2])
    y1 = np.minimum(a[:, None, 3], b[None, :, 3])
    inter = np.clip(x1 - x0, 0, None) * np.clip(y1 - y0, 0, None)
    aa = (a[:, 2] - a[:, 0]) * (a[:, 3] - a[:, 1])
    ab = (b[:, 2] - b[:, 0]) * (b[:, 3] - b[:, 1])
    return inter / np.maximum(aa[:, None] + ab[None, :] - inter, 1e-9)


def center_dist(a: np.ndarray, b: np.ndarray, min_gate_px: float = 0.0) -> np.ndarray:
    """Distance entre centres normalisée par la diagonale de la boîte de piste.

    La diagonale est prise au moins égale à 2 × `min_gate_px` : la porte d'association
    (distance < 0,5 × diagonale) vaut alors au moins `min_gate_px` pixels. Sans ce plancher, un
    objet lointain (boîte de 28 × 10 px, porte de ~15 px) changeait de piste à chaque image dès que
    le téléphone bougeait (essais du 22/11 : 6 pistes en 0,6 s).
    """
    ca = np.stack([(a[:, 0] + a[:, 2]) / 2, (a[:, 1] + a[:, 3]) / 2], 1)
    cb = np.stack([(b[:, 0] + b[:, 2]) / 2, (b[:, 1] + b[:, 3]) / 2], 1)
    diag = np.maximum(np.hypot(a[:, 2] - a[:, 0], a[:, 3] - a[:, 1]), 2.0 * min_gate_px)
    return np.linalg.norm(ca[:, None] - cb[None], axis=2) / np.maximum(diag[:, None], 1e-6)


@dataclass
class Track:
    """Piste d'un objet."""

    id: int
    box: np.ndarray
    vel: np.ndarray = field(default_factory=lambda: np.zeros(4))
    hits: int = 1
    misses: int = 0
    score_ema: float = 0.0
    above: int = 0  # frames consécutives au-dessus du seuil
    below: int = 0  # frames consécutives sous le seuil bas (une fois confirmée)
    confirmed: bool = False
    label: str = ""
    cand_hits: int = 0  # images consécutives au-dessus du seuil « probable »
    color_ema: float | None = None  # score de couleur lissé (None : pas de modèle de couleur)
    evidence: float = 0.0  # preuves de détection cumulées (intégrateur à fuite)
    big_low: int = 0  # mode photos : images vues assez grandes avec un score ReID trop bas
    rejected: bool = False  # mode photos : la ReID a pu juger et ce n'est pas l'objet de la personne

    def predict(self) -> np.ndarray:
        return self.box + self.vel


class TargetTracker:
    """Pistes + hystérésis : confirmée après N frames ≥ seuil, perdue après M frames sans détection.

    Mode catégorie (`category=True`, cible reconnue par son nom sans photo : « une gourde ») : le
    score est la confiance du détecteur et la décision cumule les preuves dans le temps. Chaque
    détection apporte (confiance − plancher), avec plancher = `category_floor_ratio` × seuil ; la
    somme fuit (× `category_decay` par image, × `category_miss_decay` sans détection). La piste est
    confirmée quand la somme atteint `category_confirm` : 2 images à 0,7, une dizaine à 0,35 ;
    une suite de détections faibles (< ~0,30, dessins sur une affiche) n'y arrive jamais.
    """

    def __init__(self, cfg, threshold: float, category: bool = False) -> None:
        t = cfg.tracker
        self.iou_match = float(t.iou_match)
        self.confirm_frames = int(t.confirm_frames)
        self.lost_frames = int(t.lost_frames)
        self.max_age = int(t.max_age_frames)
        self.alpha = float(t.score_ema)
        self.gate_px = float(getattr(t, "gate_min_px", 0.0) or 0.0)
        self.keep_bonus = float(getattr(t, "established_bonus", 0.0) or 0.0)
        self.category = bool(category)
        self.threshold = float(threshold)
        self.low_threshold = 0.85 * self.threshold
        self.reject_threshold = 0.6 * self.threshold
        # preuves de détection (confiance du détecteur), dans les deux modes
        det_ref = self.threshold if self.category else float(cfg.reid.textonly_conf)
        self.floor = float(getattr(t, "category_floor_ratio", 0.6)) * det_ref
        self.decay = float(getattr(t, "category_decay", 0.9))
        self.miss_decay = float(getattr(t, "category_miss_decay", 0.85))
        self.ev_confirm = float(getattr(t, "category_confirm", 0.9))
        if self.category:
            self.low_threshold = self.floor  # détection attribuée à la cible dès le plancher
        # mode photos (« ma gourde ») : un objet de la catégorie trop petit pour la ReID devient
        # « probable » sur les seules preuves de détection ; la ReID tranche quand il est assez grand
        self.early = not self.category and bool(getattr(t, "photo_early_candidate", False))
        self.verify_px = float(getattr(t, "photo_verify_px", 80.0))
        self.verify_frames = int(getattr(t, "photo_verify_frames", 3))
        self.early_min_color = float(getattr(t, "photo_early_min_color", 0.0) or 0.0)
        self.cand_threshold = float(getattr(t, "candidate_ratio", 1.0)) * self.threshold
        self.cand_frames = int(getattr(t, "candidate_frames", 10**6))
        # une cible « probable » doit aussi avoir la bonne couleur (thermos noir ≠ gourde orange)
        self.cand_min_color = float(getattr(t, "candidate_min_color", 0.0) or 0.0)
        if self.category:
            self.cand_frames = 10**6  # pas d'étape « probable » : les preuves cumulées suffisent
        self.candidate_id = -1
        self.tracks: list[Track] = []
        self._next_id = 1
        self.target_id = -1

    def _match(self, boxes: np.ndarray, scores: np.ndarray) -> list[tuple[int, int]]:
        if not self.tracks or len(boxes) == 0:
            return []
        pred = np.stack([t.predict() for t in self.tracks])
        iou = iou_matrix(pred, boxes)
        cd = center_dist(pred, boxes, self.gate_px)
        cost = 1.0 - iou + 0.5 * np.minimum(cd, 2.0)
        gate = (iou >= self.iou_match) | (cd < 0.5)
        # Gating d'apparence : une piste confirmée ne peut pas absorber un objet d'apparence
        # incompatible (sinon elle « saute » sur un voisin quand la cible n'est pas détectée).
        conf = np.array([t.confirmed for t in self.tracks])
        incompatible = scores[None, :] < self.reject_threshold
        gate &= ~(conf[:, None] & incompatible)
        # Priorité aux pistes établies : à coût voisin, la détection va à la piste confirmée (ou
        # la plus ancienne) plutôt qu'à une piste neuve née d'un doublon, qui « volait » la cible.
        hits = np.array([min(t.hits, 5) / 5.0 for t in self.tracks])
        cost = cost - self.keep_bonus * (conf + 0.5 * hits)[:, None]
        cost[~gate] = 1e6
        r, c = linear_sum_assignment(cost)
        return [(i, j) for i, j in zip(r, c, strict=True) if gate[i, j]]

    def update(
        self,
        dets: Detections,
        reid_scores: np.ndarray | None,
        color_scores: np.ndarray | None = None,
    ) -> Detections:
        """Met à jour les pistes ; remplit `track_ids`, `reid_scores`, `target_idx`, `target_track_id`.

        `color_scores` (optionnel) : part couleur du score ReID, exigée pour une cible probable.
        """
        n = len(dets.boxes)
        scores = (
            np.zeros(n, np.float32) if reid_scores is None else np.asarray(reid_scores, np.float32)
        )
        det_conf = np.asarray(dets.scores, np.float32).reshape(-1)
        if len(det_conf) != n:
            det_conf = scores
        colors = None if color_scores is None or len(color_scores) != n else color_scores
        matches = self._match(dets.boxes, scores)
        matched_t = {i for i, _ in matches}
        matched_d = {j for _, j in matches}
        track_ids = np.full(n, -1, int)
        for i, j in matches:
            tr = self.tracks[i]
            new = dets.boxes[j].astype(np.float64)
            tr.vel = 0.5 * tr.vel + 0.5 * (new - tr.box) / (tr.misses + 1)
            tr.box = new
            tr.hits += 1
            tr.misses = 0
            tr.label = dets.labels[j] if j < len(dets.labels) else tr.label
            self._update_det(tr, float(det_conf[j]))
            self._update_score(tr, float(scores[j]))
            self._verify(tr, float(scores[j]))
            self._update_color(tr, None if colors is None else float(colors[j]))
            track_ids[j] = tr.id
        for i, tr in enumerate(self.tracks):
            if i not in matched_t:
                tr.misses += 1
                tr.box = tr.predict()
                tr.vel *= 0.5
                tr.above = 0
                tr.evidence *= self.miss_decay
                if tr.misses >= self.lost_frames:
                    tr.confirmed = False
        for j in range(n):
            if j not in matched_d:
                tr = Track(
                    id=self._next_id,
                    box=dets.boxes[j].astype(np.float64),
                    label=dets.labels[j] if j < len(dets.labels) else "",
                )
                self._next_id += 1
                tr.score_ema = float(scores[j])
                self._update_det(tr, float(det_conf[j]))
                self._update_score(tr, float(scores[j]), init=True)
                self._verify(tr, float(scores[j]))
                self._update_color(tr, None if colors is None else float(colors[j]))
                self.tracks.append(tr)
                track_ids[j] = tr.id
        self.tracks = [t for t in self.tracks if t.misses <= self.max_age]
        self._select_target()
        target_idx = -1
        if self.target_id >= 0:
            hits = np.where(track_ids == self.target_id)[0]
            # la détection n'est attribuée à la cible que si son apparence reste plausible
            if len(hits) and scores[hits[0]] >= self.low_threshold:
                target_idx = int(hits[0])
        dets.track_ids = track_ids
        dets.reid_scores = scores
        dets.target_idx = target_idx
        dets.target_track_id = self.target_id
        # cible probable : tant qu'aucune cible n'est confirmée, meilleure piste stable au-dessus
        # du seuil « probable » (gourde lointaine : score juste sous le seuil de confirmation)
        dets.candidate_idx = -1
        self.candidate_id = -1
        if target_idx < 0 and self.target_id < 0:
            cands = [
                t
                for t in self.tracks
                if not t.confirmed
                and t.misses == 0
                and t.cand_hits >= self.cand_frames
                and t.score_ema >= self.cand_threshold
                and (t.color_ema is None or t.color_ema >= self.cand_min_color)
            ]
            key = lambda t: t.score_ema  # noqa: E731
            if not cands and self.early:
                # pas encore jugeable par la ReID (objet lointain) : preuves de détection seules
                cands = [
                    t
                    for t in self.tracks
                    if not t.confirmed
                    and t.misses == 0
                    and not t.rejected
                    and t.box[3] - t.box[1] < self.verify_px
                    and t.evidence >= self.ev_confirm
                    and (t.color_ema is None or t.color_ema >= self.early_min_color)
                ]
                key = lambda t: t.evidence  # noqa: E731
            if cands:
                best = max(cands, key=key)
                hits = np.where(track_ids == best.id)[0]
                if len(hits):
                    self.candidate_id = best.id
                    dets.candidate_idx = int(hits[0])
        return dets

    def _update_color(self, tr: Track, c: float | None) -> None:
        if c is None:
            return
        tr.color_ema = c if tr.color_ema is None else self.alpha * c + (1 - self.alpha) * tr.color_ema

    def _update_score(self, tr: Track, s: float, init: bool = False) -> None:
        if self.category:
            self._update_evidence(tr, s, init)
            return
        if not init:
            tr.score_ema = self.alpha * s + (1 - self.alpha) * tr.score_ema
        # persistance jugée sur le score lissé : de loin, le score image par image oscille
        # autour du seuil (0,46-0,55 pour 0,49) et un critère « 5 images d'affilée » repartait
        # sans cesse de zéro (live4 : gourde nettement vue de 26 à 53 s, reconnue à 55 s).
        # Les faux objets de forme proche restent écartés par la couleur (candidate_min_color).
        tr.cand_hits = tr.cand_hits + 1 if tr.score_ema >= self.cand_threshold else 0
        if s >= self.threshold:
            tr.above += 1
            tr.below = 0
        else:
            tr.above = 0
            tr.below = tr.below + 1 if s < self.low_threshold else 0
        if not tr.confirmed and tr.above >= self.confirm_frames:
            tr.confirmed = True
        if tr.confirmed and tr.below >= self.lost_frames:
            tr.confirmed = False

    def _update_det(self, tr: Track, conf: float) -> None:
        """Preuves de détection : intégrateur à fuite sur (confiance − plancher), borné à 3 × seuil."""
        cap = 3.0 * self.ev_confirm
        tr.evidence = float(np.clip(self.decay * tr.evidence + (conf - self.floor), 0.0, cap))

    def _verify(self, tr: Track, s: float) -> None:
        """Mode photos : objet assez grand pour la ReID (≥ `photo_verify_px`) et score sous le seuil
        « probable » `photo_verify_frames` fois d'affilée : ce n'est pas l'objet de la personne."""
        if not self.early or tr.box[3] - tr.box[1] < self.verify_px:
            return
        tr.big_low = tr.big_low + 1 if s < self.cand_threshold else 0
        if tr.big_low >= self.verify_frames:
            tr.rejected = True

    def _update_evidence(self, tr: Track, s: float, init: bool) -> None:
        """Mode catégorie : confirmation sur les preuves cumulées (`_update_det`)."""
        if not init:
            tr.score_ema = self.alpha * s + (1 - self.alpha) * tr.score_ema
        tr.below = tr.below + 1 if s < self.floor else 0
        if not tr.confirmed and tr.evidence >= self.ev_confirm:
            tr.confirmed = True
        if tr.confirmed and (tr.below >= self.lost_frames or tr.evidence <= 0.0):
            tr.confirmed = False

    def _select_target(self) -> None:
        conf = [t for t in self.tracks if t.confirmed]
        if not conf:
            self.target_id = -1
            return
        current = [t for t in conf if t.id == self.target_id]
        if current:
            return
        key = (lambda t: t.evidence) if self.category else (lambda t: t.score_ema)
        self.target_id = max(conf, key=key).id

    @property
    def target_track(self) -> Track | None:
        for t in self.tracks:
            if t.id == self.target_id:
                return t
        return None

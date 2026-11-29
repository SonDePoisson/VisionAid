"""Phases 31-32 : reconnaissance d'un objet par sa catégorie (une gourde, pas *la* gourde) et suivi
robuste des objets lointains (essais en direct du 22/11, voir docs/analyse_detection.md)."""

from __future__ import annotations

import numpy as np
import pytest

from visionaid.bus.messages import Detections
from visionaid.perception.detector import StubDetector
from visionaid.perception.pipeline import merge_duplicates
from visionaid.perception.tracker import TargetTracker
from visionaid.utils.config import load_config

pytestmark = pytest.mark.unit
IMG = np.zeros((640, 480, 3), np.uint8)
SMALL = np.array([200, 300, 210, 328], float)  # gourde à ~6 m : 10 × 28 px
TH = 0.35  # reid.textonly_conf


def _dets(items, k=0):
    return StubDetector({k: items}).detect(IMG, k / 10, k)


def run(tracker, seq, labels="bottle"):
    out = []
    for k, items in enumerate(seq):
        d = _dets([(b, s, labels) for b, s in items], k)
        out.append(tracker.update(d, np.array([s for _, s in items], np.float32)))
    return out


def test_merge_keeps_one_box_per_object():
    a = np.array([100, 100, 140, 200], float)
    d = _dets(
        [
            (a, 0.4, "water bottle"),
            (a + [1, 2, 1, 0], 0.8, "bottle"),
            (a + [200, 0, 200, 0], 0.3, "flask"),
        ]
    )
    m = merge_duplicates(d)
    assert len(m.boxes) == 2
    assert np.allclose(sorted(m.scores), [0.3, 0.8])  # le doublon le plus faible part
    cap = np.array([105, 100, 135, 130], float)  # bouchon seul, inclus dans la bouteille
    assert len(merge_duplicates(_dets([(a, 0.7, "bottle"), (cap, 0.2, "flask")])).boxes) == 1


def test_small_moving_object_keeps_one_track():
    """Objet minuscule qui dérive de 15 px par image avec un tremblement de ±10 px (téléphone en
    main) : une seule piste. Avec l'ancienne porte (0,5 × diagonale ≈ 15 px), une piste par image."""
    cfg = load_config()
    tr = TargetTracker(cfg, TH, category=True)
    res = run(
        tr, [[(SMALL + (15 * k + 10 * (-1) ** k) * np.array([1, 0, 1, 0]), 0.7)] for k in range(8)]
    )
    ids = {int(d.track_ids[0]) for d in res}
    assert len(ids) == 1


def test_duplicate_track_does_not_steal_target():
    cfg = load_config()
    tr = TargetTracker(cfg, TH, category=True)
    a = np.array([100, 100, 140, 200], float)
    run(tr, [[(a, 0.7)]] * 4)
    tid = tr.target_id
    assert tid > 0
    # un doublon apparaît, puis seule la détection voisine reste : elle doit rester sur la cible
    run(tr, [[(a, 0.7), (a + [3, 0, 3, 0], 0.4)]])
    res = run(tr, [[(a + [3, 0, 3, 0], 0.7)]] * 3)
    assert all(d.target_idx == 0 and d.target_track_id == tid for d in res)


def test_category_confirms_fast_on_clear_detections():
    tr = TargetTracker(load_config(), TH, category=True)
    res = run(tr, [[(SMALL, 0.7)]] * 3)
    assert [d.target_idx for d in res] == [-1, 0, 0]  # confirmée dès la 2e image


def test_category_ignores_persistent_weak_detections():
    """Dessin de bouteille sur une affiche (confiance 0,1-0,27) : jamais la cible."""
    tr = TargetTracker(load_config(), TH, category=True)
    res = run(tr, [[(SMALL, 0.25 + 0.02 * ((-1) ** k))] for k in range(60)])
    assert all(d.target_idx < 0 for d in res)


def test_category_isolated_spike_does_not_confirm():
    tr = TargetTracker(load_config(), TH, category=True)
    seq = [[(SMALL, 0.8)]] + [[]] * 3 + [[(SMALL, 0.15)]] * 5
    assert all(d.target_idx < 0 for d in run(tr, seq))


def test_category_keeps_target_through_weak_frames():
    """Gourde nette puis confiance qui tombe (0,25 sur la table) : la cible reste attribuée."""
    tr = TargetTracker(load_config(), TH, category=True)
    res = run(tr, [[(SMALL, 0.7)]] * 4 + [[(SMALL, 0.25)]] * 8)
    assert all(d.target_idx == 0 for d in res[2:])


@pytest.mark.parametrize(
    ("query", "photos", "mode"),
    [
        ("je cherche une gourde", True, "category"),
        ("une bouteille", True, "category"),
        ("où est ma gourde", True, "photos"),  # sa gourde, et on a ses photos : c'est elle
        ("où est ma gourde", False, "category"),  # pas de photo : n'importe quelle gourde
        ("trouve ma bouteille", True, "photos"),
    ],
)
def test_search_mode_from_phrase_and_photos(tmp_path, query, photos, mode):
    from visionaid.perception.target import load_config_for_target

    if photos:
        (tmp_path / "gourde_1.jpg").write_bytes(b"jpg")
    cfg = load_config_for_target(query, overrides={"paths.ref_dir": str(tmp_path)})
    assert cfg.target.name == "gourde"
    assert cfg.target.mode == mode
    assert cfg.reid.text_only is (mode == "category")


def test_explicit_override_wins(tmp_path):
    from visionaid.perception.target import load_config_for_target

    cfg = load_config_for_target(
        "une gourde", overrides={"paths.ref_dir": str(tmp_path), "reid.text_only": False}
    )
    assert cfg.reid.text_only is False


def _photo_tracker():
    return TargetTracker(load_config(), 0.5754)  # seuil ReID calibré de la gourde


def run_det(tracker, seq):
    """items = (boîte, confiance du détecteur, score ReID)."""
    out = []
    for k, items in enumerate(seq):
        d = _dets([(b, c, "bottle") for b, c, _ in items], k)
        out.append(tracker.update(d, np.array([s for *_, s in items], np.float32)))
    return out


def test_photos_far_object_is_probable_before_reid_can_judge():
    """« Ma gourde » à 6 m : la ReID ne juge pas (0,40), la détection est nette → « probable »."""
    res = run_det(_photo_tracker(), [[(SMALL, 0.75, 0.40)]] * 4)
    assert [d.candidate_idx for d in res] == [-1, 0, 0, 0]
    assert all(d.target_idx < 0 for d in res)  # jamais « confirmée » sans la ReID


def test_photos_close_object_rejected_when_not_hers():
    """De près (≥ 80 px), la ReID dit non trois fois : ce n'est pas sa gourde, plus « probable »."""
    tr = _photo_tracker()
    run_det(tr, [[(SMALL, 0.75, 0.40)]] * 3)
    big = np.array([180, 250, 230, 380], float)
    res = run_det(tr, [[(big, 0.75, 0.40)]] * 3 + [[(SMALL, 0.75, 0.40)]] * 3)
    assert all(d.candidate_idx < 0 and d.target_idx < 0 for d in res)


def test_photos_close_object_confirmed_when_hers():
    tr = _photo_tracker()
    big = np.array([180, 250, 230, 380], float)
    res = run_det(tr, [[(SMALL, 0.75, 0.40)]] * 3 + [[(big, 0.75, 0.80)]] * 3)
    assert res[-1].target_idx == 0


def test_empty_detections_unchanged():
    d = Detections(0.0, 0, np.zeros((0, 4), np.float32), np.zeros(0, np.float32), [])
    assert merge_duplicates(d) is d


@pytest.mark.parametrize(
    ("query", "photos", "start"),
    [
        ("où est ma gourde", True, "Je cherche ta gourde."),
        ("où est ma gourde", False, "Je n'ai pas de photo de ta gourde, je cherche une gourde ou"),
        ("je cherche une bouteille", True, "Je cherche une gourde ou une bouteille."),
    ],
)
def test_start_phrase_says_what_is_searched(tmp_path, query, photos, start):
    from visionaid.guidance.narration import Narrator
    from visionaid.perception.target import load_config_for_target

    if photos:
        (tmp_path / "gourde_1.jpg").write_bytes(b"jpg")
    cfg = load_config_for_target(query, overrides={"paths.ref_dir": str(tmp_path)})
    assert Narrator(cfg).start_phrase().startswith(start)


@pytest.mark.parametrize(
    ("texts", "query", "mode_with_photos"),
    [
        (["je cherche ma gourde"], "ma gourde", "photos"),
        (["je cherche une gourde"], "la gourde", "category"),
        (["je cherche une bouteille"], "la gourde", "category"),
        (["où est la gourde", "où est ma gourde"], "ma gourde", "photos"),  # alternatives
        (["où sont mes clés"], "mes clés", "photos"),
    ],
)
def test_voice_command_keeps_possessive(tmp_path, texts, query, mode_with_photos):
    """À la voix, la demande transmise garde « ma » : le mode suit ce que la personne a dit."""
    from visionaid.perception.target import command_query, load_config_for_target, parse_command

    action, sheet = parse_command(texts)
    assert action == "search"
    q = command_query(texts, sheet)
    assert q == query
    for name in ("gourde_1.jpg", "cles_1.jpg"):
        (tmp_path / name).write_bytes(b"jpg")
    cfg = load_config_for_target(q, overrides={"paths.ref_dir": str(tmp_path)})
    assert cfg.target.name == sheet.name and cfg.target.mode == mode_with_photos


def test_table_sheet_uses_words_that_fire():
    """« table » seul ne sort jamais avec YOLOE : la fiche porte « dining table », « desk »…"""
    from visionaid.perception.target import load_config_for_target

    cfg = load_config_for_target("où est la table")
    assert cfg.target.name == "table"
    assert {"dining table", "coffee table", "desk"} <= set(cfg.detector.text_prompts)
    assert "table" not in load_config().landmarks.prompts


def test_target_removes_competing_furniture_from_the_pass():
    """Fauteuil cherché : « chair » et « sofa » sortent de la passe (ils captaient le fauteuil)."""
    from visionaid.perception.pipeline import PerceptionBlock
    from visionaid.perception.reid import TextOnlyReID
    from visionaid.perception.target import load_config_for_target

    class Det(StubDetector):
        prompts = []

        def set_prompts(self, p):
            self.prompts = list(p)
            return True

    cfg = load_config_for_target("où est le fauteuil")
    det = Det()
    blk = PerceptionBlock(cfg, detector=det, reid=TextOnlyReID(cfg))
    assert "armchair" in det.prompts
    assert "chair" not in det.prompts and "sofa" not in det.prompts
    assert "dining table" in det.prompts  # les autres meubles restent
    blk.clear_target(1)  # plus de cible : tous les meubles reviennent
    assert {"chair", "sofa", "armchair"} <= set(det.prompts)

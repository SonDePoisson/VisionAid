# Analyse de la détection de la gourde — essais en direct du 22/11

*Branche `main`, commit 01af1e1 (mode démo). Analyse du 23/11.*

## Sources

- Vidéos d'écran `POV.mov`, `MONDE3D.mov` et `Costmap.mov` : visualiseur Rerun pendant la session **`20261122-105341_gourde_demo2`** (même départ, 437 images, ~43 s). Le décalage avec le temps de la session est d'environ 1 à 2 s.
- Rejeu image par image de 8 sessions réelles (`gourde_piece`, `gourde_son_live2`, `live4` à `live7`, `gourde_demo1`, `gourde_demo2`), avec le détecteur, la ReID et le suivi de production. Pour chaque détection, on a enregistré la confiance YOLOE, la taille de la boîte, le score d'embedding DINOv2, la part couleur et le score combiné, avec l'état du suivi en mode normal et en mode démo.
- « Gourde vue » : une détection avec une confiance ≥ 0,10 et une proportion orange+gris ≥ 0,3. Sur `demo2`, les vignettes vérifiées correspondent toutes à la gourde.

## Ce que montrent les vidéos (demo2)

| Temps | Ce qu'on voit | Ce que fait le système |
|---|---|---|
| 8-20 s | Gourde sur la table du fond, à ~6-8 m | YOLOE la détecte en continu (confiance 0,6-0,85), mais l'étiquette reste grise « bottle » : jamais reconnue |
| 10-20 s (mode démo) | idem | Reconnue, mais elle clignote : perdue 10,8-11,6 s, 15,1-16,0 s, 16,2-17,0 s… |
| 20-25 s | Caméra vers les canapés | Rien (normal) |
| 25-28 s | Gourde à ~4-5 m | Toujours « bottle » en mode normal ; candidate seulement à 28,3 s |
| 29-31 s | Affiches | **Fausses détections** sur un dessin de personnage (« bottle », confiance 0,1-0,27). La couleur les écarte en mode normal |
| 32,9 s | Gourde à ~2 m, nette, sur la table | **Première confirmation**, 24 s après la première détection. La confiance YOLOE tombe pourtant à 0,13-0,41 : le mode démo (seuil 0,35) la perd ici |
| 34-38 s | La caméra passe à côté de la table | Gourde hors champ |
| 39-41 s | Gourde en main | Reconnue (score 0,75-0,82) |
| 42-45 s | Gourde vue de dessus (bouchon) | Confiance très basse, reconnaissance intermittente |

Côté monde 3D : la gourde lointaine est un nuage de points très dispersé (profondeur monoculaire sur un objet fin à 6-8 m). Une même table haute apparaît en plusieurs boîtes « bureau » / « table basse ». Le chemin vert disparaît dans la dernière partie. Ces trois points sont seulement observés dans la vidéo, sans mesure.

## Chiffres sur les 8 sessions

| Session | Gourde vue | Candidate | Confirmée | Mode démo | Images « vue » reconnues (ReID / démo) |
|---|---|---|---|---|---|
| gourde_piece | 8,4 s | 9,4 s | 20,0 s | 9,2 s | 72 % / 58 % |
| live2 | 2,5 s | 14,0 s | 24,5 s | 0,2 s* | 20 % / 51 % |
| live4 | 14,4 s | 40,0 s | 55,1 s | 27,3 s | 69 % / 64 % |
| live5 | 12,1 s | 27,2 s | 29,4 s | 17,3 s | 50 % / 39 % |
| live6 | 12,0 s | 23,4 s | 38,6 s | 12,1 s | 44 % / 66 % |
| live7 | 12,2 s | 17,5 s | 39,9 s | 13,2 s | 40 % / 62 % |
| demo1 | 10,6 s | 29,4 s | 31,0 s | 11,4 s | 16 % / 63 % |
| demo2 | 8,4 s | 28,3 s | 32,9 s | 10,1 s | 16 % / 57 % |

\* live2 : en mode démo, le thermos noir est pris pour la cible sur 105 images. Le mode démo n'est pas utilisable avec une autre bouteille dans la pièce.

**Délai entre « vue » et « confirmée » : 12 à 41 s.** Le détecteur n'est pas le problème : il trouve la gourde tôt.

### Le score ReID dépend de la taille de la gourde à l'image

Toutes les détections « gourde vue », regroupées par hauteur de boîte (image de 640 px de haut) :

| Hauteur | n | Confiance YOLOE | Embedding | Couleur | Score combiné | ≥ seuil 0,575 | ≥ « probable » 0,49 |
|---|---|---|---|---|---|---|---|
| < 40 px (> ~4 m) | 1038 | **0,69** | **0,34** | 0,67 | 0,46 | **4 %** | 32 % |
| 40-80 px | 507 | 0,57 | 0,45 | 0,84 | 0,58 | 54 % | 83 % |
| 80-160 px | 272 | 0,53 | 0,74 | 0,81 | 0,77 | 77 % | 84 % |
| > 160 px | 329 | 0,56 | 0,76 | 0,76 | 0,74 | 97 % | 98 % |

La moitié des observations de la gourde font moins de 40 px de haut, et la ReID n'en accepte que 4 %.

## Points bloquants, par ordre d'impact

### 1. La ReID ne sait pas reconnaître la gourde de loin (bloquant n° 1)

- En dessous de ~40 px, le crop (≈ 28 × 10 px, flou de bougé) est agrandi à 224 px pour DINOv2. Sa similarité avec la galerie reste vers 0,34 pour la gourde.
- La galerie ne contient que **2 photos de référence**, prises de près à la maison. Les augmentations ne simulent ni la petite taille ni le flou.
- Le seuil (0,575) a été calibré sur la vidéo `appart.mp4`, pas sur ces conditions (grand hall, lumière forte, objet lointain).
- La part couleur souffre aussi (0,67 au lieu de 0,8) : de loin, le flou mélange l'orange et le gris.
- Effet : c'est la cause n° 1 de non-reconnaissance dans 4 sessions sur 8 (live6, live7, demo1, demo2) (par exemple 125 images sur 175 ratées pour `demo2`).

### 2. Le suivi se fragmente et perd la cible (bloquant n° 2, qui touche aussi le mode démo)

C'est la cause de **~70 % des images ratées en mode démo**, alors que la détection est bonne.

- **Une nouvelle piste à chaque image pour un petit objet** : l'association exige une IoU ≥ 0,3 ou un écart de centres < 0,5 × la diagonale de la boîte. Pour une boîte de 28 × 10 px, cela fait ~15 px. À 10 img/s, en marchant téléphone en main, la gourde bouge davantage d'une image à l'autre. Sur `demo2`, entre 9,4 et 9,9 s, 6 images donnent 6 pistes différentes. Chacune repart de zéro (3 images pour confirmer, 5 pour « probable »).
- **Doublons de boîtes** : la suppression des doublons (NMS) se fait classe par classe. (Correction : 310 paires de doublons sur 314 ont la même étiquette « bottle » ; l'explication par les prompts multiples était fausse.) Quand plusieurs boîtes sont présentes, il y a un doublon dans 16 cas sur 16 pour `demo2`, et entre 25 % et 95 % des cas selon la session.
- **Vol de la détection** : une piste doublon récupère la détection de la gourde. La cible confirmée devient « non vue » pendant 10 images (`lost_frames`) avant le changement de piste. Sur `demo2`, à 15,1 s, la piste 20 (née d'un doublon à 14,6 s) prend la détection et la cible 19 reste aveugle pendant ~1 s.
- Le gyroscope est disponible, mais il ne sert pas à prédire le déplacement des boîtes quand la caméra tourne.

### 3. La confiance YOLOE n'est pas stable avec la distance

- De loin, sur fond uni, elle est élevée (0,69) ; à mi-distance, sur la table, devant les grilles, elle descend à 0,13-0,41 (`demo2`, 32-34 s). De dessus (bouchon), elle est très basse.
- Le seuil du mode démo (`textonly_conf` 0,35) rate ces moments : 10 à 53 images par session.

### 4. Les règles de confirmation sont fragiles

Il faut 3 images d'affilée au-dessus du seuil pour confirmer, et 5 au-dessus du seuil « probable ». Ces compteurs repartent de zéro à chaque changement de piste (point 2) et à chaque image manquée. Ce sont des seuils durs sur une mesure bruitée, sans accumulation de preuves dans le temps.

### 5. Fausses détections

- Les dessins de bouteilles ou de personnages sur les affiches et la vaisselle donnent des détections faibles (0,1-0,3). La couleur les écarte en mode ReID, ce qui marche : 0 à 3 images « cible sans orange » par session.
- En mode démo, il n'y a aucun garde-fou : thermos de live2 (105 images), et 5 à 10 images sur live4, 5 et 7.

### 6. En aval (observé dans les vidéos, non mesuré ici)

- La position 3D de la gourde lointaine est très dispersée.
- Les meubles sont dupliqués ou mal nommés : les tables hautes rondes deviennent « bureau » ou « table basse ».
- Le chemin disparaît en fin de session `demo2`.

## Pistes de correction, de la moins chère à la plus chère

1. **Suivi** (gain attendu : la plupart des pertes du mode démo, et une confirmation plus rapide)
   - NMS **toutes classes confondues** entre les prompts de la cible (une seule boîte par objet).
   - Porte d'association avec un minimum absolu en pixels (par exemple 40 px) au lieu de 0,5 × la diagonale seule.
   - Prédiction de la boîte compensée par la rotation du gyroscope (homographie de rotation pure, IMU déjà synchronisée).
   - Garder l'identité de la cible quand une piste qui la chevauche récupère sa détection (fusion des pistes).
2. **ReID adaptée à la distance**
   - Galerie augmentée en basse résolution : réduction à 20-50 px, flou de bougé, puis agrandissement. Les embeddings de la galerie ressembleront alors aux crops lointains.
   - Photos de référence de la gourde dans le hall, de loin. Les sessions existantes en fournissent des centaines (vignettes déjà extraites).
   - Seuil fonction de la taille, ou décision **par accumulation** sur la piste : somme des preuves (confiance YOLOE, proportion orange/gris, embedding pondéré selon la taille) au lieu de N images d'affilée. De loin, on s'appuie sur la détection et la couleur ; de près, l'embedding confirme ou corrige.
   - Recalibrer le seuil sur ces 8 sessions (positifs et négatifs réels du hall).
3. **Résolution** : le téléphone envoie du 480 × 640. Un crop pleine résolution autour de la détection (demandé au téléphone, ou une image sur N en haute définition) donnerait à la ReID un crop exploitable de loin.
4. **Mode démo** : abaisser `textonly_conf` (~0,2) une fois le suivi corrigé, et exiger la couleur quand une fiche en a une, pour ne plus prendre le thermos.

## Correctif 1 appliqué (23/11) : objet reconnu par sa catégorie, suivi robuste

**Objectif retenu** : reconnaître *une* gourde (n'importe laquelle), pas *cette* gourde, le plus vite et le plus justement possible. Détail des choix dans `DECISIONS.md` (phase 31).

- Une seule boîte par objet.
- Porte d'association d'au moins 40 px, et priorité aux pistes établies.
- Mode catégorie : la décision cumule les preuves de détection dans le temps (intégrateur à fuite) au lieu de « N images d'affilée au-dessus d'un seuil ».
- La gourde passe en mode catégorie par défaut ; `--photos` garde la reconnaissance de l'objet personnel.

Mesure sur 11 sessions (`uv run python -m visionaid.apps.diag_detection --all`) :

| Session | Vue | Reconnue avant (démo) | Reconnue après | Rappel avant → après |
|---|---|---|---|---|
| gourde_piece | 8,4 s | 9,2 s | 8,7 s | 55 → 87 % |
| gourde_direct2 | 15,2 s | 16,5 s | 16,0 s | 66 → 80 % |
| son_live | 7,1 s | 14,5 s | 8,4 s | 57 → 78 % |
| son_live2 | 2,5 s | 2,5 s | 5,2 s | 41 → 55 % |
| son_live3 | 0,9 s | 17,8 s | 0,9 s | 42 → 68 % |
| son_live4 | 14,4 s | 27,3 s | 27,3 s | 63 → 86 % |
| son_live5 | 12,1 s | 17,3 s | 16,2 s | 37 → 81 % |
| son_live6 | 12,0 s | 12,1 s | 12,0 s | 65 → 94 % |
| son_live7 | 12,2 s | 13,2 s | 12,9 s | 61 → 85 % |
| demo1 | 9,7 s | 11,4 s | 10,6 s | 63 → 94 % |
| demo2 | 8,4 s | 10,1 s | 8,5 s | 56 → 79 % |
| **médiane** | | délai 1,7 s | **délai 0,7 s** | **57 → 81 %** |

Par rapport à la reconnaissance par photos d'avant (délai médian 11,5 s, rappel 48 %), la gourde est reconnue en moins d'une seconde après sa première détection dans 7 sessions sur 11 (mode catégorie). Les changements de piste passent de 110 à 43.

Cas restants :
- **live4** : 13 s entre « vue » et « reconnue ». La première détection orange est faible et isolée ; la gourde n'est nettement détectée qu'à partir de 27 s. Ce n'est plus un problème de suivi.
- **Autres bouteilles** : à la maison (live2, live3), les bouteilles de vin, d'eau en verre et le thermos sont pris pour « une gourde ». YOLOE ne distingue pas les sous-catégories par le texte : testés sur les mêmes images, « wine bottle », « glass bottle » et « thermos » ne se déclenchent presque jamais. **Prochaine étape** : une vérification visuelle de la catégorie sur chaque piste (CLIP zéro-shot « gourde / bouteille de vin / bouteille en verre… »), faite une fois par piste et non à chaque image.
- La vérité terrain (couleur orange + gris) ne reconnaît pas la gourde vue de dessus : quelques images comptées « fausses » en live4 et live7 sont en fait justes.

## Correctif 2 appliqué (24/11) : « une gourde » ou « ma gourde »

La phrase choisit le mode (détail dans `DECISIONS.md`, phase 32) :
- « je cherche **une** gourde », « une bouteille » : n'importe quelle gourde ou bouteille (mode catégorie) ;
- « où est **ma** gourde » : sa gourde s'il y a des photos dans `data/ref`, sinon n'importe laquelle, et la voix le dit.

En mode photos, un objet trop petit pour la ReID (< 80 px) devient « probable » dès sa détection ; la ReID confirme ou écarte quand il grandit.

| Mode | Délai vue → reconnue | Rappel | Images sur un autre objet |
|---|---|---|---|
| « ma gourde », probable ou confirmée, avant | 11,5 s | 48 % | 8 |
| « ma gourde », probable ou confirmée, après | 1,2 s | 87 % | 12 |
| « ma gourde », confirmée seule, avant → après | 21,3 → 21,3 s | 36 → 46 % | |
| « une gourde » | 0,7 s | 81 % | 287 |

La confirmation par photos n'est pas plus rapide. La vérité terrain dépend du même détecteur et de la même couleur que le filtre (voir DECISIONS, phase 32).

## Reproduire

```bash
uv run python -m visionaid.apps.diag_detection --all --out outputs/diag_detection
```

Mesures conservées dans `outputs/` (non versionné) : `diag_det_avant_reid`, `diag_det_avant_demo`, `diag_det_apres_reid`, `diag_det_apres_cat`.

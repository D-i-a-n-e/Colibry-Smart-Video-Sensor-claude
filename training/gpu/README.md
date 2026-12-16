# Entraînement sur GPU, comparaison d'architectures et flux Aidge

Ce dossier entraîne le détecteur de personnes sur une machine avec un GPU NVIDIA,
compare plusieurs architectures compatibles ColibryNPU (précision contre énergie)
et applique au modèle choisi le flot de conception Aidge demandé par le sujet :
**modèle FP32 → quantification 8 bits per-tensor → export pour ColibryNPU**, avec la
mesure des performances après chaque étape. Le flot est celui de l'exemple ASYGN
BikeCounter (`aidge_export_colibry/examples/30_bike_vision`).

Le modèle produit garde le contrat du firmware : entrée 160 × 120 en niveaux de gris,
sortie grille 40 × 30 × 5. Il se met sur la carte comme le modèle actuel, sans
modifier le code C.

## Ce qui change par rapport au modèle actuel (`edgeguard_v2`)

| | Modèle actuel | Ici |
|---|---|---|
| Données | 3 000 images COCO avec personnes + 1 000 sans | toutes les images COCO éligibles : environ 31 000 + 10 000 sans (`--full`) |
| Entraînement | Keras, CPU, 60 époques, sans BatchNorm | PyTorch sur GPU, 150 époques, BatchNorm (repliée dans les convolutions à l'export), AdamW, moyenne exponentielle des poids, précision mixte |
| Augmentation | retournement, contraste, zoom arrière, mosaïque | idem + zoom avant, flou, basse résolution, vignettage, bruit (rapproche les photos COCO de la caméra) |
| Architecture | une seule (16 k paramètres) | 8 architectures comparées, du plus sobre (34 µJ par image) à la référence BikeCounter (522 µJ) |
| Choix du seuil | fixé à 0,5 | celui qui maximise le F1 sur COCO val |
| Quantification | TFLite uint8 per-tensor | **Aidge** (méthode du sujet) et TFLite uint8 per-tensor, sur les mêmes 300 images de calibration |

## Architectures comparées

Toutes n'utilisent que des opérateurs du NNPA (convolution standard, pointwise et
depthwise, BatchNorm repliée, ReLU, Add). Le coût est celui que donne le compilateur
officiel `nnpa-compiler` 0.2.1 (`nnpa_cost.py`, fichier
[`results/arch_costs.json`](../../results/arch_costs.json)) ; il ne dépend que de
l'architecture, pas de l'entraînement. Avec l'architecture BikeCounter, le compilateur
redonne exactement le journal cité par le sujet (9 641 484 cycles, 521,6 µJ).

| Nom | Description | Paramètres | M MAC | µJ / image | NNPA à 10 / 15 images/s | Durée NNPA (200 MHz) |
|---|---|---|---|---|---|---|
| `eg_xs` | EdgeGuard allégé : 8 → 24 canaux, 6 blocs | 7 845 | 9,3 | 33,6 | 0,34 / 0,50 mW | 3,1 ms |
| `eg_v2` | modèle actuel : 32 canaux, 8 blocs résiduels depthwise 5×5 | 16 133 | 19,2 | 68,7 | 0,69 / 1,03 mW | 6,4 ms |
| `eg_s` | 32 puis 48 canaux, 4 + 6 blocs | 31 845 | 37,6 | 133,1 | 1,33 / 2,00 mW | 12,3 ms |
| `eg_m` | 48 puis 64 canaux, 4 + 6 blocs | 53 941 | 63,7 | 223,5 | 2,24 / 3,35 mW | 20,7 ms |
| `ir_s` | blocs « inverted residual » (MobileNetV2, expansion 3), 24 puis 32 canaux | 61 805 | 72,6 | 251,0 | 2,51 / 3,77 mW | 23,2 ms |
| `eg_l` | 64 puis 96 canaux + tête BikeCounter | 109 637 | 129,9 | 451,0 | 4,51 / 6,77 mW | 41,7 ms |
| `ir_m` | inverted residual, 32 puis 48 canaux | 117 797 | 138,9 | 477,5 | 4,78 / 7,16 mW | 44,1 ms |
| `bike` | BikeCounter d'ASYGN (16 → 128 canaux, sans blocs résiduels) | 127 381 | 152,9 | 521,6 | 5,22 / 7,82 mW | 48,2 ms |

Toutes tiennent dans la mémoire du NNPA (configuration de 9 à 130 ko pour 640 ko).
Les paires à coût voisin permettent de comparer les familles à budget égal : `eg_m`
contre `ir_s`, et `eg_l` contre `ir_m` contre `bike`.

Le sujet note la consommation du **système entier** (Or < 5 mW, Légendaire < 2 mW) et
le débit d'images (Or > 10 images/s, Légendaire > 15). Le NNPA n'est qu'une partie de
la consommation (caméra, RISC-V, Bluetooth en plus) : au-delà d'environ 200 µJ par
image, il prend déjà 2 mW à 10 images/s. Le script de comparaison choisit donc le
meilleur modèle **sous un budget d'énergie** (`--budget-uj`, 200 µJ par défaut) ;
ajuste ce budget avec ta mesure de consommation au Power Profiler Kit.

## 0. Machine GPU

- Linux (ou Windows avec WSL2), un GPU NVIDIA avec un pilote récent (la roue PyPI de
  PyTorch contient CUDA : rien d'autre à installer), 16 Go de RAM, 25 Go de disque.
- [uv](https://docs.astral.sh/uv/) et git.
- L'augmentation des données se fait sur le processeur : plus il a de cœurs, plus
  l'entraînement est rapide (`--workers`, 8 par défaut).

## 1. Installation

```bash
git clone https://github.com/D-i-a-n-e/colibry-smart-video-sensor.git
```

```bash
cd colibry-smart-video-sensor
```

Environnement GPU + Aidge (`.venv-gpu`) :

```bash
uv venv --python 3.12 .venv-gpu
```

```bash
uv pip install --python .venv-gpu -r training/gpu/requirements.txt
```

Vérifier que PyTorch voit le GPU (doit afficher `True` et le nom de la carte) :

```bash
.venv-gpu/bin/python -c "import torch; print(torch.cuda.is_available(), torch.cuda.get_device_name())"
```

Environnement du dépôt (`.venv`, TensorFlow + `nnpa-compiler`), pour l'étape 6 :

```bash
uv venv --python 3.12
```

```bash
uv pip install -r requirements.txt
```

**Export Aidge vers ColibryNPU** : le paquet `aidge_export_colibry` n'est pas sur PyPI.
Installe-le dans `.venv-gpu` depuis le dépôt GitLab d'ASYGN
(`gitlab.eclipse.org/eclipse/aidge/aidge_export_colibry`, accès donné par ASYGN), en
suivant leurs instructions. Depuis un clone de ce dépôt, par exemple :

```bash
uv pip install --python .venv-gpu -e ../aidge_export_colibry
```

Sans lui, tout le reste fonctionne (entraînement, quantification Aidge, mesures) ;
seule l'écriture du `.nnpa` par Aidge est sautée. La route TFLite (étape 6) produit
de toute façon un `.nnpa` pour la carte.

### DGX Spark (NVIDIA, arm64) ou autre machine ARM

Aidge n'est publié que pour x86_64 et Windows : sur une machine arm64, on y fait
**l'entraînement seulement** (étapes 2 à 4, avec `SKIP_AIDGE=1`). Les étapes 5 et 6
(Aidge, TFLite, `nnpa-compiler`) se font ensuite sur un PC x86_64, après y avoir
recopié les dossiers `runs/<arch>/`. Le PyTorch de PyPI pour arm64 n'a pas CUDA :
on prend celui de l'index PyTorch (CUDA 13, qui gère le GPU du Spark).

```bash
curl -LsSf https://astral.sh/uv/install.sh | sh
```

(rouvrir le terminal, ou `source ~/.local/bin/env`, pour avoir la commande `uv`)

```bash
uv venv --python 3.12 .venv-gpu
```

```bash
uv pip install --python .venv-gpu torch --index-url https://download.pytorch.org/whl/cu130
```

```bash
uv pip install --python .venv-gpu -r training/gpu/requirements-train.txt
```

```bash
.venv-gpu/bin/python -c "import torch; print(torch.__version__, torch.cuda.is_available(), torch.cuda.get_device_name())"
```

La dernière commande doit afficher `True` et le nom du GPU. Sinon, solution de
secours recommandée par NVIDIA pour le Spark : le conteneur PyTorch NGC (PyTorch +
CUDA déjà prêts), dans lequel on installe seulement `requirements-train.txt`.

Puis, aux étapes 2 à 4, `--workers 16` (le Spark a 20 cœurs) et pour la comparaison :

```bash
SKIP_AIDGE=1 WORKERS=16 PY=.venv-gpu/bin/python training/gpu/sweep.sh
```

## 2. Données : COCO complet en 160 × 120

Télécharge les annotations COCO 2017 (250 Mo) puis environ 42 000 images, une par une,
recadrées en 4:3, réduites en 160 × 120 et passées en niveaux de gris (même règles que
le jeu actuel : 1 à 6 personnes, pas de foule, pas de personne trop petite ou coupée).
Compter de 30 minutes à 2 heures selon la connexion ; le script reprend où il s'est
arrêté si on le relance.

```bash
.venv-gpu/bin/python training/build_coco_160x120.py --full --out ~/edgeguard_data/full
```

Résultat : `~/edgeguard_data/full/processed/{images,labels}/{train,val}/`. Au premier
entraînement, les images sont aussi mises en cache (`.cache_*.npz` dans ce dossier)
pour que les suivants démarrent en quelques secondes.

## 3. Entraîner un modèle

```bash
.venv-gpu/bin/python training/gpu/train.py --arch eg_s
```

Options utiles : `--epochs 150` (défaut), `--batch 256`, `--workers 8`,
`--data <dossier processed>` (plusieurs dossiers possibles), `--resume` pour reprendre
après une interruption, `--out runs/<nom>`.

Le script affiche à chaque époque la perte et, toutes les 5 époques, le F1 sur COCO
val (post-traitement du firmware, plusieurs seuils). Il garde la meilleure époque.
À la fin, il donne les résultats sur COCO val et, **pour information seulement**, sur
le jeu de test du dépôt (`dataset/`, 111 images jamais utilisées pour entraîner ni
choisir). Il écrit dans `runs/<arch>/` :

| Fichier | Contenu |
|---|---|
| `best.pt`, `last.pt` | poids (meilleure époque, dernière époque pour `--resume`) |
| `log.csv` | perte et F1 par époque (courbes du rapport) |
| `metrics.json` | résultats COCO val et test à chaque seuil, seuil choisi |
| `<arch>.onnx` | réseau BatchNorm repliée : Conv, Relu, Add seulement (à ouvrir dans [Netron](https://netron.app) pour le graphe du rapport) |
| `<arch>_deploy.npz` | poids repliés pour l'étape 6 |
| `calib.npz` | les 300 images de calibration (communes à Aidge et TFLite) |

Durée : de l'ordre de 30 minutes à 2 heures par architecture selon le GPU et le
processeur.

## 4. Comparer les architectures

Toutes, à la suite, sur un GPU (ou réparties sur plusieurs avec `GPUS="0 1"`) :

```bash
PY=.venv-gpu/bin/python training/gpu/sweep.sh
```

Seulement certaines :

```bash
PY=.venv-gpu/bin/python training/gpu/sweep.sh eg_v2 eg_s eg_m ir_s
```

Pour chaque architecture : entraînement (étape 3) puis flux Aidge (étape 5) ; à la fin,
le tableau de comparaison. Journaux : `runs/<arch>/train.out` et `aidge.out`.

Le tableau se refait à tout moment (`--budget-uj` pour changer le budget d'énergie) :

```bash
.venv-gpu/bin/python training/gpu/compare_archs.py --budget-uj 200
```

Il écrit `results/compare_archs.md` (à recopier dans le rapport) et `.json` : pour
chaque architecture, paramètres, calcul, énergie et puissance du NNPA, F1 COCO val,
F1 et comptage sur le jeu de test, F1 après quantification Aidge et TFLite, et si
elle est sur le **front de Pareto** (aucune autre n'est à la fois moins coûteuse et
plus précise). Le modèle recommandé est le meilleur F1 COCO val sous le budget ; le
jeu de test n'intervient jamais dans le choix.

## 5. Flux Aidge (méthode du sujet)

```bash
.venv-gpu/bin/python training/gpu/aidge_flow.py runs/eg_s
```

Mêmes étapes et mêmes réglages que le notebook BikeCounter :

1. modèle PyTorch → graphe Aidge (`aidge_interop_torch.wrap`, `fuse_batchnorm`,
   `expand_metaops`) ;
2. inférence FP32 dans Aidge, comparée à PyTorch (écart attendu : ~0) ;
3. quantification post-entraînement : `auto_assign_node_precision` (activations et
   poids 8 bits, biais 32 bits) puis `quantize_network` (per-tensor, écrêtage MSE ;
   le notebook utilise MAX, qui fait perdre 0,08 de F1 à `eg_v2`),
   calibrée sur 80 images de `calib.npz` (5 lots de 16, comme le notebook) ;
4. inférence quantifiée (entrée int8, comme sur le NNPA) et mêmes métriques ;
5. export `aidge_export_colibry.export` (`.nnpa` + code C d'inférence), copié dans
   `runs/<arch>/aidge_export/`.

Il affiche le tableau « performance après chaque étape » (FP32 PyTorch, FP32 Aidge,
quantifié Aidge) sur le jeu de test et sur 500 images COCO val, et l'écrit dans
`runs/<arch>/aidge.json`. Variantes : `--clipping MAX` (celui du notebook) ou
`--clipping KL`, `--calib-batches 19` (toutes les images de calibration). Sans le
dossier COCO (sur un PC qui n'a pas servi à l'entraînement), seul le jeu de test est
évalué ; `--coco-val -1` saute COCO volontairement.

Remarque : avec Aidge 0.10.1, la BatchNorm d'un modèle PyTorch importé tel quel est
mal reprise (sorties fausses) ; le script donne donc à Aidge le modèle dont la
BatchNorm est déjà repliée dans les convolutions, ce qui est le même calcul. C'est
une piste de contribution à Aidge que le sujet encourage (issue sur leur GitLab).

## 6. Modèle uint8 pour la carte (route TFLite) et mise sur la carte

Dans l'environnement du dépôt (`.venv`, sur la machine GPU ou sur ton PC habituel
après avoir recopié le dossier `runs/<arch>/`) :

```bash
uv run python training/gpu/to_tflite.py runs/eg_s --compile
```

Le script reconstruit le réseau en Keras à partir des poids repliés et vérifie qu'il
calcule la même chose que PyTorch. Il le convertit ensuite en TFLite **uint8
asymétrique per-tensor** (la quantification demandée par le sujet), calibré sur les
mêmes 300 images, et le compile avec `nnpa-compiler`. Il mesure enfin les mêmes
métriques (`runs/<arch>/tflite.json`).

Le modèle prend directement les octets de la caméra : la normalisation
`x / 127,5 − 1` est portée par les paramètres de quantification de l'entrée
(échelle 2/255, zéro 127 ou 128).

Pour le mettre sur la carte, copier les deux fichiers dans `model/` :

```bash
cp runs/eg_s/eg_s_uint8.tflite runs/eg_s/eg_s_uint8.tflite.nnpa model/
```

Puis suivre le [README principal](../../README.md) en remplaçant
`edgeguard_v2_uint8` par le nom du nouveau modèle :

1. section 2 : `training/evaluate.py --model model/eg_s_uint8.tflite` (métriques
   avec le vrai code C du firmware) ;
2. section 3 : flasher le `.nnpa` ;
3. section 4 : `calibrate_ofmap_layout.py`, qui vérifie que la carte calcule la même
   chose que le PC et donne la disposition de la sortie, puis `gen_model_params.py`
   (écrit `firmware/model_params.h`) ;
4. mettre `EG_SCORE_THRESHOLD` (`firmware/app_config.h`) au seuil choisi
   (`chosen_threshold` dans `runs/<arch>/metrics.json`), recompiler et flasher le
   firmware.

## 7. Ce qu'il faut garder pour le rapport

- `results/compare_archs.md` : comparaison des architectures (précision, énergie,
  débit) et front de Pareto ;
- `runs/<arch>/aidge.json` et `tflite.json` : performance FP32 → quantifié → NNPA du
  modèle choisi (le tableau « validation des performances après export » du sujet) ;
- `runs/<arch>/log.csv` : courbes d'apprentissage ;
- `runs/<arch>/<arch>.onnx` dans Netron : graphe du réseau ;
- `results/arch_costs.json` : cycles, énergie et mémoire de chaque architecture.

`runs/` n'est pas versionné (poids lourds) : recopier dans `results/` ce qui doit
rester dans le dépôt.

## Fichiers

| Fichier | Rôle |
|---|---|
| `models.py` | architectures (liste de couches), version PyTorch, repli de la BatchNorm |
| `data.py` | chargement, augmentation, cibles sur la grille 40 × 30 |
| `loss.py` | perte (objectness avec zones ignorées et négatifs difficiles, GIoU) |
| `metrics.py` | métriques avec le post-traitement du firmware (copie Python vérifiée égale au code C) |
| `train.py` | entraînement GPU + rapport + export |
| `export.py` | ONNX, poids repliés, images de calibration |
| `nnpa_cost.py` | cycles, énergie, mémoire de chaque architecture (`nnpa-compiler`) |
| `aidge_flow.py` | flot Aidge : FP32 → PTQ → export ColibryNPU, performance à chaque étape |
| `to_tflite.py` | jumeau Keras → TFLite uint8 per-tensor → `.nnpa` (route du firmware) |
| `compare_archs.py` | tableau de comparaison, front de Pareto, choix sous budget d'énergie |
| `sweep.sh` | entraîne et compare plusieurs architectures, une file par GPU |

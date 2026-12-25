# EdgeGuard — Compteur d'entrées et de sorties de personnes sur ColibryNPU

[![Tests](https://github.com/D-i-a-n-e/Colibry-Smart-Video-Sensor/actions/workflows/tests.yml/badge.svg)](https://github.com/D-i-a-n-e/Colibry-Smart-Video-Sensor/actions/workflows/tests.yml)

[English](README.md) · **Français**

EdgeGuard est un capteur vidéo intelligent qui compte les personnes qui entrent
dans un passage et qui en sortent. Il fonctionne entièrement sur la carte
**ColibryNPU EvalboardTiny** d'ASYGN (caméra PAG7920LT, accélérateur neuronal
NNPA, cœur RISC-V, radio BLE nRF52832) : la carte détecte les personnes avec un
réseau de neurones exécuté sur le NNPA, les suit d'une image à l'autre, compte
celles qui franchissent une ligne virtuelle dans chaque sens et diffuse les
compteurs en Bluetooth Low Energy. Aucune image ne quitte la carte.

Projet réalisé dans le cadre de l'**AIDGE Challenge 2026, phase 2**.

```
Caméra PAG7920LT, 160×120 niveaux de gris
   │  CAMIF → ISP → mémoire du NNPA (DMA)
   ▼
NNPA  détecteur de personnes (16 k paramètres, 8 bits) 31,7 ms, 68,7 µJ / inférence
   │  grille 30×40×5 : présence, x, y, l, h
   ▼
RISC-V  seuil → NMS → filtre de fond → suivi → franchissement de ligne   5,7 ms
   │
   ├─ annonce BLE : entrées / sorties / personnes visibles  (nRF52832)
   └─ journal UART + LED USER (versions de mise au point)
```

## Principaux résultats

Configuration finale : modèle Aidge 8 bits, 15 img/s, 40 MHz, cœur à 0,8 V.

| Critère (sujet) | Résultat |
|---|---|
| **Performance** : comptage des entrées/sorties sur la carte, 100 clips annotés, 159 passages | exactitude du comptage **0,956**, F1 des passages **0,945** (IC 95 % 0,901–0,981 ; précision 0,967, rappel 0,925), 95 clips exacts sur 100 ([évaluation](docs/evaluation.md#live-results-on-the-board)) |
| **Cadence** : images acquises et traitées par seconde | **15,03 img/s** mesurées sur la carte pendant les 100 clips (firmware de mise au point), 0,09 % d'images ignorées ; 13,8 img/s mesurées dans la version basse consommation ([consommation](docs/power.md#final-frame-rate-15-fps)) |
| **Consommation** : puissance moyenne de la carte entière | **2,05–2,20 mW** à 15 img/s : courant batterie 0,555–0,595 mA sous 3,7 V ([consommation](docs/power.md#measured-battery-current-at-15-fps)) |

| Résultat complémentaire | Valeur |
|---|---|
| Détection, images de test du projet (111 images, 211 personnes, IoU ≥ 0,5) | F1 0,816 (précision 0,902, rappel 0,744), modèle déployé avec le post-traitement du firmware |
| Quantification | F1 de test : FP32 0,822, Aidge 8 bits 0,816, TFLite uint8 0,831 ; inférence sur la carte à 2 LSB près d'Aidge sur PC |
| Ressources NNPA (compilateur) | 130,2 ko sur 640 ko de mémoire (configuration 17,7 ko + pic d'activations 112,5 ko), 1,27 M cycles, 68,7 µJ par inférence |

![Précision en fonction de l'énergie des 8 architectures comparées](docs/figures/accuracy_vs_energy.png)

Détails : [modèle](docs/model.md) · [évaluation](docs/evaluation.md) ·
[consommation](docs/power.md) (documentation technique en anglais).

## Exigences du sujet

| Exigence | Réalisation | Référence |
|---|---|---|
| Entraînement FP32 | entraînement PyTorch sur COCO 2017 complet converti en 160×120 niveaux de gris (41 254 images, 150 époques), 8 architectures comparées ; modèles importés dans Aidge comme dans l'exemple BikeCounter d'ASYGN (FP32 Aidge = PyTorch à 1e-5 près) | [`training/gpu/`](training/gpu/README.md) |
| Quantification 8 bits avec Aidge et export | PTQ Aidge (8 bits par tenseur, écrêtage SIGMA5, première couche adaptée à l'entrée du NNPA `x − 128`) appliquée aux 8 architectures, journaux, métriques et graphes versionnés ; **bitstream déployé exporté avec `aidge_export_colibry` d'ASYGN** (ID de modèle `0x4934`) et vérifié sur la carte ; la route TFLite uint8 du même réseau est conservée comme contre-vérification | [`docs/model.md` §5](docs/model.md#5-quantization-and-export) |
| Précision proche du FP32 | F1 de test : FP32 0,822 / PTQ Aidge 0,816 / uint8 TFLite 0,831 ; clips : Aidge 0,867 / TFLite 0,877 | [`docs/model.md` §6](docs/model.md#6-fp32--quantized--nnpa-comparison) |
| Mémoire (poids + activations ≤ 640 ko), cycles, énergie par inférence | 130,2 ko (configuration 17,7 ko + activations 112,5 ko), 1 269 976 cycles, 68,7 µJ (compilateur) | [`docs/model.md` §7](docs/model.md#7-nnpa-resources-compiler-estimates) |
| Sorties du modèle : classe, score, boîte englobante | score de présence d'une personne + boîte par cellule de la grille, décodés sur le RISC-V | [`docs/model.md` §1](docs/model.md#1-model-contract) |
| Chaîne firmware : acquisition → inférence → post-traitement → BLE | caméra/ISP → NNPA → seuil, NMS, suivi, franchissement de ligne, comptage → annonce nRF52832 | [`docs/firmware.md`](docs/firmware.md) |
| Mise en veille du RISC-V entre les inférences | veille profonde entre les images, veille pendant l'inférence, BLE par rafales (une cadence adaptative a été essayée puis abandonnée au profit de 15 img/s fixes) | [`docs/firmware.md` §6](docs/firmware.md#6-low-power-levels-make--lpn), [`docs/power.md`](docs/power.md) |
| Jeu de données, graphe du réseau, séquencement | images fixes et clips filmés par la carte ; graphe ONNX ; machine à états par image | [`dataset/`](dataset/README.md), [`docs/model.md` §2](docs/model.md#2-network-graph-eg_v2-deployed-as-edgeguard_v3), [`docs/firmware.md` §2](docs/firmware.md#2-frame-sequencing) |

### Avancement de la feuille de route

| Étape | État |
|---|---|
| 1. Exemple du SDK fonctionnel | fait |
| 2. Flux d'images vers le PC, enrichissement du jeu de données | fait : visualisation en direct et enregistreur de clips (`tools/live_web.py`), 243 clips annotés filmés par la carte, un dossier par modèle et cadence |
| 3. Modèle déployé en flash | fait : bitstream Aidge `model/edgeguard_v3_aidge.nnpa` à `0x20000`, inférence sur la carte vérifiée par rapport à Aidge sur PC (auparavant : bitstream TFLite, identique au bit près) |
| 4. Post-traitement validé par UART / LED USER | fait : tests unitaires, tests de passage, évaluation sur clips |
| 5. Compteur BLE reçu sur le PC | fait : récepteur web avec historique des messages (`receiver/`) |
| 6. Mesure de consommation | courant batterie mesuré à 15 img/s : 0,555–0,595 mA sous 3,7 V = 2,05–2,20 mW ([`docs/power.md`](docs/power.md)) ; énergie de la seule inférence (trace PPK2) encore à isoler |

## Organisation du dépôt

| Chemin | Contenu |
|---|---|
| [`EdgeGuard.ipynb`](EdgeGuard.ipynb) | **notebook de démonstration**, dans l'ordre des étapes du sujet : jeu de données, entraînement, compression et export avec Aidge, conception du firmware, déploiement matériel (feuille de route de la phase 2), optimisation, résultats terrain, bilan |
| [`firmware/`](firmware) | firmware de la carte (C) : boucle principale, post-traitement, modèle de fond, configuration, versions basse consommation, tests unitaires sur PC |
| [`model/`](model/README.md) | modèle déployé (`.tflite` et `.nnpa` compilé), anciens modèles |
| [`training/`](training) | préparation des données, entraînement et export Keras, évaluation avec le code C du firmware, comparaison des formats, génération des paramètres du firmware |
| [`training/gpu/`](training/gpu/README.md) | entraînement GPU (PyTorch), comparaison d'architectures, flux Aidge, export TFLite/NNPA |
| [`dataset/`](dataset/README.md) | données de test : 111 images fixes annotées et 243 clips annotés filmés par la carte (un dossier par modèle et cadence) |
| [`tools/`](tools) | outils PC pour la carte : visualisation en direct et enregistrement de clips, annotation, rapports et rejeu des clips, vérification de l'inférence, commandes, journal UART, sauvegarde de la flash |
| [`receiver/`](receiver) | récepteur BLE : page web (`/` compteurs, `/history` tous les messages) et version terminal |
| [`results/`](results/README.md) | rapports d'évaluation, comparaison d'architectures, estimations du compilateur, résultats sur clips |
| [`docs/`](docs) | documentation technique |
| [`doc_challenge/`](doc_challenge/README.md) | documents du challenge (affiche, plaquette, présentation du sujet) |

## Démarrage rapide

Prérequis : carte ColibryNPU EvalboardTiny et sa sonde, SDK ColibryNPU d'ASYGN
et sa chaîne de compilation RISC-V, Linux, [uv](https://docs.astral.sh/uv/).
La procédure complète (règles udev, vérifications, dépannage) est décrite dans
[`docs/getting_started.md`](docs/getting_started.md).

```bash
git clone https://github.com/D-i-a-n-e/Colibry-Smart-Video-Sensor.git
cd Colibry-Smart-Video-Sensor
uv venv --python 3.12
uv pip install -r requirements.txt
```

**Notebook de démonstration.** [`EdgeGuard.ipynb`](EdgeGuard.ipynb) reproduit la
chaîne du modèle entraîné jusqu'aux résultats sur la carte (flux Aidge,
évaluation, résultats des clips) sans la carte, en quelques minutes sur CPU. Il faut Linux
x86_64 (ou Windows avec WSL 2 : Aidge n'a pas de paquets macOS), un compilateur C
et un accès à gitlab.eclipse.org :

```bash
uv venv --python 3.12 .venv-gpu
uv pip install --python .venv-gpu -r training/gpu/requirements-lock.txt
uv pip install --python .venv-gpu --no-deps git+https://gitlab.eclipse.org/eclipse/aidge/aidge_export_colibry.git@162a4c7ae5954ebfab02150c377f2e8160832e82
.venv-gpu/bin/jupyter lab EdgeGuard.ipynb
```

La dernière commande installe `aidge_export_colibry` d'ASYGN depuis le dépôt
GitLab d'Eclipse Aidge, au commit avec lequel le bitstream exporté est identique
au `model/edgeguard_v3_aidge.nnpa` déployé. L'introduction du notebook liste
tous les prérequis.

Tests sur PC et évaluation du modèle (sans la carte). Le modèle déployé est
celui d'Aidge et tourne dans l'environnement GPU ([`training/gpu/`](training/gpu/README.md)) ;
le modèle TFLite du même réseau tourne dans l'environnement principal :

```bash
make -C firmware test
.venv-gpu/bin/python training/evaluate.py
uv run python training/evaluate.py --model model/edgeguard_v3_uint8.tflite
```

Écrire le modèle en flash, puis compiler et lancer le compteur :

```bash
uv run make -C firmware nnpa bitstream=../model/edgeguard_v3_aidge.nnpa
make -C firmware all board=EVBTINY
uv run make -C firmware tosram
```

Laisser le champ de la caméra vide pendant 5 s après le démarrage
(apprentissage du fond). Ensuite :

```bash
uv run python tools/live_web.py                # visualisation sur http://127.0.0.1:8000
uv run python receiver/edgeguard_ble_web.py    # compteurs BLE sur http://127.0.0.1:8080
```

Firmware autonome basse consommation, lancé depuis la flash à chaque mise sous
tension :

```bash
make -C firmware clean
make -C firmware all board=EVBTINY lp=5
uv run make -C firmware toflash
```

## Documentation

| Document | Contenu |
|---|---|
| [`docs/getting_started.md`](docs/getting_started.md) | installation, programmation, vérification sur la carte, utilisation, enregistrement de clips, BLE, fonctionnement sur batterie, dépannage |
| [`docs/model.md`](docs/model.md) | contrat du modèle, graphe du réseau, données et procédure d'entraînement, quantification, comparaison FP32 → quantifié → NNPA, ressources du NNPA, étude d'architectures |
| [`docs/firmware.md`](docs/firmware.md) | chaîne de traitement, séquencement, règles de comptage, protocole BLE, modes, niveaux basse consommation, réglages |
| [`docs/evaluation.md`](docs/evaluation.md) | jeux de données, protocoles d'évaluation, résultats, comparaison de modèles sur les clips, analyse des fuites de données |
| [`docs/power.md`](docs/power.md) | versions basse consommation, temps mesurés, estimation de la consommation, procédure PPK2, autonomie |
| [`training/gpu/README.md`](training/gpu/README.md) | entraînement GPU, comparaison d'architectures et flux Aidge |

## Données et licences

- **Données du projet** (`dataset/`) : les 111 images fixes et les 243 clips de
  la carte ont été enregistrés et annotés par l'équipe ; toutes les personnes
  filmées ont donné leur accord pour la publication des enregistrements.
- **COCO** (entraînement, et les 300 images de calibration de
  `results/archs/*/calib.npz`) : images du [jeu COCO](https://cocodataset.org/),
  converties en 160 × 120 niveaux de gris. Les annotations sont sous licence
  [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/) ; les images gardent
  leurs licences Flickr ([conditions d'utilisation COCO](https://cocodataset.org/#termsofuse)).
- **Logiciels** : Aidge et `aidge_export_colibry` sont des projets Eclipse Aidge
  (EPL-2.0) ; le SDK ColibryNPU et `colibry-npu` appartiennent à ASYGN, sous leur
  propre licence, et ne sont pas inclus dans ce dépôt.

## Limites connues et pistes d'amélioration

- Des personnes très proches ou qui se masquent sont parfois comptées comme
  une seule (la plupart des erreurs sur images fixes sont des sous-comptages).
- Des personnes qui marchent de droite à gauche sont parfois détectées
  seulement après la ligne et ne sont alors pas comptées.
- Le modèle de fond apprend la scène au démarrage : le champ doit être vide
  pendant les 5 premières secondes (réapprentissage possible ensuite avec
  `tools/eg_cmd.py calib`).
- La consommation a été mesurée en courant batterie de la carte entière ;
  l'énergie d'une seule inférence (trace PPK2) reste à isoler.
- Baisse de la consommation totale : la cadence pourrait être réduite quand
  personne n'est dans le champ, puis remontée dès la première détection
  (cadence adaptative). Le firmware final garde 15 img/s en permanence pour
  que chaque passant soit vu dès sa première image dans le champ.
- Le modèle est entraîné uniquement sur COCO ; des images prises avec la
  caméra de la carte sur le lieu d'installation amélioreraient probablement
  encore le rappel.

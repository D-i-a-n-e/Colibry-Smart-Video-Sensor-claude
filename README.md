# Colibry Smart Video Sensor — comptage de personnes sur ColibryNPU

Projet réalisé dans le cadre du **Challenge AIDGE 2026 (CEA / Embedded France), sujet « Smart Video
Sensor »**, sur la carte **ASYGN Colibry Tiny Evalboard** (microcontrôleur RISC-V et accélérateur
neuronal NNPA).

Le projet compte les personnes présentes dans une image en niveaux de gris : un petit réseau de
neurones convolutif (CNN) est entraîné sur PC avec notre propre jeu de photos, compilé pour le NNPA,
puis exécuté sur la carte.

```text
.
├── README.md                    ce fichier
├── requirements.txt             dépendances Python (Python 3.12)
├── dataset/                     nos photos 160x120 en niveaux de gris (archives ZIP) + description
├── training/                    entraînement, export et préparation de la compilation (PC)
│   ├── train_own_count_cnn.py
│   ├── export_legacy_keras_for_colibry.py
│   └── make_calibration_npz.py
├── firmware/                    programmes C pour la carte (chargés en SRAM)
│   ├── led_blinker/             test minimal : clignotement de la LED
│   ├── camera_probe/            détection du capteur caméra
│   ├── batch_inference/         inférence NNPA sur des images du dataset embarquées
│   └── camera_live/             caméra → ISP → NNPA (en cours de mise au point)
├── tests/                       tests automatiques (modèle et dataset)
└── docs/
    ├── TESTING.md               procédure de test complète, pas à pas
    ├── MODEL_ARTIFACTS.md       tailles, empreintes SHA-256 et quantification des modèles
    └── hardware/                notes de mise au point caméra / ISP
```

## 1. Le modèle

| Élément | Valeur |
|---|---|
| Entrée | image 40 × 30 × 1 en niveaux de gris (image caméra 160 × 120 réduite 4×) |
| Couches entraînables | exactement deux : `Conv2D(4 filtres, 3×3, ReLU)` → `Flatten` → `Dense(4)` |
| Sortie | 4 classes : 1, 2, 3 ou 4 personnes visibles (19 244 paramètres) |
| Compilation NNPA | 19 392 octets, 8 426 cycles par inférence, ≈ 0,5 µJ estimé par le compilateur |

Le modèle classe l'image entière : il ne produit pas de boîtes englobantes et n'a pas de classe
« 0 personne ».

## 2. Prérequis

**Matériel** : Colibry Tiny Evalboard avec son module caméra (PAG7920LT), Colibry Probe et câble USB-C.
L'USB-C alimente les deux cartes : **ne jamais brancher de pile ou de batterie en même temps.**

**Logiciel** (Linux, testé sous Ubuntu) :

1. SDK ColibryNPU installé dans `~/colibryNPU_SDK`, et chaîne de compilation RISC-V
   (`gcc-riscv32-corev-elf`), tous deux fournis par ASYGN.
2. Règles udev de la Colibry Probe (manuel utilisateur, §3.3.2), puis
   `sudo udevadm control --reload && sudo udevadm trigger`. Le fichier
   `/etc/udev/rules.d/99-asygn.rules` doit contenir :
   ```text
   SUBSYSTEM=="usb", ENV{DEVTYPE}=="usb_device", ATTR{idVendor}=="0403", ATTR{idProduct}=="6043", MODE="0666"
   SUBSYSTEM=="tty", ATTRS{idVendor}=="0403", ATTRS{idProduct}=="6043", MODE="0666"
   ACTION=="add", SUBSYSTEM=="usb", ATTRS{idVendor}=="0403", ATTRS{idProduct}=="6043", RUN+="/sbin/modprobe ftdi_sio", RUN+="/bin/sh -c 'echo 0403 6043 > /sys/bus/usb-serial/drivers/ftdi_sio/new_id'"
   ```
3. Python **3.12** et les dépendances du projet :
   ```bash
   python3.12 -m venv ~/venvs/colibry
   source ~/venvs/colibry/bin/activate
   pip install -r requirements.txt
   ```
4. `picocom`, pour lire la console série de la carte.

Toutes les commandes Python se lancent **depuis la racine du dépôt**, avec l'environnement activé.

## 3. Entraîner et compiler le modèle (sur PC)

```bash
# 1. Vérifier le dataset et le modèle (rien n'est écrit)
python training/train_own_count_cnn.py --check-only

# 2. Entraîner → models/four_class_71plus111_group_split/
python training/train_own_count_cnn.py --epochs 40

# 3. Export au format Keras « legacy » (.h5) lu par le compilateur
python training/export_legacy_keras_for_colibry.py --output models/own_count_cnn_legacy.h5

# 4. Images de calibration pour la quantification
python training/make_calibration_npz.py --output models/calibration.npz

# 5. Quantification et compilation pour le NNPA → models/own_count_cnn_uint8.tflite.nnpa
cd models
nnpa-compiler own_count_cnn_legacy.h5 --apply_ptq --calibration-npz calibration.npz \
  --quant-output-dir . --quant-output-name own_count_cnn_uint8.tflite --verbose
cd ..
```

Points importants :

- La validation garde des **scènes entières** hors de l'entraînement, pour éviter que des images
  voisines d'une même scène se retrouvent des deux côtés. Les métriques et la matrice de
  confusion sont dans `models/four_class_71plus111_group_split/experiment_report.json`.
- Il faut compiler le `.h5` comme indiqué : le compilateur refuse le fichier `.tflite` écrit
  directement par l'entraînement (`The layer SHAPE is unsupported`).
- Le modèle quantifié par le compilateur a une entrée et une sortie **int8** (l'ancien modèle 3 classes
  était en uint8). Il faut vérifier que la carte et le PC donnent la même prédiction avant d'utiliser
  ce modèle sur la carte (voir `docs/TESTING.md`, étape 7).

## 4. Exécuter sur la carte

Brancher la carte, puis ouvrir la console série dans un second terminal :

```bash
picocom -b 115200 --imap lfcrlf /dev/ttyUSB2
```

Chaque firmware se compile et se charge **en mémoire SRAM** depuis son dossier :

```bash
make clean all board=EVBTINY tosram     # led_blinker et camera_probe ; voir ci-dessous pour les deux autres
```

Le chargement en SRAM n'écrit rien en Flash : on ne perd rien en débranchant la carte. **Ne pas
utiliser `make toflash` ni `make nnpa`** : la Flash (secteur `0x20000`) contient un ancien modèle et des
données d'origine dont nous gardons des sauvegardes. Si la carte ne répond plus, la remettre en
mode « Wait Start » : maintenir PWR_OFF (Probe), maintenir le bouton User (Evalboard), relâcher
PWR_OFF, puis relâcher User.

| Ordre | Firmware | Ce qu'il fait | Résultat attendu |
|---|---|---|---|
| 1 | `firmware/led_blinker` | Fait clignoter la LED utilisateur | LED rouge : 300 ms allumée, 300 ms éteinte |
| 2 | `firmware/camera_probe` | Alimente et détecte le capteur caméra | `CAMERA_DETECTION_RESULT: PAG7920LT`, `CAMERA_INITIALIZATION: SUCCESS` |
| 3 | `firmware/batch_inference` | Copie le modèle dans le NNPA, puis classe jusqu'à 16 images embarquées | Une ligne `RESULT,index,attendu,prédit,logits…` par image |
| 4 | `firmware/camera_live` | Caméra → ISP (réduction 160×120 vers 40×30) → NNPA | En cours : relevé des registres caméra/ISP (voir § 6) |

Pour `camera_live` : `make clean`, puis `make prepare-model NNPA_MODEL=/chemin/vers/modele.nnpa`, puis `make all board=EVBTINY tosram`.

Le firmware `batch_inference` nécessite le fichier `.nnpa` du modèle et l'archive du dataset :

```bash
cd firmware/batch_inference
make clean          # avant prepare-data : « clean » efface tout build/, y compris l'en-tête généré
make prepare-data PYTHON=$(which python) NNPA=/chemin/vers/modele.nnpa BATCH_START=0 BATCH_SIZE=16
make check-inputs NNPA=/chemin/vers/modele.nnpa
make all board=EVBTINY tosram
# après les 5 lots (BATCH_START = 0, 16, 32, 48, 64), UART enregistrée dans build/batch_0N_uart.log :
python summarize_batch_results.py build/batch_0*_uart.log --csv build/all_71_board_results.csv
```

Ce firmware et `camera_live` sont encore écrits pour l'**ancien modèle à 3 classes** : ils vérifient
la taille et l'empreinte SHA-256 de ce modèle et attendent 3 sorties (voir `docs/MODEL_ARTIFACTS.md`).
Pour les utiliser avec le modèle 4 classes, il faut mettre à jour ensemble l'empreinte attendue
(`generate_board_data.py`, `generate_nnpa_header.py`), le nombre de classes (`main.c`) et l'analyse
des résultats (`summarize_batch_results.py`).

Chaque dossier `firmware/*/` a un README détaillé (commandes exactes, messages UART attendus).

## 5. Résultats obtenus

Le test sur carte du 18/11/2026 a été fait avec le modèle à 3 classes, entraîné sur 71 images,
chargé en SRAM.

- Le modèle s'exécute sur le NNPA, et la carte donne la même classe que le modèle quantifié sur PC.
- Sur les 71 images, en 5 lots : **68/71 correctes (95,8 %)**. Les 3 erreurs sont des sous-comptages.

| Réel \ Prédit | 1 personne | 2 personnes | 3 personnes |
|---|---:|---:|---:|
| 1 personne (59) | 59 | 0 | 0 |
| 2 personnes (8) | 2 | 6 | 0 |
| 3 personnes (4) | 0 | 1 | 3 |

Ces images avaient servi au développement du modèle : ce résultat montre que la chaîne fonctionne,
ce n'est pas une mesure de précision sur des images nouvelles.

- La caméra PAG7920LT est détectée et initialisée. En mode vidéo, son compteur d'images avance
  à la cadence demandée, de 1 à 150 images/s.

## 6. Limites et travail restant

1. **Capture caméra** : la dernière capture a échoué (`ISP_SCALER_PSB_ERR=1`,
   `CAMIF_DATA_FIFO_OVERFLOW=1`, image invalide). Le suivi est dans `docs/hardware/`.
2. Intégrer le modèle 4 classes dans les firmwares, puis le valider sur la carte.
3. Collecter davantage de scènes indépendantes (2 à 4 personnes, scènes vides).
4. Pas encore réalisé : tracking, comptage au franchissement d'une ligne, envoi BLE, démarrage
   autonome depuis la Flash, mesure de consommation.

## 7. Tests

```bash
python -m unittest discover -s tests -v     # forme du modèle, contenu du dataset, séparation par scène
```

La procédure complète, du PC jusqu'à la carte, est dans [docs/TESTING.md](docs/TESTING.md).

## Données

Le dossier `dataset/` contient des photos de l'équipe, réduites en 160 × 120 niveaux de gris.
Sa description, la convention de nommage et les comptes par classe sont dans
[dataset/README.md](dataset/README.md).

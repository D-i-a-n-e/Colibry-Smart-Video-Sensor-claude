# Tester le projet pas à pas

Ordre conseillé : d'abord le **PC sans la carte** (parties 1 et 2), puis **la carte** (parties 3 à 7),
du plus simple au plus risqué. Chaque étape donne le résultat attendu : arrête-toi à la première
qui ne le donne pas.

Légende : ✅ vérifié sur une machine propre (Ubuntu, Python 3.12) le 2026-12-14 ·
🔌 nécessite la carte · ⚠️ point d'attention connu.

---

## 0. Sécurité matériel (à lire avant de brancher)

- La carte est alimentée **par le câble USB-C via la Colibry Probe**. Ne branche **jamais** une pile,
  une batterie ou une alimentation externe en même temps : deux sources simultanées peuvent
  endommager le matériel.
- Tous les firmwares sont chargés **en SRAM** (mémoire volatile). On n'écrit **jamais** la Flash :
  pas de `make toflash`, pas de `make nnpa`, pas de `colibry-flashtool.py` en écriture.
- Si la carte semble bloquée, la remettre en mode **« Wait Start »** :
  1. maintenir **PWR_OFF** sur la Colibry Probe ;
  2. maintenir le **User Button** de l'Evalboard ;
  3. relâcher PWR_OFF ;
  4. relâcher le User Button.

---

## 1. Installation (une seule fois)

Suivre la section « 2. Prérequis » du [README](../README.md) : SDK dans `~/colibryNPU_SDK`, chaîne
RISC-V, règles udev, environnement Python 3.12 avec `pip install -r requirements.txt`, `picocom`.

```bash
nnpa-compiler --help | head -3      # doit afficher : Colibry NPU compiler version: 0.2.1
```

⚠️ Les erreurs PyFtdi `The device has no langid` ou `No FTDI SPI device found` viennent en
général des **règles udev manquantes**, ou d'une machine virtuelle qui ne transmet pas le
périphérique USB. C'est la première chose à vérifier.

Toutes les commandes Python se lancent **depuis la racine du dépôt**, avec l'environnement activé.

## 2. Tests sur PC (sans la carte)

| # | Commande | Résultat attendu |
|---|---|---|
| 2.1 ✅ | `python -m unittest discover -s tests -v` | `Ran 4 tests … OK` |
| 2.2 ✅ | `python training/train_own_count_cnn.py --check-only` | Couches `conv2d` + `class_logits`, 19 244 paramètres, `CHECK PASSED` |
| 2.3 ✅ | `python training/train_own_count_cnn.py --epochs 40` | `models/four_class_71plus111_group_split/` contient `.keras`, `.tflite`, `_uint8.tflite`, `best.weights.h5`, `experiment_report.json` |
| 2.4 ✅ | `python training/export_legacy_keras_for_colibry.py --output models/own_count_cnn_legacy.h5` | `"legacy_hdf5_reload_passed": true`, écarts de prédiction 0.0 |
| 2.5 ✅ | `python training/make_calibration_npz.py --output models/calibration.npz` | `Wrote 64 calibration frames (30, 40, 1)` |
| 2.6 ✅ | Compilation (ci-dessous) | Fichier `models/own_count_cnn_uint8.tflite.nnpa` de **19 392 octets** |

```bash
cd models
nnpa-compiler own_count_cnn_legacy.h5 --apply_ptq --calibration-npz calibration.npz \
  --quant-output-dir . --quant-output-name own_count_cnn_uint8.tflite --verbose
sha256sum own_count_cnn_uint8.tflite.nnpa
cd ..
```

Attendu : `TFLite model constraints check passed`, couches `CONV_2D → RESHAPE → FULLY_CONNECTED`,
8 426 cycles, ≈ 0,5 µJ estimé, et « fits the Colibry memory constraints ».

⚠️ Ne pas compiler directement le `own_count_cnn_uint8.tflite` écrit à l'étape 2.3 : le compilateur
le refuse (`The layer SHAPE is unsupported`).

⚠️ Le modèle quantifié par le compilateur a une entrée et une sortie **int8** (entrée : échelle 1/255,
zéro −128), alors que les firmwares ont été écrits pour l'ancien modèle uint8. C'est l'étape 6 qui
permet de vérifier ce point.

L'entraînement n'est pas reproductible au bit près : l'empreinte SHA-256 change à chaque entraînement.

---

## 3. 🔌 Connexion de la carte

1. Brancher l'Evalboard sur la Colibry Probe (sens d'insertion du manuel), puis l'USB-C au PC.
   Avec une machine virtuelle, **transmettre le périphérique USB FTDI à la VM**.
2. Sans rien charger, la **LED rouge clignote** : c'est le firmware d'usine.

| # | Commande | Résultat attendu |
|---|---|---|
| 3.1 | `lsusb \| grep 0403:6043` | `Future Technology Devices International … Quad RS232-HS` |
| 3.2 | `ls /dev/ttyUSB*` | `/dev/ttyUSB0 … /dev/ttyUSB3` |
| 3.3 | `python -c "from pyftdi.ftdi import Ftdi; Ftdi.show_devices()"` | Une liste d'adresses `ftdi://ftdi:4232h…/1` à `/4`, **sans** erreur `langid` |
| 3.4 | `picocom -b 115200 --imap lfcrlf /dev/ttyUSB2` (dans un 2ᵉ terminal) | Messages du firmware d'usine |

Garde **picocom** ouvert pendant toute la suite : c'est là que s'affichent les résultats
(pour quitter : Ctrl-A puis Ctrl-X).

**Charger un firmware en SRAM**, depuis son dossier : `make all board=EVBTINY tosram`. La cible
`tosram` lance `colibry-sramtool.py build/<app>.bin 0x10000000 --run` avec `python3` : l'environnement
Python doit donc être activé. En cas d'échec, passer la carte en Wait Start et recommencer. Si la
sonde n'est pas trouvée automatiquement, lancer l'outil à la main avec `-p <adresse>` (adresse
donnée à l'étape 3.3, voir les READMEs des firmwares).

⚠️ `make clean` efface tout le dossier `build/`, y compris les fichiers générés par `prepare-data`
et `prepare-model`. Pour les étapes 6 et 7, nettoyer **avant** la préparation, jamais après.

## 4. 🔌 LED (vérifie toute la chaîne de compilation et de chargement)

```bash
cd firmware/led_blinker && make clean all board=EVBTINY tosram ; cd -
```

Attendu : la LED rouge clignote **300 ms allumée, 300 ms éteinte** (environ 1,7 Hz, plus lent que
le firmware d'usine). Rien ne s'affiche sur l'UART.

## 5. 🔌 Détection de la caméra

```bash
cd firmware/camera_probe && make clean all board=EVBTINY tosram ; cd -
```

Attendu dans picocom :

```text
CAMERA_DETECTION_RESULT: PAG7920LT
CAMERA_INITIALIZATION: SUCCESS
FRAME_CAPTURE: NOT STARTED
NNPA_INFERENCE: NOT STARTED
EXTERNAL_FLASH: UNTOUCHED
```

Si aucune caméra n'est détectée : vérifier la nappe du module caméra.

## 6. 🔌 Inférence NNPA sur des images du dataset (sans caméra)

**Cas A — avec l'ancien modèle 3 classes** (`own_count_cnn_uint8.tflite.nnpa`, 19 392 octets,
SHA-256 `ee9940c9…6080e`, voir [MODEL_ARTIFACTS.md](MODEL_ARTIFACTS.md)) : test de non-régression.

```bash
cd firmware/batch_inference
NNPA=/chemin/vers/own_count_cnn_uint8.tflite.nnpa
make clean
make prepare-data PYTHON=$(which python) NNPA=$NNPA BATCH_START=0 BATCH_SIZE=16
make check-inputs NNPA=$NNPA
make all board=EVBTINY tosram
```

Attendu : 16 blocs `SAMPLE …` puis des lignes `RESULT,index,attendu,prédit,logit0,logit1,logit2`.
Enregistrer l'UART dans `build/batch_00_uart.log` (commande dans `firmware/batch_inference/README.md`),
puis recommencer avec `BATCH_START=16, 32, 48, 64` et des fichiers `batch_01…04`. Pour finir :

```bash
python summarize_batch_results.py build/batch_0*_uart.log --csv build/all_71_board_results.csv
cd -
```

Attendu : **68/71** corrects, avec la même matrice de confusion que dans le README.

**Cas B — avec seulement le nouveau modèle 4 classes (étape 2.6)** : le firmware actuel le refuse
(il vérifie la taille **et** l'empreinte de l'ancien modèle, et attend 3 sorties). Pour le tester, il
faut mettre à jour ensemble :
- `EXPECTED_NNPA_SHA256` dans `generate_board_data.py` ;
- `OWN_COUNT_CLASS_COUNT` (3 → 4) et l'analyse des sorties dans `main.c` ;
- l'expression régulière de `summarize_batch_results.py` ;
- `DATASET_ARCHIVE` (archive 71+111).

Comparer ensuite les prédictions de la carte avec celles du modèle quantifié sur PC : on attend la
même classe prédite, avec de petits écarts possibles sur les scores. C'est ce test qui tranche la
question int8/uint8.

## 7. 🔌 Caméra en direct (état connu : en échec)

```bash
cd firmware/camera_live
make clean
make prepare-model NNPA_MODEL=/chemin/vers/own_count_cnn_uint8.tflite.nnpa   # ancien modèle 3 classes
make all board=EVBTINY tosram
cd -
```

Le `main.c` actuel lance un **test de cadence d'images** (5 s à 150 images/s demandées) puis affiche
les registres CAMIF/ISP. Aujourd'hui, on attend :
- `CAMIF_IMG_COUNT` qui augmente ;
- l'erreur connue `ISP_SCALER_PSB_ERR: 1` / `CAMIF_DATA_FIFO_OVERFLOW: 1`.

Note les valeurs exactes dans un nouveau fichier daté de [`hardware/`](hardware/README.md).
`decode_frame_log.py` ne sert que lorsque des lignes `FRAME_ROW` apparaissent.

---

## Ce qui ne peut pas encore être testé

Ces fonctions ne sont pas encore écrites :
- le tracking ;
- le comptage au franchissement d'une ligne ;
- l'envoi BLE ;
- le démarrage autonome depuis la Flash ;
- la mesure de consommation.

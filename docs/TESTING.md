# Tester le dépôt pas à pas

Ordre conseillé : d'abord tout ce qui se fait **sur le PC sans la carte** (parties 1 à 3),
puis **la carte** (parties 4 à 9), du plus simple au plus risqué.
Chaque étape indique le résultat attendu. Arrête-toi à la première étape qui ne donne pas ce résultat.

Légende : ✅ vérifié dans une machine propre (Ubuntu, Python 3.12) le 2026-12-14 ·
🔌 nécessite la carte · ⚠️ point d'attention connu.

---

## 0. Sécurité matériel (à lire avant de brancher)

- La carte est alimentée **par le câble USB-C via la ColibryProbe**. Ne branche **jamais** une pile
  CR927, une batterie ou une alimentation externe en même temps : deux sources simultanées peuvent
  endommager le matériel.
- Tous les tests de ce guide chargent le firmware **en SRAM** (volatile). On n'écrit **jamais**
  la Flash ici : pas de `make toflash`, pas de `make nnpa`, pas de `colibry-flashtool.py` en écriture.
  La Flash (secteur `0x20000`) contient un ancien modèle et une zone d'origine à préserver.
- Si la carte semble bloquée, la remettre en mode **« Wait Start »** :
  1. maintenir **PWR_OFF** sur la ColibryProbe ;
  2. maintenir le **User Button** de l'EvalboardTiny ;
  3. relâcher PWR_OFF ;
  4. relâcher le User Button.

---

## 1. Installer l'environnement PC (une seule fois)

### 1.1 SDK, chaîne RISC-V, accès USB

Depuis https://asygn.com/colibry-resources/ (compte ASYGN), récupère le SDK et la chaîne de
compilation, puis :

```bash
# SDK dans ~/colibryNPU_SDK (chemin attendu par tous les Makefiles ; sinon passer COLIBRY_SDK_PATH=...)
sudo apt install ./gcc-riscv32-corev-elf_14.1.0+asygn*amd64.deb
sudo apt install python3-numpy python3-matplotlib python3-pyelftools make libusb-1.0-0 openocd picocom
```

Crée `/etc/udev/rules.d/99-asygn.rules` (contenu exact dans le manuel, §3.3.2) :

```text
SUBSYSTEM=="usb", ENV{DEVTYPE}=="usb_device", ATTR{idVendor}=="0403", ATTR{idProduct}=="6043", MODE="0666"
SUBSYSTEM=="tty", ATTRS{idVendor}=="0403", ATTRS{idProduct}=="6043", MODE="0666"
ACTION=="add", SUBSYSTEM=="usb", ATTRS{idVendor}=="0403", ATTRS{idProduct}=="6043", RUN+="/sbin/modprobe ftdi_sio", RUN+="/bin/sh -c 'echo 0403 6043 > /sys/bus/usb-serial/drivers/ftdi_sio/new_id'"
```

```bash
sudo udevadm control --reload && sudo udevadm trigger
```

⚠️ L'erreur PyFtdi `The device has no langid` / `No FTDI SPI device found` notée dans
`docs/hardware/` correspond typiquement à **ces règles udev manquantes** (ou à une VM qui ne
transmet pas le périphérique USB). C'est la première chose à corriger.

### 1.2 Environnement Python (Python **3.12** : TensorFlow 2.18 ne supporte pas 3.13)

```bash
python3.12 -m venv ~/venvs/colibry
source ~/venvs/colibry/bin/activate
pip install "tensorflow==2.18.1" "tf_keras==2.18.0" pillow scikit-learn numpy opencv-python "pyftdi>=0.57.2" colibry-npu
nnpa-compiler --help | head -3      # doit afficher : Colibry NPU compiler version: 0.2.1
```

Toutes les commandes Python ci-dessous se lancent **depuis la racine du dépôt**, venv activé.

---

## 2. Tests PC sans carte — projet principal `person_count/`

| # | Commande | Résultat attendu |
|---|---|---|
| 2.1 ✅ | `python -m unittest tests.test_yolo_colibry_compat tests.test_colibry_person_training_contract tests.test_two_layer_cnn` | `Ran 13 tests … OK` |
| 2.2 ✅ | `python person_count/training/train_own_count_cnn.py --check-only` | Modèle `conv2d` + `class_logits`, 19 244 paramètres, `CHECK PASSED` |
| 2.3 ✅ | `python person_count/training/train_own_count_cnn.py --epochs 40` | Dossier `person_count/models/four_class_71plus111_group_split/` avec `.keras`, `.tflite`, `_uint8.tflite`, `best.weights.h5`, `experiment_report.json` |
| 2.4 ✅ | `python person_count/training/export_legacy_keras_for_colibry.py --output person_count/models/own_count_cnn_legacy.h5` | `"legacy_hdf5_reload_passed": true`, écarts de prédiction 0.0 |
| 2.5 ✅ | `python person_count/training/make_calibration_npz.py --output person_count/models/calibration.npz` | `Wrote 64 calibration frames (30, 40, 1)` |
| 2.6 ✅ | voir ci-dessous | Fichier `.nnpa` de **19 392 octets** |

```bash
cd person_count/models
nnpa-compiler own_count_cnn_legacy.h5 --apply_ptq --calibration-npz calibration.npz \
  --quant-output-dir . --quant-output-name own_count_cnn_uint8.tflite --verbose
sha256sum own_count_cnn_uint8.tflite.nnpa
cd ../..
```

Attendu : `TFLite model constraints check passed`, couches `CONV_2D → RESHAPE → FULLY_CONNECTED`,
8 426 cycles, ~0,5 µJ estimé, « fits the Colibry memory constraints ».

⚠️ **Ne pas compiler directement `own_count_cnn_uint8.tflite` écrit par l'entraîneur (étape 2.3)** :
le compilateur le refuse (`The layer SHAPE is unsupported`). Le chemin qui marche est
H5 legacy + quantification par le compilateur (2.4 → 2.6).

⚠️ Le modèle quantifié par le compilateur a une entrée/sortie **int8** (entrée : échelle 1/255,
zéro −128), alors que l'ancien modèle 3 classes était en uint8 et que le firmware lit des logits
uint8. À vérifier sur carte (partie 7) avant de se fier aux prédictions 4 classes.

Note : l'entraînement n'est pas déterministe au bit près ; le SHA-256 changera à chaque entraînement.

## 3. Tests PC sans carte — piste détecteur et tâches du prof

| # | Commande | Résultat attendu |
|---|---|---|
| 3.1 ✅ | `python person_detector/compiler_smoke/create_tiny_detector_smoke.py` | Entrée `(None, 128, 160, 1)`, sortie `(None, 8, 10, 5)`, 1 573 paramètres |
| 3.2 ✅ | `cd person_detector/compiler_smoke/output/detector_baseline && nnpa-compiler tiny_person_grid_detector.h5 --apply_ptq --calibration-npz calibration.npz --quant-output-dir . ; cd -` | 1 904 octets, 56 540 cycles (identique au rapport du README) |
| 3.3 ✅ | `python person_detector/compat/check_yolo_colibry_compat.py --list-candidates` | Liste (vide si aucun modèle YOLO local) sans erreur |
| 3.4 ✅ | `python professor_tasks/task2_two_layer_cnn/train_demo.py` puis `python professor_tasks/task2_two_layer_cnn/simple_cnn.py --predict professor_tasks/task2_two_layer_cnn/demo_images/person/000000016730.png` | `Prediction: person` |
| 3.5 | Dataset COCO (long, télécharge ~1000 images) : voir `person_detector/dataset/README.md` | `validate_coco_person_1000.py` sans erreur |

⚠️ `train_colibry_person_detector.py` attend du 160×120 alors que les scripts COCO produisent du
160×128 : l'entraînement du détecteur échouera tant que le dataset n'est pas régénéré en 160×120.

---

## 4. 🔌 Connexion de la carte

1. Brancher l'EvalboardTiny sur la ColibryProbe (sens d'insertion du manuel), puis l'USB-C au PC.
   Si tu utilises une VM (UTM…), **transmettre le périphérique USB FTDI à la VM**.
2. Sans rien charger : la **LED rouge clignote** (firmware d'usine `10_uart_printf_blink`).

| # | Commande | Résultat attendu |
|---|---|---|
| 4.1 | `lsusb \| grep 0403:6043` | `Future Technology Devices International … Quad RS232-HS` |
| 4.2 | `ls /dev/ttyUSB*` | `/dev/ttyUSB0 … /dev/ttyUSB3` |
| 4.3 | `python -c "from pyftdi.ftdi import Ftdi; Ftdi.show_devices()"` | Une liste d'URL `ftdi://ftdi:4232h…/1` à `/4` (**pas** d'erreur `langid`) |
| 4.4 | `python tools/board/probe_jtag_idcode.py --port <URL de l'interface JTAG listée en 4.3>` | `0x249511C3`. Si `0xFFFFFFFF`/`0x0` : sélecteur de fonction sur JTAG, puis Wait Start (partie 0) |
| 4.5 | `picocom -b 115200 --imap lfcrlf /dev/ttyUSB2` (laisser ouvert dans un 2ᵉ terminal) | Messages du firmware d'usine |

Garde le terminal **picocom** ouvert pendant toutes les étapes suivantes : c'est là que s'affichent
les résultats (quitter : Ctrl-A puis Ctrl-X).

**Charger un firmware en SRAM** (utilisé dans toutes les étapes suivantes) — depuis le dossier du firmware :

```bash
make clean all board=EVBTINY tosram
```

`tosram` appelle `colibry-sramtool.py build/<app>.bin 0x10000000 --run` avec `python3` :
le venv doit être activé. Si la sonde n'est pas trouvée automatiquement, lancer l'outil à la main
avec `-p <URL>` (voir les READMEs des firmwares). En cas d'échec : Wait Start, puis recommencer.

## 5. 🔌 Tâche 1 — LED

```bash
cd professor_tasks/task1_led_blinker && make clean all board=EVBTINY tosram ; cd -
```

Attendu : la LED rouge clignote **300 ms allumée / 300 ms éteinte** (~1,7 Hz, différent du
clignotement d'usine). Rien sur l'UART (pas de printf). Ce test valide toute la chaîne :
compilation RISC-V → chargement SRAM → exécution.

## 6. 🔌 Caméra : détection du capteur

```bash
cd person_count/firmware/camera_probe && make clean all board=EVBTINY tosram ; cd -
```

Attendu dans picocom :

```text
CAMERA_DETECTION_RESULT: PAG7920LT
CAMERA_INITIALIZATION: SUCCESS
FRAME_CAPTURE: NOT STARTED
NNPA_INFERENCE: NOT STARTED
EXTERNAL_FLASH: UNTOUCHED
```

Si `no camera detected` : vérifier la nappe FPC du module caméra.

## 7. 🔌 Inférence NNPA sur images du dataset (sans caméra)

Le firmware `person_count/firmware/batch_inference/` embarque le modèle `.nnpa` + 16 images et
affiche une ligne `RESULT,…` par image.

**Cas A — tu as encore l'ancien modèle 3 classes** (`~/models/edgeguard_own_count/ptq/own_count_cnn_uint8.tflite.nnpa`,
SHA-256 `ee9940c9…6080e`, voir `person_count/MODEL_ARTIFACTS.md`) : test de non-régression.

```bash
cd person_count/firmware/batch_inference
make prepare-data PYTHON=$(which python) BATCH_START=0 BATCH_SIZE=16
make check-inputs
make clean all board=EVBTINY tosram
```

Attendu : 16 blocs `SAMPLE …` puis `RESULT,index,attendu,prédit,logit0,logit1,logit2`.
Refaire avec `BATCH_START=16, 32, 48, 64` en capturant l'UART dans `build/batch_0N_uart.log`, puis :

```bash
python summarize_batch_results.py build/batch_0*_uart.log --csv build/all_71_board_results.csv
cd -
```

Attendu : **68/71** corrects, même matrice de confusion que `person_count/README.md`.

**Cas B — tu n'as que le nouveau modèle 4 classes (étape 2.6)** : le firmware actuel le refusera
(il vérifie la taille **et le SHA-256** de l'ancien modèle, et attend 3 sorties). Pour le tester, il
faut mettre à jour ensemble : `EXPECTED_NNPA_SHA256` dans `generate_board_data.py`,
`OWN_COUNT_CLASS_COUNT` (3 → 4), le parseur de sortie de `main.c`, la regex de
`summarize_batch_results.py`, l'archive (`DATASET_ARCHIVE` = archive 71+111) et le chemin `NNPA=…`.
Comparer ensuite les prédictions de la carte avec celles du TFLite quantifié sur PC
(argmax identique attendu, petits écarts de logits possibles) : c'est le test qui tranche la
question int8/uint8.

## 8. 🔌 Caméra en direct (état connu : en échec)

```bash
cd person_count/firmware/camera_live
make prepare-model NNPA_MODEL=<chemin vers l'ancien .nnpa 3 classes>
make clean all board=EVBTINY tosram
```

Le `main.c` actuel lance un **test de fréquence d'images** (5 s à 150 FPS demandés) et affiche
des registres CAMIF/ISP. Attendu aujourd'hui : `CAMIF_IMG_COUNT` qui augmente, et l'erreur connue
`ISP_SCALER_PSB_ERR: 1` / `CAMIF_DATA_FIFO_OVERFLOW: 1`. Note les valeurs exactes dans un
nouveau fichier daté de `docs/hardware/`. Le décodage d'image (`decode_frame_log.py`) ne sert
que quand des lignes `FRAME_ROW` apparaissent.

## 9. 🔌 Outils de diagnostic (optionnels)

| Commande | Risque |
|---|---|
| `python tools/board/probe_nnpa_spis.py --port <URL SPIS>` | Lecture seule |

Ces scripts ont des ports FTDI par défaut propres à l'ancienne VM : passe toujours `--port` avec une URL listée en 4.3.

| `python tools/board/read_flash_sector_jtag_cache_safe.py --port <URL JTAG de 4.3> --address 0x20000 --size 65536 --output secteur_20000.bin` puis `sha256sum secteur_20000.bin` | Lecture seule de la Flash, mais **arrête puis redémarre le CPU**. Comparer avec les hashes de `docs/hardware/detector_artifact_and_flash_audit_2026-11-15.md` |
| `tools/board/dump_nnpa_featuremap.py`, `read_nnpa_output_*` | Seulement avec le firmware de référence YOLO couche 4 (voir `tools/board/README.md`) |

---

## Ce qui ne peut pas encore être testé

Le dépôt ne contient pas encore : tracking, comptage par ligne virtuelle, envoi BLE, démarrage
autonome depuis la Flash, mesure de consommation (PPK2). Ce sont les étapes 4 à 6 de la feuille
de route de la phase 2 (`docs/reference/ASYGN_Challenge_Mission_Book_Phase_2_2026-11-05.md`, §7).

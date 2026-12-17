# EdgeGuard – compteur d'entrées / sorties de personnes sur ColibryNPU

Projet AIDGE Challenge, phase 2, sur la carte **ColibryNPU EvalboardTiny** d'ASYGN
(caméra PAG7920LT, NPU « NNPA », processeur RISC-V, BLE nRF52832).

La carte filme un passage, détecte les personnes avec un réseau de neurones exécuté sur
le NNPA, les suit d'une image à l'autre et compte celles qui franchissent une ligne
virtuelle dans un sens (**entrées**) ou dans l'autre (**sorties**). Les compteurs sont
envoyés en Bluetooth Low Energy ; tout le traitement se fait sur la carte.

```
Caméra PAG7920LT 160x120 niveaux de gris (QQVGA), 8 img/s
  -> CAMIF -> ISP -> NNPA : détecteur de personnes, entrée uint8 160x120x1,
                            sortie uint8 grille 40x30x5 (objectness, x, y, w, h)
  -> RISC-V : seuil de confiance -> NMS -> filtre des boîtes imbriquées
              -> modèle de fond (rejette les fausses boîtes statiques, gère la lumière)
              -> suivi (identifiants) -> franchissement de la ligne virtuelle
  -> UART (journal) + LED USER (clignote à chaque passage)
  -> BLE : balise 8 octets « entrées / sorties / personnes visibles »
```

## Résultats

| | |
|---|---|
| Modèle | `edgeguard_v3` (architecture `eg_v2` de [`training/gpu/`](training/gpu/README.md)) : 16 k paramètres, 8 blocs résiduels (convolutions depthwise 5x5) |
| Données | entraîné **sur COCO uniquement** (41 254 images remises en 160x120 gris, 150 époques sur GPU) ; aucune de nos images à l'entraînement : nos 111 images servent seulement de test |
| Format | TFLite **uint8** de bout en bout (octets bruts de la caméra en entrée), quantification par tenseur, égalisation des couches avant quantification |
| Sur le NNPA | 18 112 octets, 1 269 976 cycles ≈ **32 ms** par inférence, ≈ 69 µJ (estimation du compilateur) |
| Comptage par image (nos 111 images, jamais vues à l'entraînement) | **62 % exact, 99 % à ±1 personne**, erreur moyenne 0,39 personne (modèle uint8 + post-traitement C du firmware, seuil 0,5) ; ancien modèle `edgeguard_v2` : 55 % / 93 % / 0,53 |
| Quantification | uint8 contre float32 : même nombre de personnes sur 91 % des images, mêmes métriques à 1–2 images près ; 34 ko au lieu de 77 ko (`training/compare_formats.py`) |
| Détection (111 images, 211 personnes, IoU ≥ 0,5) | précision 0,92, rappel 0,76, F1 0,83 (float32 PyTorch 0,82 ; Aidge 8 bits 0,83) |
| Comparaison d'architectures | 8 réseaux comparés (précision contre énergie NNPA) : [`results/compare_archs.md`](results/compare_archs.md) |
| Sur la carte (2026-12-07, ancien modèle `edgeguard_v2`) | pièce vide : 0 comptage sur 827 images ; allumage/extinction : 0 faux comptage ; BLE : entrées 3 / sorties 2, identiques au journal UART |
| Consommation | estimée de 1,33 mW (`lp=0`) à 0,19 mW (`lp=5`, champ vide) ; **mesure PPK2 à faire** |

Détails : rapport [`docs/EdgeGuard_Phase2_Report.pdf`](docs/EdgeGuard_Phase2_Report.pdf),
fichiers de [`results/`](results) (dont `eval_edgeguard_v3_uint8.json`, produit par l'étape 2), état du projet [`docs/STATUS_2026-12-07.md`](docs/STATUS_2026-12-07.md).

## Contenu du dossier

| Dossier | Contenu |
|---|---|
| [`firmware/`](firmware) | Code C de la carte : `main.c` (caméra, NNPA, LED, BLE, modes), `edgeguard_postproc.c/.h` (décodage, NMS, suivi, comptage), `eg_bg.c/.h` (modèle de fond), `app_config.h` (**tous les réglages**), `model_params.h` (quantification de la sortie, généré), `Makefile`, `build_lp.sh` (images basse consommation), `test/` (tests unitaires sur PC) |
| [`model/`](model) | Modèle livré : `edgeguard_v3_uint8.tflite` (uint8), `edgeguard_v3_uint8.tflite.nnpa` (compilé pour le NNPA) ; sa version float32 et ses résultats sont dans `results/archs/eg_v2/`. Ancien modèle `edgeguard_v2*` conservé pour comparaison |
| [`training/`](training) | Ré-entraînement : `build_coco_160x120.py` (jeu COCO en 160x120 gris), `edgeguard_model.py` (architecture), `train_edgeguard.py`, `export_detector_int8.py` (Keras → TFLite uint8 + `nnpa-compiler`), `evaluate.py` (métriques du modèle avec le post-traitement du firmware), `compare_formats.py` (float32 / float16 / int8 / uint8), `gen_model_params.py` (TFLite → `firmware/model_params.h`) ; [`training/gpu/`](training/gpu/README.md) : entraînement GPU (PyTorch), comparaison d'architectures, flux Aidge |
| [`dataset/`](dataset) | Nos 111 images 160x120 de scènes de passage, rangées par nombre de personnes (test de comptage, option `--own`), et les boîtes vérifiées à la main (`own_verified_labels.json`) |
| [`tools/`](tools) | Outils PC pour la carte : **visualisation en direct** de l'image, des boîtes et des compteurs (`live_web.py` + `live_web.html`), vérification de l'inférence (`calibrate_ofmap_layout.py`), sauvegarde de la flash (`read_flash_backup.py`), journal UART et test de passage (`uart_log.py`, `walk_report.py`), commandes (`eg_cmd.py`), test « C == Python » du modèle de fond (`eg_bg.py`, `gen_bg_golden.py`) ; `nnpa_image.py`, `spis_fast.py`, `eg_uart.py` sont des modules partagés |
| [`receiver/`](receiver) | Récepteur BLE sur l'ordinateur : page web (`edgeguard_ble_web.py` + `index.html`) ou terminal (`ble_receiver.py`) |
| [`results/`](results) | Rapports d'entraînement et d'évaluation, comptage par image, rapport du compilateur NNPA, rejeu du firmware sur une scène |
| [`docs/`](docs) | Rapport de phase 2, état au 2026-12-07, basse consommation et procédure PPK2 (`POWER.md`, `STAGE_C_RESULTS.md`) |

## 1. Installation

Testé sous Linux (Ubuntu, machine x86) avec la carte branchée en USB-C via la ColibryProbe.

0. **Récupérer le projet** :
   ```bash
   git clone https://github.com/D-i-a-n-e/colibry-smart-video-sensor.git
   cd colibry-smart-video-sensor
   ```
   (ou décompresser l'archive reçue et ouvrir un terminal dans ce dossier).
   **Toutes les commandes de ce README se lancent depuis ce dossier** (le firmware se compile
   avec `make -C firmware ...`, sans changer de dossier).
1. **SDK ColibryNPU** d'ASYGN (fourni avec le kit, non redistribué ici). S'il n'est pas
   dans `~/colibryNPU_SDK`, indiquer son emplacement (à refaire dans chaque nouveau
   terminal, ou à ajouter à `~/.bashrc`) :
   ```bash
   export COLIBRY_SDK_PATH=/chemin/du/colibryNPU_SDK
   ```
   Le `Makefile` et les outils de `tools/` utilisent alors ce chemin.
   La chaîne de compilation RISC-V du SDK (`riscv32-corev-elf-gcc`) doit être dans le `PATH`.
2. **Accès USB à la sonde** (FTDI 0403:6043) sans `sudo` (manuel utilisateur ASYGN, §3.3.2) :
   créer `/etc/udev/rules.d/99-asygn.rules` contenant
   ```text
   SUBSYSTEM=="usb", ENV{DEVTYPE}=="usb_device", ATTR{idVendor}=="0403", ATTR{idProduct}=="6043", MODE="0666"
   SUBSYSTEM=="tty", ATTRS{idVendor}=="0403", ATTRS{idProduct}=="6043", MODE="0666"
   ACTION=="add", SUBSYSTEM=="usb", ATTRS{idVendor}=="0403", ATTRS{idProduct}=="6043", RUN+="/sbin/modprobe ftdi_sio", RUN+="/bin/sh -c 'echo 0403 6043 > /sys/bus/usb-serial/drivers/ftdi_sio/new_id'"
   ```
   puis `sudo udevadm control --reload && sudo udevadm trigger` et rebrancher la carte.
   Sans ces règles, PyFtdi affiche `The device has no langid` ou `No FTDI SPI device found`.
3. **Python avec [uv](https://docs.astral.sh/uv/)** : uv installe Python 3.12 (TensorFlow 2.18
   ne fonctionne pas avec Python 3.13) et les dépendances dans `.venv/`, sans toucher au
   Python du système :
   ```bash
   curl -LsSf https://astral.sh/uv/install.sh | sh     # une seule fois, puis rouvrir le terminal
   uv venv --python 3.12
   uv pip install -r requirements.txt
   ```
   Ensuite, chaque commande Python commence par `uv run` (rien à activer). Les cibles
   `make tosram`, `make toflash` et `make nnpa` lancent les chargeurs Python du SDK : elles
   s'écrivent donc `uv run make ...`, pour qu'ils trouvent `pyftdi`.
4. **Compilateur C du PC** (`cc`/`gcc`) pour les tests unitaires.

**Vérifier que le PC voit la carte** (sonde branchée en USB-C, interrupteur de la sonde sur JTAG) :
```bash
lsusb | grep 0403:6043          # doit afficher une ligne (FTDI)
ls /dev/ttyUSB*                 # doit afficher /dev/ttyUSB0 à /dev/ttyUSB3
```
Si `lsusb` n'affiche rien : câble (il doit transmettre les données, pas seulement
l'alimentation), autre port USB, ou périphérique non transmis à la machine virtuelle.
Si `lsusb` voit la sonde mais qu'il n'y a pas de `/dev/ttyUSB*` : règles udev de l'étape 2
absentes ou non rechargées ; rebrancher la carte après les avoir installées.

**Journal UART** (port `/dev/ttyUSB2`, 115200 bauds) : on le lit dans un **second terminal**,
ouvert dans le dossier du projet, **avant** de lancer le programme sur la carte :
```bash
stty -F /dev/ttyUSB2 115200 raw -echo -ixon -ixoff cs8 -cstopb -parenb
cat /dev/ttyUSB2 | tee uart.log        # Ctrl+C pour arrêter
```

**« Wait Start »** : à faire si un chargement affiche `JTAG IDCODE: 0xffffffff` /
`Unable to connect to Colibry target`, ou si la carte ne répond plus. Un programme déjà
présent en flash (par exemple une version basse consommation qui met la puce en veille)
peut empêcher la sonde de prendre la main ; « Wait Start » démarre la carte en attente :
1. maintenir **PWR_OFF** (sur la sonde) ;
2. maintenir le bouton **USER** de la carte ;
3. relâcher PWR_OFF ;
4. relâcher USER ;
5. relancer la commande.

Vérifier aussi que l'interrupteur de la sonde est sur **JTAG**.

**Sécurité** : alimenter la carte soit par l'USB-C, soit par la batterie/EXT_VBAT, jamais
les deux en même temps.

## 2. Tests et évaluation sans la carte

### Tests unitaires

```bash
make -C firmware test
```
Compile et lance sur le PC le post-traitement (`edgeguard_postproc.c` : décodage, NMS,
suivi, comptage dans les deux sens, deux personnes croisées, rejet de l'oscillation sur la
ligne, objets statiques…) et le modèle de fond (`eg_bg.c`, comparé image par image à
sa copie Python `tools/eg_bg.py`). Résultat attendu : `All tests passed` et
`test_bg: all passed`.

### Évaluer le modèle (métriques)

```bash
uv run python training/evaluate.py
```
Le script fait tourner sur le PC le modèle **uint8** (`model/edgeguard_v3_uint8.tflite`,
celui compilé pour le NNPA) et passe ses sorties dans **le code C du firmware**
(`edgeguard_postproc.c`, réglages de `firmware/app_config.h`) : les métriques sont celles
de la carte, caméra mise à part. Il affiche (≈ 30 s) :

1. **Comptage par image** sur nos 111 images (dossier `N_person` = N personnes), pour
   plusieurs seuils de détection : part d'images au compte exact, à ±1 personne, erreur
   moyenne (MAE), personnes comptées / réelles ; séparément sur les **scènes 007, 009, 013,
   014, jamais vues à l'entraînement**, et sur toutes les images. Puis la matrice de
   confusion (nombre réel × nombre prédit) au seuil du firmware.
2. **Détection** sur les 39 images dont les boîtes ont été vérifiées à la main :
   précision, rappel, F1 (IoU ≥ 0,5), fausses boîtes par image. Ces boîtes sont des
   propositions d'un ancien modèle gardées après vérification visuelle, et 32 de ces
   images viennent de scènes utilisées à l'entraînement : chiffres optimistes.
3. **Détection sur COCO** (optionnel) : avec `--coco ~/edgeguard_data/processed`, après
   `training/build_coco_160x120.py` (étape 8).

Le rapport complet (dont le résultat image par image) est écrit dans
`results/eval_<modèle>.json`. Options utiles : `--model model/<autre>.tflite` (comparer un
modèle ré-entraîné), `--thresholds 0.4,0.5,0.6`, `--contain 70` (filtre des boîtes
imbriquées ; 70 redonne exactement les chiffres du rapport de phase 2 : 46 % / 82 % / 0,74).

Exemple (modèle livré, seuil 0,5) :

| Images | Exact | ±1 | Erreur moyenne | Comptées / réelles |
|---|---|---|---|---|
| Scènes jamais vues (39) | 54 % | 87 % | 0,62 | 82 / 104 |
| Toutes (111) | 55 % | 93 % | 0,53 | 211 / 260 |

Les erreurs sont surtout des sous-comptages quand des personnes sont proches ou se masquent
(matrice de confusion : 20 images à 2 personnes comptées 1, 13 images à 3 comptées 2).

### Comparer float32 et les formats quantifiés

```bash
uv run python training/compare_formats.py
```
Le modèle entraîné (`model/edgeguard_v2.keras`, float32) est converti en plusieurs formats
TFLite, puis chaque format passe sur les mêmes images avec le même post-traitement (copie
Python du code C du firmware, vérifiée identique au C sur les 111 images). Rapport :
`results/compare_formats.json`.

Résultats (seuil 0,5 ; « jamais vues » = 39 images des scènes 007, 009, 013, 014) :

| Format | Taille | Sur le NNPA | Compte exact (jamais vues) | ±1 (jamais vues) | Erreur moy. (toutes) | F1 détection | Même compte que float32 |
|---|---|---|---|---|---|---|---|
| float32 Keras (référence) | 170 ko* | non | 49 % | 90 % | 0,53 | 0,945 | 100 % |
| float32 TFLite | 77 ko | non | 49 % | 90 % | 0,53 | 0,945 | 100 % |
| float16 TFLite | 53 ko | non | 49 % | 90 % | 0,53 | 0,945 | 100 % |
| int8 « dynamic range » (poids int8) | 56 ko | non | 46 % | 90 % | 0,53 | 0,945 | 98 % |
| uint8 par canal (défaut TensorFlow) | 47 ko | **non** (non géré) | 49 % | 92 % | 0,52 | 0,946 | 92 % |
| uint8 par tenseur | 34 ko | oui | 46 % | 87 % | 0,58 | 0,979 | 90 % |
| **uint8 par tenseur, livré** | **34 ko** (18 ko compilé) | **oui** | 54 % | 87 % | 0,53 | 0,972 | 91 % |

\* fichier Keras avec ses métadonnées ; 16 k paramètres = 64 ko de poids en float32.

Lecture :
- float16 et float32 TFLite donnent exactement les mêmes résultats que Keras.
- La quantification entière uint8, seule acceptée par le NNPA, change le nombre de
  personnes trouvées sur environ 9 % des images (probabilité de présence : écart moyen
  0,003, au plus 0,19), mais les métriques restent les mêmes à 1–2 images près ; sur 39
  images, une image vaut 2,6 points. Le modèle est ~2,3 fois plus petit qu'en float32.
- Quantification par canal ou par tenseur : pas de différence mesurable ici ; le NNPA
  n'accepte que la version par tenseur (`nnpa-compiler` avertit que la quantification par
  canal n'est pas gérée par le matériel : les résultats sur la carte seraient faux).
- Les variantes uint8 refaites par le script sont calibrées sur nos images des scènes
  d'entraînement (aucune image de test) ; le modèle livré a été calibré sur d'autres
  images, d'où les petits écarts entre les deux lignes « par tenseur ».

## 3. Mettre le modèle dans la flash de la carte

Le firmware lit le modèle compilé dans la flash à l'adresse `0x20000`.

1. **Sauvegarder** d'abord la zone qui va être écrasée (lecture seule) :
   ```bash
   uv run python tools/read_flash_backup.py --address 0x20000 --size 0x10000 --output flash_0x20000_backup.bin
   ```
2. Écrire le modèle :
   ```bash
   uv run make -C firmware nnpa bitstream=../model/edgeguard_v3_uint8.tflite.nnpa
   ```
   (`../model` : le chemin est lu depuis le dossier `firmware/`.)

Pour revenir en arrière : `uv run python ${COLIBRY_SDK_PATH:-~/colibryNPU_SDK}/riscv_runtime/tools/bin_loader/colibry-flashtool.py flash_0x20000_backup.bin 0x20000 -i spi`.

## 4. Vérifier que la carte calcule la même chose que le PC

Le mode `calibrate` prend une image de la caméra, lance une inférence sur le NNPA, envoie
sur l'UART l'entrée et la sortie brutes du NNPA, puis s'arrête. Le modèle doit déjà être
dans la flash (étape 3).

1. Compiler :
   ```bash
   make -C firmware clean
   make -C firmware all board=EVBTINY mode=calibrate
   ```
2. **Terminal 2** : enregistrer l'UART dans `uart_calib.log` (laisser tourner) :
   ```bash
   stty -F /dev/ttyUSB2 115200 raw -echo -ixon -ixoff cs8 -cstopb -parenb
   cat /dev/ttyUSB2 | tee uart_calib.log
   ```
3. **Terminal 1** : charger et lancer (faire d'abord un « Wait Start » si la connexion échoue) :
   ```bash
   uv run make -C firmware tosram
   ```
   Attendre la ligne `EG_CALIBRATION_DONE` dans le terminal 2, puis **Ctrl+C** dans le
   terminal 2.
4. Comparer la carte et le PC :
   ```bash
   uv run python tools/calibrate_ofmap_layout.py uart_calib.log model/edgeguard_v3_uint8.tflite
   ```

Le script reconstruit l'image vue par le NNPA (`calib_frame.png`), la passe dans le modèle
TFLite sur le PC et compare les deux sorties. Résultat attendu :
`MATCH: board inference agrees with TFLite using layout HWC_PAD8`.

**Seulement si** le script indique une autre disposition que `HWC_PAD8` (celle du
`firmware/model_params.h` livré), régénérer ce fichier avec le nom affiché, par exemple :
```bash
uv run python training/gen_model_params.py model/edgeguard_v3_uint8.tflite --layout HWC
```

Attention : `make clean` du SDK efface tout `firmware/build/` ; relancer ensuite `make all`.

## 5. Compter les entrées et les sorties

Terminal 2 : journal UART, comme à l'étape 4 (`cat /dev/ttyUSB2 | tee uart_run.log`).
Terminal 1 :
```bash
make -C firmware clean
make -C firmware all board=EVBTINY
uv run make -C firmware tosram
```
Après le démarrage, la carte apprend pendant ~5 s le fond de la scène : **le champ doit
être vide**. Ensuite, sur l'UART :
```
F 12 dets=1 visible=1 in=3 out=1 total=4     (une ligne par image + les boîtes)
CROSSING ...                                  (à chaque passage compté)
EG_BLE C seq=.. in=3 out=1 visible=1          (message BLE envoyé)
```
La LED USER clignote à chaque passage compté. Test : passer N fois dans chaque sens devant
la caméra et comparer avec `in` / `out`.

### Voir en direct ce que voit la carte

La carte tournant (commandes ci-dessus), arrêter le `cat` du terminal 2 (la page lit
elle-même l'UART par la sonde) et lancer :
```bash
uv run python tools/live_web.py
```
puis ouvrir http://127.0.0.1:8000 dans le navigateur. La page affiche :
- l'image 160x120 vue par le NNPA (agrandie 4 fois), la ligne de comptage en rouge et les
  boîtes détectées avec leur score (vertes : gardées ; rouges en pointillés : rejetées par
  le modèle de fond) ;
- les compteurs **entrées / sorties / visibles** envoyés par la carte ;
- des boutons : remise à zéro des compteurs, réapprentissage du fond (champ vide !) ;
- un **test de passage guidé** (« marchez de gauche à droite maintenant… » avec compte à
  rebours), enregistré dans `sessions/<date>/` et noté ensuite par
  `uv run python tools/walk_report.py sessions/<date>`.

Ctrl+C arrête la page ; la carte continue de compter seule. La page et `tools/eg_cmd.py` /
`tools/uart_log.py` utilisent la même sonde : n'en lancer qu'un à la fois.

Réglages dans [`firmware/app_config.h`](firmware/app_config.h) (recompiler après modification) :

| Réglage | Rôle | Valeur |
|---|---|---|
| `EG_LINE_ORIENT`, `EG_LINE_POS_PX` | ligne virtuelle (verticale/horizontale, position en pixels) | verticale, x = 80 |
| `EG_SCORE_THRESHOLD` | seuil de détection (monter s'il y a de fausses boîtes, baisser si des personnes sont manquées) | 0,50 |
| `EG_VIDEO_FPS` | images par seconde au démarrage | 8 |
| `EG_BLE_HEARTBEAT_MS` | renvoi périodique des compteurs en BLE | 10 s |

Commandes pendant le fonctionnement (par la sonde, canal SPIS) :
```bash
uv run python tools/eg_cmd.py calib     # réapprendre le fond (champ vide !)
uv run python tools/eg_cmd.py reset     # remettre les compteurs à 0
uv run python tools/eg_cmd.py fps 4     # changer la cadence de la caméra
```

Test de passage noté automatiquement (facultatif) : enregistrer la session, annoncer chaque
phase avec ce qui est attendu, puis produire le rapport :
```bash
uv run python tools/uart_log.py run sessions/test1                          # terminal 1, jusqu'à Ctrl+C
uv run python tools/uart_log.py mark sessions/test1 "2 passages G->D" walk_lr 2 0 60   # terminal 2
uv run python tools/walk_report.py sessions/test1
```

### Mesurer le comptage sur des clips filmés par la carte (vérité terrain)

C'est la mesure la plus proche de l'usage réel : la caméra de la carte, de vrais passages,
et toute la chaîne (modèle sur le NNPA + post-traitement du firmware). Pour chaque lieu :

1. Poser la carte (firmware `run`, étape 5), lancer `uv run python tools/live_web.py`, taper
   le nom du lieu et cliquer **Record clip**. Les compteurs sont remis à zéro et chaque image,
   le journal UART et les compteurs de la carte vont dans `dataset/clips/<lieu>_<heure>/`.
   Faire passer des personnes (30 s à 2 min, entrées et sorties, seul ou à plusieurs), puis
   **Stop clip**.
2. Annoter les passages à la main, sans regarder les boîtes de la carte :
   ```bash
   uv run python tools/annotate_clip.py
   ```
   puis ouvrir http://127.0.0.1:8001. Pour chaque personne, aller à l'image où le centre de
   son corps passe la ligne rouge et taper **E** (entrée : elle va vers la gauche de l'image)
   ou **S** (sortie : vers la droite). Cocher « done » puis **Save** (`truth.json`).
3. Calculer les métriques sur tous les clips annotés :
   ```bash
   uv run python tools/clip_report.py
   ```
   Par clip et au total : entrées / sorties réelles contre celles de la carte, clips exacts,
   précision du comptage, et précision / rappel / F1 des passages (un passage de la carte
   doit tomber à moins de 2 s d'un passage annoté de même sens). Rapport :
   `results/clips_report.json`. `--replay k=v` rejoue le suivi avec d'autres réglages sur les
   boîtes enregistrées, sans reflasher (mêmes clés que `tools/walk_report.py`).

**Comparer d'autres modèles sur les mêmes clips** (sans la carte) :
```bash
uv run python tools/prune_clips.py --delete     # supprime les clips non marqués « done »
uv run python tools/clip_replay.py
```
Chaque modèle uint8 passe sur les images enregistrées, puis dans le code C du firmware
lui-même (`firmware/test/replay_clip.c` : détection, modèle de fond, suivi, ligne, réglages
de `app_config.h`, cadence du clip). Le script vérifie d'abord que le rejeu du modèle
déployé retrouve les comptages faits en direct par la carte, puis compare les modèles
**tous en rejeu** (modèle déployé, `edgeguard_v2`, `edgeguard_coco`, `eg_s`), chacun avec
son seuil choisi sur COCO val, avec un intervalle à 95 % (bootstrap sur les clips) de l'écart
au modèle déployé. Rapport : `results/clips_replay.json`. Enregistrer les clips avec
`tools/live_web.py --fps 2` pour avoir toutes les images.
Conditions réelles (firmware basse consommation `lp>=4` : 1 img/s quand personne n'est là,
4 img/s dès qu'une personne est détectée) : enregistrer à 4 img/s (`live_web.py --fps 4`)
puis `uv run python tools/clip_replay.py --adaptive`, qui simule ce changement de cadence
pour chaque modèle. Clips enregistrés plus vite que le PC ne suit : `--images-only`.

## 6. Recevoir les compteurs en Bluetooth

Sur l'ordinateur, s'il a le Bluetooth (`bleak` est dans `requirements.txt`) :
```bash
uv run python receiver/edgeguard_ble_web.py --demo   # test de la page sans carte
uv run python receiver/edgeguard_ble_web.py          # page sur http://127.0.0.1:8080
uv run python receiver/ble_receiver.py               # ou affichage dans le terminal
```
La page affiche les compteurs, le nombre de personnes visibles, une courbe de l'historique,
toutes les trames reçues (démarrage, passage, remise à zéro, message périodique, avec les
octets bruts, l'écart entre messages et les messages perdus) et un export CSV. Elle
reconnaît un redémarrage de la carte (numéro de message revenu à 0 avec 0/0).
Trame (8 octets après l'identifiant constructeur `0xABAA`, petit-boutiste) :
`0xAC 0x54 | seq | entrées (u16) | sorties (u16) | visibles (u8)`.
Envoyée au démarrage, à chaque passage, à la remise à zéro et toutes les 10 s.
L'application nRF52832 d'ASYGN livrée avec le kit (`40_video_numbers_ble`) doit être
présente sur le nRF.

## 7. Fonctionnement autonome et consommation

```bash
make -C firmware clean
make -C firmware all board=EVBTINY lp=5     # version basse consommation
uv run make -C firmware toflash             # écrite en flash : la carte démarre seule
firmware/build_lp.sh                        # (option) toutes les étapes lp=0..5 dans firmware/bin/lp/
```
`lp=1..5` ajoute une économie à la fois (UART/LED coupés, SRAM réduite, horloge lente pendant
la lecture caméra, 1 img/s quand personne n'est là, BLE par rafales). Avec `lp=5`, lancer
le récepteur avec `--heartbeat 30`.

Mesure au PPK2 : mode Source Meter, 2 V sur EXT_VBAT/GND (J2), **sonde débranchée**, carte
démarrant depuis la flash. Procédure complète et estimations dans [`docs/POWER.md`](docs/POWER.md).

## 8. Ré-entraîner le modèle (facultatif)

Le modèle livré dans `model/` suffit pour les étapes 3 à 7.

```bash
uv run python training/build_coco_160x120.py      # ~/edgeguard_data/processed : COCO en 160x120 gris + boîtes
unzip dataset/OWN_Dataset_71plus111_Deduplicated_Scene_Frames_160x120.zip -d ~/edgeguard_data/own
uv run python training/train_edgeguard.py --dataset ~/edgeguard_data/processed \
       --own ~/edgeguard_data/own --out runs/v3 --epochs 25 --lr 5e-4 --init model/edgeguard_v2.keras
uv run python training/export_detector_int8.py --model runs/v3/edgeguard_detector.keras \
       --images ~/edgeguard_data/processed/images/train --out model/edgeguard_v3_uint8.tflite --compile
uv run python training/gen_model_params.py model/edgeguard_v3_uint8.tflite --layout HWC_PAD8
```
puis `uv run python training/evaluate.py --model model/edgeguard_v3_uint8.tflite` pour comparer avec le modèle livré, `uv run make -C firmware nnpa bitstream=../model/edgeguard_v3_uint8.tflite.nnpa` et l'étape 4.

L'export force une quantification **uint8 par tenseur** : `nnpa-compiler` (0.2.1) ne gère
pas la quantification par canal, qui donnerait silencieusement des résultats différents sur
la carte.

### Sur une machine avec GPU : COCO complet, comparaison d'architectures et flux Aidge

[`training/gpu/`](training/gpu/README.md) entraîne le détecteur en PyTorch sur tout COCO
(environ 31 000 images avec personnes), compare 8 architectures compatibles ColibryNPU
(précision contre énergie mesurée par `nnpa-compiler`), puis applique le flot Aidge du sujet
(FP32 → quantification 8 bits → export ColibryNPU, comme l'exemple BikeCounter). Il produit
aussi le modèle uint8 pour la carte, avec le même contrat que le modèle actuel (firmware
inchangé). Mode d'emploi complet : [`training/gpu/README.md`](training/gpu/README.md).

## Limites connues

- Les personnes qui traversent de droite à gauche sont parfois détectées trop tard (déjà
  passées la ligne) et ne sont pas comptées ; une personne très proche de la caméra peut
  être prise pour un changement de lumière.
- Le modèle est entraîné surtout sur COCO et nos photos au téléphone ; un jeu d'images
  prises avec la caméra de la carte, sur le lieu final, améliorerait le comptage.
- La consommation est estimée, pas encore mesurée au PPK2.

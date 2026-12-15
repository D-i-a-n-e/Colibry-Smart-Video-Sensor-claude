# Jeu d'évaluation : 111 images de passages

111 photos de personnes qui marchent devant la caméra (3 lieux extérieurs, novembre 2026),
recadrées au format de la caméra de la carte : **160x120 en niveaux de gris (QQVGA)**.

- `images/` : les 111 images PNG ;
- `labels/` : une boîte par personne visible, au format YOLO (un fichier `.txt` par image,
  une ligne `0 cx cy w h` par personne, coordonnées normalisées entre 0 et 1 ; fichier vide =
  aucune personne).

Au total : **211 personnes**, de 0 à 4 par image (11 images sans personne).
Convention d'annotation : chaque personne visible a sa boîte, y compris les personnes assises
ou qui se chevauchent ; une personne presque entièrement sortie du cadre (seul un bras ou une
jambe visible au bord) n'est pas annotée.

**Usage : évaluation uniquement.** Le modèle est entraîné sur COCO seulement
(`training/build_coco_160x120.py`, `training/train_edgeguard.py`) ; aucune de ces images ne
sert à l'entraînement, ni au choix des réglages pendant l'entraînement, ni à la calibration de
la quantification. Les 111 images forment donc un seul jeu de test, sans découpage
entraînement / validation / test. Le nombre réel de personnes d'une image est son nombre de
boîtes.

Les noms de fichiers sont ceux des photos d'origine (date et heure de prise de vue).

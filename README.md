# reelgen — Reels Instagram d'actualité, en une commande

Tu donnes des images et un texte d'actualité. L'outil rédige le script, monte
une vidéo verticale 1080×1920 (effet Ken Burns, titres incrustés, fondus,
musique), écrit la légende avec ses hashtags, et publie le Reel sur ton compte
Instagram.

```bash
reelgen run \
  --images photos/ \
  --text depeche.txt \
  --music music/montee-news.mp3 \
  --brand "INFO ACTUS" \
  --out out/reel.mp4
```

---

## À lire avant de commencer : la musique

**L'API Instagram ne permet pas d'attacher un son sous licence du catalogue
Instagram (« sons tendance ») à un Reel publié par API.** C'est une limite de
la plateforme Meta, pas de cet outil. Le champ `audio_name` de l'API Graph
renomme seulement l'audio *original* de ta vidéo.

Concrètement, deux chemins :

| Ce que tu veux | Comment |
|---|---|
| **Tout automatique** (le cas par défaut) | La musique est un fichier audio que tu as le droit d'utiliser, muxé dans le `.mp4`. « Tendance » = ta bibliothèque locale, classée par toi dans `music/library.json`. Sans `--music`, reelgen tire au sort parmi tes 3 meilleures pistes. |
| **Un son tendance du catalogue Instagram** | `reelgen build --no-music` produit le `.mp4` muet ; tu le publies depuis l'application mobile en ajoutant l'audio à ce moment-là. Seul chemin légal et fonctionnel. |

Détails dans [`music/README.md`](music/README.md).

---

## Installation

```bash
git clone <ce-dépôt> && cd info_actus
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
pip install -e .            # facultatif : fournit la commande `reelgen`
```

Sans `pip install -e .`, remplace `reelgen` par `python -m reelgen` partout.

**ffmpeg** est requis. reelgen le cherche dans cet ordre : `$FFMPEG_BINARY`,
puis le `PATH`, puis le binaire statique de `imageio-ffmpeg` (déjà dans
`requirements.txt`) — donc `pip install -r requirements.txt` suffit en général.

**Polices** : sans police installée, le rendu retombe sur la police Pillow par
défaut, qui est laide. Dépose un `.ttf` dans `assets/fonts/` (voir le README de
ce dossier). Les polices système DejaVu / Liberation / Arial sont détectées
automatiquement.

Vérifie l'installation :

```bash
reelgen doctor
```

---

## Configuration

Deux fichiers, tous deux facultatifs :

* **`.env`** — secrets et identifiants. Copie `.env.example` et remplis.
* **`config.yaml`** — réglages visuels et éditoriaux. Copie `config.example.yaml`.

Priorité : valeurs par défaut < `config.yaml` < variables d'environnement <
options de la ligne de commande.

### Identifiants Instagram

Il te faut, côté Meta :

1. un compte Instagram **Professionnel** (Business ou Creator) ;
2. ce compte lié à une **Page Facebook** ;
3. une app Meta avec les permissions `instagram_basic`,
   `instagram_content_publish`, `pages_read_engagement`, `pages_show_list` ;
4. un **jeton d'accès longue durée**.

Puis dans `.env` :

```bash
IG_USER_ID=17841400000000000     # identifiant du compte Business, pas le @pseudo
IG_ACCESS_TOKEN=EAAG...
```

`reelgen doctor --check-instagram` interroge l'API pour valider le jeton et
afficher ton quota de publication sur 24 h.

### Hébergement de la vidéo

L'API Instagram ne reçoit pas de fichier : elle **télécharge** la vidéo depuis
une URL HTTPS publique. Choisis un backend via `HOSTING_BACKEND` :

| backend | fonctionnement | à configurer |
|---|---|---|
| `url` (défaut) | tu fournis l'URL toi-même | `--video-url https://…` |
| `s3` | envoi sur S3 + URL présignée valable 6 h | `S3_BUCKET`, `AWS_REGION`, identifiants AWS, `pip install boto3` |
| `local` | copie dans un dossier servi par ton serveur web | `LOCAL_PUBLIC_DIR`, `LOCAL_PUBLIC_BASE_URL` |

### Rédaction du script

Avec un identifiant Anthropic (`ANTHROPIC_API_KEY` dans `.env`, ou un profil
`ant auth login`), le texte est réécrit par **Claude Opus 5** : slides
percutantes, légende, hashtags pertinents. Le modèle reçoit la consigne de ne
rien inventer qui ne soit dans ta source.

Sans identifiant — ou avec `--no-llm`, ou si l'appel échoue — reelgen bascule
sur un **découpage heuristique** : une phrase par slide, hashtags dérivés des
mots fréquents. Ça marche hors ligne, c'est moins bon éditorialement, et la
bascule est signalée dans la sortie.

---

## Commandes

### `reelgen build` — générer la vidéo

```bash
reelgen build --images photos/ --text depeche.txt --out out/reel.mp4
```

Produit trois fichiers : `reel.mp4`, `reel.script.json` (les slides, réutilisable)
et `reel.caption.txt` (la légende prête à coller).

| option | effet |
|---|---|
| `--images` | fichiers, dossiers ou motifs glob. S'il y a moins d'images que de slides, elles bouclent. |
| `--text` | chemin d'un fichier, texte littéral, ou `-` pour lire l'entrée standard. |
| `--script-file` | repart d'un `script.json` existant au lieu d'appeler le modèle. |
| `--music` / `--no-music` / `--mood` | choix de la bande-son. |
| `--slides N` | nombre maximal de slides (défaut 6). |
| `--slide-duration S` | durée d'une slide (défaut 3,6 s). |
| `--transition S` | fondu enchaîné entre slides ; `0` pour des coupes franches. |
| `--brand`, `--kicker`, `--accent` | habillage : nom en haut, badge de la 1ʳᵉ slide, couleur. |
| `--instructions` | consigne éditoriale libre passée au modèle. |
| `--model`, `--effort` | modèle Claude et profondeur de réflexion. |
| `--no-llm` | force le découpage heuristique. |
| `--keep-workdir` | conserve les images intermédiaires, pour déboguer le rendu. |

### `reelgen publish` — publier une vidéo existante

```bash
reelgen publish --video out/reel.mp4 --video-url https://cdn.exemple.com/reel.mp4
```

Sans `--caption`, la légende est reprise du `reel.caption.txt` posé à côté de
la vidéo. `--dry-run` prépare tout (URL comprise) sans rien publier — à faire
au moins une fois avant la première publication réelle.

### `reelgen run` — générer puis publier

Accepte les options de `build` et de `publish`. La vidéo publiée est celle de
`--out`.

```bash
reelgen run --images photos/ --text depeche.txt --out out/reel.mp4
```

### `reelgen music` — lister la bibliothèque

### `reelgen doctor` — diagnostiquer l'installation

---

## Ce que produit le montage

Pour chaque slide : l'image est recadrée en 9:16, assombrie, animée d'un zoom
lent (alterné avant/arrière d'une slide à l'autre), et surmontée d'un calque
PNG transparent contenant la barre de progression, le nom de la marque, le
badge, le filet d'accent, le titre et le sous-titre. Les clips sont ensuite
enchaînés par fondu, puis la musique est ajoutée avec fondu d'entrée et de
sortie.

Le texte reste dans une **zone sûre** (entre 168 px du haut et 1440 px) pour ne
pas passer sous l'interface d'Instagram. Le titre réduit automatiquement sa
taille de police jusqu'à tenir en 4 lignes.

Encodage final : H.264 High/4.1, yuv420p, 30 fps, AAC 128 kb/s,
`+faststart` — conforme aux attentes d'Instagram pour les Reels.

---

## Limites connues

* **Sons tendance sous licence** : impossible par API (voir plus haut).
* **Quota de publication** : Instagram limite à 50 publications par 24 h par
  compte. `reelgen doctor --check-instagram` affiche ton usage.
* **Durée des Reels** : Instagram accepte jusqu'à 15 minutes, mais un reel
  d'actualité tient mieux entre 10 et 30 secondes — 4 à 7 slides.
* **Version de l'API Graph** : figée à `v21.0` par défaut. Si Meta déprécie
  cette version, change `IG_GRAPH_API_VERSION` dans `.env` sans toucher au code.
* **Le mode heuristique n'est pas éditorial** : il découpe des phrases telles
  quelles et devine les hashtags. Pour de la qualité publiable, configure
  `ANTHROPIC_API_KEY`.
* **Vérifie avant de publier.** L'outil peut tourner sans supervision, mais un
  reel d'actualité engage ton média : relis `reel.caption.txt` et regarde le
  `.mp4`. `--dry-run` existe pour ça.

---

## Automatiser

`build` puis `publish` sont deux commandes séparées justement pour pouvoir
insérer une relecture entre les deux. Pour un pipeline complet sans humain,
`run` fait les deux d'affilée et retourne un code de sortie non nul en cas
d'échec — utilisable tel quel dans un cron ou une CI.

```bash
# tous les matins à 8 h
0 8 * * * cd /srv/info_actus && .venv/bin/reelgen run \
  --images /srv/depots/photos-du-jour --text /srv/depots/depeche.txt \
  --out /srv/out/$(date +\%F).mp4 >> /var/log/reelgen.log 2>&1
```

---

## Tests

```bash
python -m unittest discover -s tests
```

Les tests couvrent le découpage du texte, la normalisation des hashtags et des
titres, le calcul des durées et des offsets de fondu, le rendu Pillow, et le
chemin Claude avec un client factice (aucun appel réseau).

---

## Structure

```
reelgen/
  cli.py         interface en ligne de commande
  config.py      defaults < config.yaml < environnement
  script.py      texte → slides + légende (Claude, avec repli heuristique)
  render.py      Pillow : recadrage des fonds, calques de texte
  video.py       ffmpeg : Ken Burns, incrustation, fondus, musique
  music.py       sélection de la bande-son
  hosting.py     mise à disposition du .mp4 sur une URL publique
  instagram.py   API Graph : conteneur → transcodage → publication
  ffmpeg.py      localisation et exécution du binaire
```

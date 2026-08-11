# Bibliothèque musicale

Dépose ici les fichiers audio que tu as le droit d'utiliser (`.mp3`, `.m4a`,
`.wav`, `.ogg`, `.flac`). Ils ne sont pas versionnés (voir `.gitignore`).

## Ce que « musique tendance » veut dire ici

**L'API Instagram ne permet pas d'attacher un son sous licence du catalogue
Instagram à un Reel publié par API.** Le champ `audio_name` de l'API Graph
renomme seulement l'audio *original* de ta vidéo ; il ne sélectionne pas une
piste du catalogue. C'est une limite de la plateforme, pas de cet outil.

Deux options selon ce que tu veux :

1. **Tout automatique (par défaut).** La musique est un fichier de cette
   bibliothèque, muxé dans le `.mp4`. Le classement « tendance » est celui que
   tu maintiens toi-même dans `library.json` via `trending_rank`. Quand aucune
   musique n'est passée en `--music`, reelgen prend au hasard une des 3
   meilleures pistes (filtrées par `--mood` si tu en donnes une).

2. **Son tendance du catalogue Instagram.** Génère la vidéo muette
   (`reelgen build --no-music`), récupère le `.mp4`, puis publie depuis
   l'application mobile Instagram en ajoutant l'audio tendance à ce moment-là.
   C'est le seul chemin légal et fonctionnel pour la musique sous licence.

## library.json

Fichier optionnel qui enrichit les pistes. Copie `library.example.json` en
`library.json` et adapte :

| champ           | rôle                                                          |
|-----------------|---------------------------------------------------------------|
| `file`          | nom du fichier dans ce dossier (obligatoire)                   |
| `title`         | titre affiché par `reelgen music`                              |
| `artist`        | interprète                                                     |
| `mood`          | ambiance, filtrée par `--mood` (ex. `serieux`, `energique`)    |
| `trending_rank` | 1 = la plus « tendance » ; sert au tirage automatique          |
| `license`       | note à toi-même sur les droits (non utilisée par le code)      |

## Où trouver des pistes utilisables

Cherche des catalogues explicitement libres de droits pour un usage commercial
sur les réseaux sociaux, et conserve la preuve de licence dans le champ
`license`. Même libre de droits, une piste demande souvent une attribution :
mets-la dans la légende.

"""Sélection de la bande-son.

Important : l'API Instagram (Graph API / Content Publishing) ne permet **pas**
d'attacher un son sous licence du catalogue Instagram (« sons tendance ») à un
Reel publié par API. La musique doit donc être un fichier audio que tu as le
droit d'utiliser, muxé dans la vidéo. « Tendance » est ici géré par une
bibliothèque locale que tu classes toi-même (voir music/library.json).

Pour utiliser un son tendance du catalogue Instagram, il faut passer par
l'application mobile : publie la vidéo sans musique, puis ajoute l'audio depuis
l'app (`reelgen build` sans `--music` te donne le .mp4 prêt à importer).
"""

from __future__ import annotations

import json
import random
from dataclasses import dataclass
from pathlib import Path

AUDIO_EXTENSIONS = {".mp3", ".m4a", ".aac", ".wav", ".ogg", ".flac"}
MANIFEST_NAME = "library.json"


class MusicError(RuntimeError):
    """Aucune piste utilisable pour la demande."""


@dataclass
class Track:
    path: Path
    title: str = ""
    artist: str = ""
    mood: str = ""
    trending_rank: int | None = None
    license: str = ""

    @property
    def label(self) -> str:
        base = self.title or self.path.stem
        return f"{base} — {self.artist}" if self.artist else base


def _load_manifest(library: Path) -> dict[str, dict]:
    manifest = library / MANIFEST_NAME
    if not manifest.is_file():
        return {}
    try:
        data = json.loads(manifest.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise MusicError(f"{manifest} est un JSON invalide : {exc}") from exc
    entries = data.get("tracks", data) if isinstance(data, dict) else data
    result: dict[str, dict] = {}
    for entry in entries or []:
        if isinstance(entry, dict) and entry.get("file"):
            result[str(entry["file"])] = entry
    return result


def load_library(library: str | Path) -> list[Track]:
    """Liste les pistes disponibles, enrichies par library.json si présent."""
    root = Path(library)
    if not root.is_dir():
        return []

    manifest = _load_manifest(root)
    tracks: list[Track] = []
    for path in sorted(root.iterdir()):
        if path.suffix.lower() not in AUDIO_EXTENSIONS or not path.is_file():
            continue
        meta = manifest.get(path.name, {})
        rank = meta.get("trending_rank")
        tracks.append(
            Track(
                path=path,
                title=meta.get("title", ""),
                artist=meta.get("artist", ""),
                mood=str(meta.get("mood", "")).lower(),
                trending_rank=int(rank) if isinstance(rank, (int, str)) and str(rank).isdigit() else None,
                license=meta.get("license", ""),
            )
        )
    return tracks


def select_track(
    library: str | Path,
    *,
    explicit: str | Path | None = None,
    mood: str = "",
    seed: int | None = None,
) -> Track | None:
    """Retourne la piste à utiliser.

    - `explicit` : chemin fourni par l'utilisateur, prioritaire.
    - sinon : meilleure piste « tendance » de la bibliothèque, filtrée par ambiance.
    - sinon : None (la vidéo sera muette, et l'appelant doit le signaler).
    """
    if explicit:
        path = Path(explicit)
        if not path.is_file():
            raise MusicError(f"Fichier audio introuvable : {path}")
        if path.suffix.lower() not in AUDIO_EXTENSIONS:
            raise MusicError(
                f"Extension audio non gérée : {path.suffix} "
                f"(attendu : {', '.join(sorted(AUDIO_EXTENSIONS))})"
            )
        return Track(path=path, title=path.stem)

    tracks = load_library(library)
    if not tracks:
        return None

    if mood:
        filtered = [t for t in tracks if t.mood == mood.lower()]
        if filtered:
            tracks = filtered

    ranked = [t for t in tracks if t.trending_rank is not None]
    if ranked:
        ranked.sort(key=lambda t: t.trending_rank)  # type: ignore[arg-type,return-value]
        top = ranked[: min(3, len(ranked))]
        rng = random.Random(seed)
        return rng.choice(top)

    rng = random.Random(seed)
    return rng.choice(tracks)

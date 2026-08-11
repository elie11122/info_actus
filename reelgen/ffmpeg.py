"""Localisation et exécution de ffmpeg."""

from __future__ import annotations

import os
import shutil
import subprocess
from functools import lru_cache


class FFmpegError(RuntimeError):
    """ffmpeg est absent, ou une commande ffmpeg a échoué."""


@lru_cache(maxsize=1)
def ffmpeg_binary() -> str:
    """Retourne le chemin de ffmpeg.

    Ordre : $FFMPEG_BINARY, puis le PATH, puis le binaire statique fourni par
    imageio-ffmpeg s'il est installé.
    """
    explicit = os.getenv("FFMPEG_BINARY")
    if explicit:
        if not (os.path.isfile(explicit) and os.access(explicit, os.X_OK)):
            raise FFmpegError(f"FFMPEG_BINARY pointe vers un binaire inutilisable : {explicit}")
        return explicit

    found = shutil.which("ffmpeg")
    if found:
        return found

    try:
        import imageio_ffmpeg

        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception as exc:  # pragma: no cover - dépend de l'environnement
        raise FFmpegError(
            "ffmpeg introuvable. Installe-le (apt install ffmpeg / brew install ffmpeg), "
            "ou `pip install imageio-ffmpeg`, ou définis FFMPEG_BINARY."
        ) from exc


def run(args: list[str], *, quiet: bool = True) -> None:
    """Lance ffmpeg avec les arguments donnés (sans le nom du binaire)."""
    cmd = [ffmpeg_binary(), "-hide_banner", "-nostdin", "-y"]
    if quiet:
        cmd += ["-loglevel", "error"]
    cmd += args

    proc = subprocess.run(cmd, capture_output=True, text=True)
    if proc.returncode != 0:
        tail = (proc.stderr or proc.stdout or "").strip().splitlines()[-25:]
        raise FFmpegError(
            "ffmpeg a échoué (code {}).\nCommande : {}\n{}".format(
                proc.returncode, " ".join(cmd), "\n".join(tail)
            )
        )


def version() -> str:
    proc = subprocess.run(
        [ffmpeg_binary(), "-version"], capture_output=True, text=True
    )
    return (proc.stdout or "").splitlines()[0] if proc.stdout else "inconnue"

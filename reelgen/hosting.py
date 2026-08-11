"""Exposition de la vidéo sur une URL publique.

L'API Instagram ne reçoit pas de fichier : elle télécharge la vidéo depuis une
URL HTTPS publiquement accessible. Trois backends :

  url    — tu fournis toi-même l'URL (`--video-url`) ; rien n'est envoyé.
  s3     — envoi sur Amazon S3, puis URL présignée (valide quelques heures).
  local  — copie dans un dossier servi par ton serveur web.
"""

from __future__ import annotations

import mimetypes
import shutil
import uuid
from pathlib import Path

from .config import Config


class HostingError(RuntimeError):
    """Impossible de produire une URL publique pour la vidéo."""


def resolve_public_url(
    video: str | Path,
    cfg: Config,
    *,
    explicit_url: str = "",
    expires: int = 6 * 3600,
    log=print,
) -> str:
    video = Path(video)
    if not video.is_file():
        raise HostingError(f"Vidéo introuvable : {video}")

    backend = (cfg.hosting.backend or "url").lower()

    if explicit_url:
        return explicit_url

    if backend == "url":
        raise HostingError(
            "HOSTING_BACKEND=url : passe l'URL publique de la vidéo avec --video-url, "
            "ou configure le backend s3 / local."
        )

    if backend == "s3":
        return _upload_s3(video, cfg, expires=expires, log=log)

    if backend == "local":
        return _copy_local(video, cfg, log=log)

    raise HostingError(f"Backend d'hébergement inconnu : {backend!r} (url | s3 | local)")


def _upload_s3(video: Path, cfg: Config, *, expires: int, log) -> str:
    try:
        import boto3
    except ImportError as exc:
        raise HostingError("Backend s3 : `pip install boto3` requis.") from exc

    bucket = cfg.hosting.s3_bucket
    if not bucket:
        raise HostingError("Backend s3 : S3_BUCKET n'est pas défini.")

    prefix = (cfg.hosting.s3_prefix or "").lstrip("/")
    key = f"{prefix}{uuid.uuid4().hex}-{video.name}"
    content_type = mimetypes.guess_type(video.name)[0] or "video/mp4"

    session_kwargs = {"region_name": cfg.hosting.aws_region} if cfg.hosting.aws_region else {}
    client = boto3.client("s3", **session_kwargs)

    log(f"  envoi vers s3://{bucket}/{key}")
    client.upload_file(
        str(video), bucket, key, ExtraArgs={"ContentType": content_type}
    )
    url = client.generate_presigned_url(
        "get_object", Params={"Bucket": bucket, "Key": key}, ExpiresIn=expires
    )
    return url


def _copy_local(video: Path, cfg: Config, *, log) -> str:
    directory = cfg.hosting.local_dir
    base_url = (cfg.hosting.local_base_url or "").rstrip("/")
    if not directory or not base_url:
        raise HostingError(
            "Backend local : LOCAL_PUBLIC_DIR et LOCAL_PUBLIC_BASE_URL doivent être définis."
        )

    target_dir = Path(directory)
    target_dir.mkdir(parents=True, exist_ok=True)
    name = f"{uuid.uuid4().hex}-{video.name}"
    target = target_dir / name
    shutil.copy2(video, target)
    log(f"  copié dans {target}")
    return f"{base_url}/{name}"

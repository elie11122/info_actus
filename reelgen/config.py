"""Chargement de la configuration : defaults < config.yaml < variables d'environnement."""

from __future__ import annotations

import os
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

try:  # optionnel : sans dotenv, on lit simplement os.environ
    from dotenv import load_dotenv
except ImportError:  # pragma: no cover
    def load_dotenv(*_args, **_kwargs):
        return False

try:
    import yaml
except ImportError:  # pragma: no cover
    yaml = None


DEFAULT_BOLD_FONTS = [
    "assets/fonts/Inter-Bold.ttf",
    "assets/fonts/Montserrat-Bold.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
    "/usr/share/fonts/truetype/freefont/FreeSansBold.ttf",
    "/System/Library/Fonts/Supplemental/Arial Bold.ttf",
    "/System/Library/Fonts/Helvetica.ttc",
    "C:/Windows/Fonts/arialbd.ttf",
]

DEFAULT_REGULAR_FONTS = [
    "assets/fonts/Inter-Regular.ttf",
    "assets/fonts/Montserrat-Regular.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
    "/usr/share/fonts/truetype/freefont/FreeSans.ttf",
    "/System/Library/Fonts/Supplemental/Arial.ttf",
    "C:/Windows/Fonts/arial.ttf",
]


@dataclass
class VideoConfig:
    width: int = 1080
    height: int = 1920
    fps: int = 30
    slide_duration: float = 3.6
    transition: float = 0.5
    zoom: float = 1.14
    crf: int = 20
    preset: str = "veryfast"


@dataclass
class BrandConfig:
    name: str = ""
    accent: str = "#E8464A"
    kicker: str = "ACTU"
    dim: float = 0.28


@dataclass
class FontConfig:
    bold: list[str] = field(default_factory=lambda: list(DEFAULT_BOLD_FONTS))
    regular: list[str] = field(default_factory=lambda: list(DEFAULT_REGULAR_FONTS))


@dataclass
class AudioConfig:
    volume: float = 0.85
    fade_in: float = 0.8
    fade_out: float = 1.8
    library: str = "music"


@dataclass
class ScriptConfig:
    model: str = "claude-opus-5"
    effort: str = "medium"
    max_slides: int = 6
    language: str = "fr"
    hashtags: int = 12


@dataclass
class InstagramConfig:
    ig_user_id: str = ""
    access_token: str = ""
    api_version: str = "v21.0"
    share_to_feed: bool = True
    thumb_offset_ms: int = 800


@dataclass
class HostingConfig:
    backend: str = "url"  # url | s3 | local
    s3_bucket: str = ""
    s3_prefix: str = "reels/"
    aws_region: str = ""
    local_dir: str = ""
    local_base_url: str = ""


@dataclass
class Config:
    video: VideoConfig = field(default_factory=VideoConfig)
    brand: BrandConfig = field(default_factory=BrandConfig)
    fonts: FontConfig = field(default_factory=FontConfig)
    audio: AudioConfig = field(default_factory=AudioConfig)
    script: ScriptConfig = field(default_factory=ScriptConfig)
    instagram: InstagramConfig = field(default_factory=InstagramConfig)
    hosting: HostingConfig = field(default_factory=HostingConfig)
    anthropic_api_key: str = ""
    root: Path = field(default_factory=Path.cwd)


def _apply(section: Any, values: dict | None) -> None:
    """Écrase les champs d'une dataclass avec un dict YAML, en ignorant les clés inconnues."""
    if not values:
        return
    known = {f for f in section.__dataclass_fields__}
    for key, value in values.items():
        if key in known and value is not None:
            setattr(section, key, value)


def _env_bool(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None or raw == "":
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on", "oui"}


def load_config(config_path: str | os.PathLike | None = None) -> Config:
    """Construit la configuration effective.

    Ordre de priorité croissant : valeurs par défaut, puis config.yaml,
    puis les variables d'environnement (dont .env).
    """
    load_dotenv()

    cfg = Config()

    path = Path(config_path) if config_path else Path("config.yaml")
    if path.exists():
        if yaml is None:
            raise RuntimeError(
                f"{path} existe mais PyYAML n'est pas installé (pip install PyYAML)."
            )
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        _apply(cfg.video, data.get("video"))
        _apply(cfg.brand, data.get("brand"))
        _apply(cfg.audio, data.get("audio"))
        _apply(cfg.script, data.get("script"))
        _apply(cfg.instagram, data.get("instagram"))
        _apply(cfg.hosting, data.get("hosting"))
        fonts = data.get("fonts") or {}
        # Les polices déclarées passent devant les chemins système par défaut.
        if fonts.get("bold"):
            cfg.fonts.bold = list(fonts["bold"]) + DEFAULT_BOLD_FONTS
        if fonts.get("regular"):
            cfg.fonts.regular = list(fonts["regular"]) + DEFAULT_REGULAR_FONTS

    cfg.anthropic_api_key = os.getenv("ANTHROPIC_API_KEY", "")

    cfg.instagram.ig_user_id = os.getenv("IG_USER_ID", cfg.instagram.ig_user_id)
    cfg.instagram.access_token = os.getenv("IG_ACCESS_TOKEN", cfg.instagram.access_token)
    cfg.instagram.api_version = os.getenv(
        "IG_GRAPH_API_VERSION", cfg.instagram.api_version
    )
    cfg.instagram.share_to_feed = _env_bool(
        "IG_SHARE_TO_FEED", cfg.instagram.share_to_feed
    )

    cfg.hosting.backend = os.getenv("HOSTING_BACKEND", cfg.hosting.backend)
    cfg.hosting.s3_bucket = os.getenv("S3_BUCKET", cfg.hosting.s3_bucket)
    cfg.hosting.s3_prefix = os.getenv("S3_PREFIX", cfg.hosting.s3_prefix)
    cfg.hosting.aws_region = os.getenv("AWS_REGION", cfg.hosting.aws_region)
    cfg.hosting.local_dir = os.getenv("LOCAL_PUBLIC_DIR", cfg.hosting.local_dir)
    cfg.hosting.local_base_url = os.getenv(
        "LOCAL_PUBLIC_BASE_URL", cfg.hosting.local_base_url
    )

    return cfg


def with_overrides(cfg: Config, **kwargs) -> Config:
    """Retourne une copie de la config avec des champs racine remplacés."""
    return replace(cfg, **kwargs)

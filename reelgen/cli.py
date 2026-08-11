"""Interface en ligne de commande de reelgen."""

from __future__ import annotations

import argparse
import glob as globlib
import json
import os
import sys
from pathlib import Path

from . import ffmpeg, music as music_mod, render
from .config import Config, load_config
from .hosting import HostingError, resolve_public_url
from .instagram import InstagramError, InstagramPublisher
from .script import ReelScript, Slide, build_script, credentials_available
from .video import build_reel, pair_images, total_duration

IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp", ".bmp", ".tif", ".tiff"}


# --------------------------------------------------------------------------- #
# Utilitaires
# --------------------------------------------------------------------------- #

def info(msg: str) -> None:
    print(msg, flush=True)


def warn(msg: str) -> None:
    print(f"  ! {msg}", file=sys.stderr, flush=True)


def fail(msg: str) -> int:
    print(f"\nErreur : {msg}", file=sys.stderr, flush=True)
    return 1


def expand_images(patterns: list[str]) -> list[Path]:
    """Développe fichiers, dossiers et motifs glob en une liste d'images."""
    found: list[Path] = []
    for pattern in patterns:
        path = Path(pattern)
        if path.is_dir():
            found += sorted(
                p for p in path.iterdir() if p.suffix.lower() in IMAGE_EXTENSIONS
            )
        elif path.is_file():
            found.append(path)
        else:
            matches = sorted(Path(p) for p in globlib.glob(pattern))
            found += [p for p in matches if p.suffix.lower() in IMAGE_EXTENSIONS]

    seen: list[Path] = []
    for p in found:
        if p not in seen:
            seen.append(p)
    return seen


def read_text_arg(value: str, label: str) -> str:
    """Accepte soit un chemin de fichier, soit le texte littéral."""
    if not value:
        return ""
    path = Path(value)
    if path.is_file():
        return path.read_text(encoding="utf-8")
    if value.strip() == "-":
        return sys.stdin.read()
    if len(value) < 260 and not value.strip().count(" "):
        warn(f"{label} : « {value} » ressemble à un chemin mais le fichier n'existe pas ; "
             "traité comme du texte brut.")
    return value


def apply_cli_overrides(cfg: Config, args) -> Config:
    if getattr(args, "slide_duration", None):
        cfg.video.slide_duration = args.slide_duration
    if getattr(args, "transition", None) is not None:
        cfg.video.transition = args.transition
    if getattr(args, "fps", None):
        cfg.video.fps = args.fps
    if getattr(args, "brand", None) is not None:
        cfg.brand.name = args.brand
    if getattr(args, "accent", None):
        cfg.brand.accent = args.accent
    if getattr(args, "kicker", None) is not None:
        cfg.brand.kicker = args.kicker
    if getattr(args, "slides", None):
        cfg.script.max_slides = args.slides
    if getattr(args, "model", None):
        cfg.script.model = args.model
    if getattr(args, "effort", None):
        cfg.script.effort = args.effort
    return cfg


# --------------------------------------------------------------------------- #
# Étapes partagées
# --------------------------------------------------------------------------- #

def make_script(cfg: Config, args) -> ReelScript:
    if getattr(args, "script_file", None):
        data = json.loads(Path(args.script_file).read_text(encoding="utf-8"))
        slides = [
            Slide(
                title=s["title"],
                subtitle=s.get("subtitle", ""),
                duration=float(s.get("duration") or cfg.video.slide_duration),
            )
            for s in data["slides"]
        ]
        return ReelScript(
            slides=slides,
            caption=data.get("caption", ""),
            hashtags=data.get("hashtags", []),
            source="fichier",
        )

    text = read_text_arg(args.text, "--text")
    if not text.strip():
        raise ValueError("Le texte d'actualité est vide (--text).")

    info("→ Rédaction du script…")
    script = build_script(
        text,
        api_key=cfg.anthropic_api_key,
        use_llm=not args.no_llm,
        on_fallback=lambda reason: warn(
            f"Claude indisponible ({reason}) — découpage heuristique du texte."
        ),
        model=cfg.script.model,
        effort=cfg.script.effort,
        max_slides=cfg.script.max_slides,
        hashtag_count=cfg.script.hashtags,
        slide_duration=cfg.video.slide_duration,
        extra_instructions=getattr(args, "instructions", "") or "",
    )
    info(f"  {len(script.slides)} slides ({script.source})")
    return script


def choose_music(cfg: Config, args) -> Path | None:
    if getattr(args, "no_music", False):
        return None
    track = music_mod.select_track(
        cfg.audio.library,
        explicit=getattr(args, "music", None),
        mood=getattr(args, "mood", "") or "",
    )
    if track is None:
        warn(
            "Aucune musique fournie et bibliothèque locale vide → vidéo muette. "
            "Ajoute un fichier dans music/ ou utilise --music. "
            "(Les sons tendance sous licence Instagram s'ajoutent depuis l'app, pas par API.)"
        )
        return None
    info(f"→ Musique : {track.label}")
    return track.path


def write_sidecars(script: ReelScript, output: Path) -> None:
    script_path = output.with_suffix(".script.json")
    caption_path = output.with_suffix(".caption.txt")
    script_path.write_text(
        json.dumps(script.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8"
    )
    caption_path.write_text(script.full_caption(), encoding="utf-8")
    info(f"  script  : {script_path}")
    info(f"  légende : {caption_path}")


# --------------------------------------------------------------------------- #
# Commandes
# --------------------------------------------------------------------------- #

def cmd_build(args) -> int:
    cfg = apply_cli_overrides(load_config(args.config), args)

    images = expand_images(args.images)
    if not images:
        return fail("Aucune image trouvée avec --images.")
    info(f"→ {len(images)} image(s)")

    script = make_script(cfg, args)
    track = choose_music(cfg, args)

    output = Path(args.out)
    info("→ Montage vidéo…")
    result = build_reel(
        images,
        script,
        output,
        cfg,
        music=track,
        keep_workdir=args.keep_workdir,
        log=info,
    )

    info(f"\n✓ Reel généré : {result.path} ({result.duration:.1f} s, {result.slides} slides)")
    write_sidecars(script, output)
    return 0


def cmd_preview(args) -> int:
    cfg = apply_cli_overrides(load_config(args.config), args)

    images = expand_images(args.images)
    if not images:
        return fail("Aucune image trouvée avec --images.")
    info(f"→ {len(images)} image(s)")

    script = make_script(cfg, args)
    outdir = Path(args.out)
    outdir.mkdir(parents=True, exist_ok=True)

    info("→ Rendu des aperçus…")
    paired = pair_images(images, len(script.slides))
    for index, (slide, source) in enumerate(zip(script.slides, paired)):
        target = render.render_slide_preview(
            source,
            outdir / f"slide_{index + 1:02d}.jpg",
            width=args.width,
            size=(cfg.video.width, cfg.video.height),
            dim=cfg.brand.dim,
            title=slide.title,
            subtitle=slide.subtitle,
            index=index,
            total=len(script.slides),
            accent=cfg.brand.accent,
            brand=cfg.brand.name,
            kicker=cfg.brand.kicker,
            bold_fonts=cfg.fonts.bold,
            regular_fonts=cfg.fonts.regular,
        )
        duration = slide.duration or cfg.video.slide_duration
        info(f"  {index + 1}. {slide.title}")
        if slide.subtitle:
            info(f"     {slide.subtitle}")
        info(f"     {target.name} · {source.name} · {duration:g} s")

    script_path = outdir / "script.json"
    script_path.write_text(
        json.dumps(script.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8"
    )
    total = total_duration(
        [s.duration or cfg.video.slide_duration for s in script.slides],
        cfg.video.transition,
    )
    info(f"\n✓ {len(script.slides)} aperçus dans {outdir} — vidéo estimée à {total:.1f} s")
    info(f"  script : {script_path}")
    info("\nCorrige le script.json si besoin, puis monte avec :")
    info(f"  reelgen build --images {' '.join(str(p) for p in args.images)} "
         f"--script-file {script_path} --out out/reel.mp4")
    return 0


def cmd_publish(args) -> int:
    cfg = load_config(args.config)
    video = Path(args.video)
    if not video.is_file():
        return fail(f"Vidéo introuvable : {video}")

    caption = read_text_arg(args.caption, "--caption") if args.caption else ""
    if not caption:
        sidecar = video.with_suffix(".caption.txt")
        if sidecar.is_file():
            caption = sidecar.read_text(encoding="utf-8")
            info(f"→ Légende reprise de {sidecar}")

    info("→ Mise à disposition de la vidéo…")
    try:
        url = resolve_public_url(video, cfg, explicit_url=args.video_url, log=info)
    except HostingError as exc:
        return fail(str(exc))
    info(f"  URL : {url}")

    if args.dry_run:
        info("\n(dry-run) Rien n'a été publié. Légende qui aurait été utilisée :\n")
        info(caption or "(vide)")
        return 0

    try:
        publisher = InstagramPublisher(
            cfg.instagram.ig_user_id,
            cfg.instagram.access_token,
            api_version=cfg.instagram.api_version,
        )
        info("→ Publication sur Instagram…")
        result = publisher.publish_reel(
            url,
            caption,
            share_to_feed=cfg.instagram.share_to_feed,
            thumb_offset_ms=cfg.instagram.thumb_offset_ms,
            audio_name=args.audio_name or "",
            timeout=args.timeout,
            log=info,
        )
    except InstagramError as exc:
        return fail(str(exc))

    info(f"\n✓ Publié — media_id {result.media_id}")
    if result.permalink:
        info(f"  {result.permalink}")
    return 0


def cmd_run(args) -> int:
    code = cmd_build(args)
    if code != 0:
        return code
    info("")
    return cmd_publish(args)


def cmd_music(args) -> int:
    cfg = load_config(args.config)
    tracks = music_mod.load_library(cfg.audio.library)
    if not tracks:
        info(f"Bibliothèque vide : {cfg.audio.library}/ (voir music/README.md)")
        return 0
    info(f"{len(tracks)} piste(s) dans {cfg.audio.library}/\n")
    for track in tracks:
        rank = f"#{track.trending_rank}" if track.trending_rank is not None else "—"
        mood = track.mood or "—"
        info(f"  {rank:>4}  {mood:<12}  {track.label}   [{track.path.name}]")
    return 0


def cmd_web(args) -> int:
    try:
        from . import webapp
    except ImportError as exc:
        return fail(
            f"L'interface web nécessite Flask (pip install flask) — {exc}"
        )

    token = args.token or os.getenv("REELGEN_WEB_TOKEN", "")
    try:
        webapp.serve(
            host=args.host,
            port=args.port,
            config_path=args.config,
            workdir=args.workdir,
            token=token,
            debug=args.debug,
        )
    except SystemExit as exc:
        return fail(str(exc))
    return 0


def cmd_doctor(args) -> int:
    cfg = load_config(args.config)
    can_build = True
    publish_problems: list[str] = []

    info("— Montage vidéo —")
    try:
        info(f"  ffmpeg         : {ffmpeg.version()}")
    except ffmpeg.FFmpegError as exc:
        can_build = False
        info(f"  ffmpeg         : ABSENT — {exc}")

    try:
        import PIL

        info(f"  Pillow         : {PIL.__version__}")
    except ImportError:
        can_build = False
        info("  Pillow         : ABSENT (pip install Pillow)")

    bold = render.available_font(cfg.fonts.bold)
    regular = render.available_font(cfg.fonts.regular)
    info(f"  police titres  : {bold or 'AUCUNE — rendu dégradé, voir assets/fonts/README.md'}")
    info(f"  police texte   : {regular or 'AUCUNE — rendu dégradé'}")

    tracks = music_mod.load_library(cfg.audio.library)
    info(f"  musiques       : {len(tracks)} dans {cfg.audio.library}/")

    info("\n— Rédaction du script —")
    if credentials_available(cfg.anthropic_api_key):
        info(f"  Claude         : actif ({cfg.script.model}, effort {cfg.script.effort})")
    else:
        info("  Claude         : aucun identifiant → découpage heuristique du texte")

    info("\n— Publication Instagram —")
    for label, value in (
        ("IG_USER_ID", cfg.instagram.ig_user_id),
        ("IG_ACCESS_TOKEN", cfg.instagram.access_token),
    ):
        if value:
            info(f"  {label:<15}: défini")
        else:
            publish_problems.append(f"{label} absent")
            info(f"  {label:<15}: ABSENT")
    info(f"  {'API Graph':<15}: {cfg.instagram.api_version}")

    backend = cfg.hosting.backend
    info(f"  {'hébergement':<15}: {backend}")
    if backend == "s3" and not cfg.hosting.s3_bucket:
        publish_problems.append("S3_BUCKET absent")
    if backend == "local" and not (cfg.hosting.local_dir and cfg.hosting.local_base_url):
        publish_problems.append("LOCAL_PUBLIC_DIR / LOCAL_PUBLIC_BASE_URL absents")
    if backend == "url":
        info("  " + " " * 15 + "  (il faudra passer --video-url à la publication)")

    if cfg.instagram.ig_user_id and cfg.instagram.access_token and args.check_instagram:
        try:
            publisher = InstagramPublisher(
                cfg.instagram.ig_user_id,
                cfg.instagram.access_token,
                api_version=cfg.instagram.api_version,
            )
            limit = publisher.publishing_limit()
            info(f"  {'quota 24 h':<15}: {json.dumps(limit, ensure_ascii=False)}")
        except InstagramError as exc:
            publish_problems.append(str(exc))
            info(f"  {'quota 24 h':<15}: échec — {exc}")

    info("")
    info(f"Montage      : {'prêt' if can_build else 'BLOQUÉ (voir ci-dessus)'}")
    info(
        "Publication  : "
        + ("prête" if not publish_problems else "non configurée — " + " ; ".join(publish_problems))
    )
    return 0 if can_build else 1


# --------------------------------------------------------------------------- #
# Parseur
# --------------------------------------------------------------------------- #

def add_build_args(
    p: argparse.ArgumentParser,
    *,
    out_default: str = "out/reel.mp4",
    out_help: str = "Fichier .mp4 de sortie.",
) -> None:
    p.add_argument(
        "--images", nargs="+", required=True,
        help="Images de fond : fichiers, dossiers ou motifs glob.",
    )
    p.add_argument(
        "--text", default="",
        help="Texte d'actualité : chemin d'un fichier, texte littéral, ou '-' pour stdin.",
    )
    p.add_argument(
        "--script-file", default="",
        help="Réutilise un script.json déjà généré au lieu d'appeler le modèle.",
    )
    p.add_argument("--out", default=out_default, help=out_help)
    p.add_argument("--music", default="", help="Fichier audio à utiliser.")
    p.add_argument("--mood", default="", help="Ambiance recherchée dans la bibliothèque.")
    p.add_argument("--no-music", action="store_true", help="Générer une vidéo muette.")
    p.add_argument("--slides", type=int, help="Nombre maximal de slides.")
    p.add_argument("--slide-duration", type=float, help="Durée d'une slide, en secondes.")
    p.add_argument("--transition", type=float, help="Durée du fondu entre slides (0 = coupe).")
    p.add_argument("--fps", type=int, help="Images par seconde.")
    p.add_argument("--brand", help="Texte de marque affiché en haut.")
    p.add_argument("--accent", help="Couleur d'accent, ex. #E8464A.")
    p.add_argument("--kicker", help="Badge de la première slide, ex. ACTU.")
    p.add_argument("--model", help="Modèle Claude (défaut : claude-opus-5).")
    p.add_argument("--effort", choices=["low", "medium", "high", "xhigh", "max"])
    p.add_argument("--instructions", default="", help="Consigne éditoriale supplémentaire.")
    p.add_argument("--no-llm", action="store_true", help="Ne pas appeler Claude.")
    p.add_argument("--keep-workdir", action="store_true", help="Conserver les fichiers intermédiaires.")


def add_publish_args(p: argparse.ArgumentParser, *, with_video: bool) -> None:
    if with_video:
        p.add_argument("--video", required=True, help="Fichier .mp4 à publier.")
    p.add_argument("--caption", default="", help="Légende : fichier ou texte littéral.")
    p.add_argument("--video-url", default="", help="URL publique déjà disponible pour la vidéo.")
    p.add_argument("--audio-name", default="", help="Nom donné à l'audio original du Reel.")
    p.add_argument("--timeout", type=int, default=600, help="Attente max du transcodage (s).")
    p.add_argument("--dry-run", action="store_true", help="Tout préparer sans publier.")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="reelgen",
        description="Génère un Reel Instagram à partir d'images et d'un texte d'actualité, "
                    "puis le publie.",
    )
    parser.add_argument("--config", default="", help="Chemin d'un config.yaml.")
    sub = parser.add_subparsers(dest="command", required=True)

    p_build = sub.add_parser("build", help="Générer la vidéo seulement.")
    add_build_args(p_build)
    p_build.set_defaults(func=cmd_build)

    p_prev = sub.add_parser(
        "preview",
        help="Rendre une image fixe par slide, sans monter la vidéo.",
    )
    add_build_args(
        p_prev,
        out_default="out/preview",
        out_help="Dossier où écrire les aperçus et le script.json.",
    )
    p_prev.add_argument("--width", type=int, default=540, help="Largeur des aperçus, en pixels.")
    p_prev.set_defaults(func=cmd_preview)

    p_pub = sub.add_parser("publish", help="Publier une vidéo déjà générée.")
    add_publish_args(p_pub, with_video=True)
    p_pub.set_defaults(func=cmd_publish)

    p_run = sub.add_parser("run", help="Générer puis publier.")
    add_build_args(p_run)
    add_publish_args(p_run, with_video=False)
    p_run.set_defaults(func=cmd_run)

    p_web = sub.add_parser("web", help="Lancer l'interface web locale.")
    p_web.add_argument("--host", default="127.0.0.1", help="Adresse d'écoute.")
    p_web.add_argument("--port", type=int, default=5000, help="Port d'écoute.")
    p_web.add_argument("--workdir", default="out/web", help="Dossier des reels générés.")
    p_web.add_argument(
        "--token", default="",
        help="Jeton d'accès partagé. Obligatoire si --host n'est pas local.",
    )
    p_web.add_argument("--debug", action="store_true", help="Mode debug Flask.")
    p_web.set_defaults(func=cmd_web)

    p_music = sub.add_parser("music", help="Lister la bibliothèque musicale.")
    p_music.set_defaults(func=cmd_music)

    p_doctor = sub.add_parser("doctor", help="Vérifier l'installation et la configuration.")
    p_doctor.add_argument(
        "--check-instagram", action="store_true",
        help="Interroger l'API Graph pour valider le jeton.",
    )
    p_doctor.set_defaults(func=cmd_doctor)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    # `run` réutilise cmd_publish, qui attend args.video.
    if args.command == "run":
        args.video = args.out

    try:
        return args.func(args)
    except KeyboardInterrupt:
        return fail("interrompu.")
    except (ffmpeg.FFmpegError, render.RenderError, music_mod.MusicError, ValueError) as exc:
        return fail(str(exc))


if __name__ == "__main__":
    raise SystemExit(main())

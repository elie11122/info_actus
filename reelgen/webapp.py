"""Interface web locale pour reelgen.

Sert un formulaire (images, texte, musique, habillage), lance le montage dans
un thread, affiche l'avancement, puis propose de relire la légende et de
publier sur Instagram.

Sécurité : l'application écoute sur 127.0.0.1 par défaut et n'a pas de compte
utilisateur. Elle peut publier sur ton compte Instagram : ne l'expose pas sur
un réseau sans définir un jeton (`--token` ou REELGEN_WEB_TOKEN), ce que
`serve()` impose dès que l'écoute n'est pas locale.
"""

from __future__ import annotations

import json
import secrets
import shutil
import threading
import time
import traceback
import uuid
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from flask import (
    Flask,
    abort,
    jsonify,
    redirect,
    render_template,
    request,
    send_file,
    session,
    url_for,
)
from werkzeug.utils import secure_filename

from . import ffmpeg, music as music_mod, render
from .config import Config, load_config
from .hosting import HostingError, resolve_public_url
from .instagram import InstagramError, InstagramPublisher
from .script import ReelScript, Slide, build_script, credentials_available
from .video import build_reel

IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp", ".bmp", ".tif", ".tiff"}
MAX_UPLOAD_BYTES = 400 * 1024 * 1024
LOOPBACK_HOSTS = {"127.0.0.1", "localhost", "::1"}


# --------------------------------------------------------------------------- #
# Suivi des travaux
# --------------------------------------------------------------------------- #

@dataclass
class Job:
    id: str
    kind: str  # "build" ou "publish"
    status: str = "en attente"  # en attente | en cours | terminé | erreur
    log: list[str] = field(default_factory=list)
    error: str = ""
    result: dict = field(default_factory=dict)
    created_at: str = field(default_factory=lambda: datetime.now().isoformat(timespec="seconds"))

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "kind": self.kind,
            "status": self.status,
            "log": list(self.log),
            "error": self.error,
            "result": self.result,
            "finished": self.status in {"terminé", "erreur"},
        }


class JobStore:
    """Registre en mémoire des travaux, protégé par un verrou."""

    def __init__(self):
        self._jobs: dict[str, Job] = {}
        self._lock = threading.Lock()

    def create(self, kind: str, job_id: str | None = None) -> Job:
        job = Job(id=job_id or uuid.uuid4().hex[:12], kind=kind)
        with self._lock:
            self._jobs[job.id] = job
        return job

    def get(self, job_id: str) -> Job | None:
        with self._lock:
            return self._jobs.get(job_id)

    def all(self) -> list[Job]:
        with self._lock:
            return sorted(self._jobs.values(), key=lambda j: j.created_at, reverse=True)


@dataclass
class Draft:
    """Un reel en préparation : script rédigé, aperçus rendus, pas encore monté."""

    id: str
    directory: Path
    images: list[Path]
    text: str
    cfg: Config
    options: dict
    music: Path | None = None
    script: ReelScript | None = None
    # Index dans `images` de la photo affectée à chaque slide.
    slide_images: list[int] = field(default_factory=list)
    # Incrémentée à chaque rendu : sert à casser le cache navigateur des vignettes.
    revision: int = 0

    def image_index_at(self, index: int) -> int:
        if index < len(self.slide_images):
            return self.slide_images[index] % len(self.images)
        return index % len(self.images)

    def image_for(self, index: int) -> Path:
        return self.images[self.image_index_at(index)]

    def build_images(self) -> list[Path]:
        """Une image par slide, dans l'ordre, pour le montage."""
        return [self.image_for(i) for i in range(len(self.script.slides))]


class DraftStore:
    def __init__(self):
        self._drafts: dict[str, Draft] = {}
        self._lock = threading.Lock()

    def put(self, draft: Draft) -> Draft:
        with self._lock:
            self._drafts[draft.id] = draft
        return draft

    def get(self, draft_id: str) -> Draft | None:
        with self._lock:
            return self._drafts.get(draft_id)


# --------------------------------------------------------------------------- #
# Lecture du formulaire
# --------------------------------------------------------------------------- #

def _as_float(raw: str, default: float) -> float:
    try:
        return float(raw)
    except (TypeError, ValueError):
        return default


def _as_int(raw: str, default: int) -> int:
    try:
        return int(raw)
    except (TypeError, ValueError):
        return default


def config_from_form(cfg: Config, form) -> Config:
    """Applique les réglages du formulaire à la configuration (modifiée sur place)."""
    cfg.video.slide_duration = _as_float(form.get("slide_duration"), cfg.video.slide_duration)
    cfg.video.transition = _as_float(form.get("transition"), cfg.video.transition)
    cfg.script.max_slides = _as_int(form.get("slides"), cfg.script.max_slides)
    if form.get("brand") is not None:
        cfg.brand.name = form.get("brand", "").strip()
    if form.get("kicker") is not None:
        cfg.brand.kicker = form.get("kicker", "").strip()
    if form.get("accent"):
        cfg.brand.accent = form.get("accent").strip()
    if form.get("effort"):
        cfg.script.effort = form["effort"]
    return cfg


def save_uploads(files, directory: Path) -> list[Path]:
    """Enregistre les images envoyées et retourne leurs chemins, dans l'ordre."""
    directory.mkdir(parents=True, exist_ok=True)
    saved: list[Path] = []
    for index, storage in enumerate(files):
        if not storage or not storage.filename:
            continue
        name = secure_filename(storage.filename) or f"image{index}.jpg"
        suffix = Path(name).suffix.lower()
        if suffix not in IMAGE_EXTENSIONS:
            raise ValueError(
                f"« {storage.filename} » n'est pas une image gérée "
                f"({', '.join(sorted(IMAGE_EXTENSIONS))})."
            )
        target = directory / f"{index:02d}-{name}"
        storage.save(target)
        saved.append(target)
    if not saved:
        raise ValueError("Aucune image n'a été envoyée.")
    return saved


def save_music(storage, directory: Path) -> Path:
    name = secure_filename(storage.filename) or "musique.mp3"
    suffix = Path(name).suffix.lower()
    if suffix not in music_mod.AUDIO_EXTENSIONS:
        raise ValueError(
            f"« {storage.filename} » n'est pas un fichier audio géré "
            f"({', '.join(sorted(music_mod.AUDIO_EXTENSIONS))})."
        )
    directory.mkdir(parents=True, exist_ok=True)
    target = directory / name
    storage.save(target)
    return target


PREVIEW_WIDTH = 380


def render_previews(draft: Draft) -> None:
    """Rend une image fixe par slide, telle qu'elle apparaîtra au montage."""
    cfg = draft.cfg
    out = draft.directory / "preview"
    shutil.rmtree(out, ignore_errors=True)
    total = len(draft.script.slides)
    for index, slide in enumerate(draft.script.slides):
        render.render_slide_preview(
            draft.image_for(index),
            out / f"slide_{index:02d}.jpg",
            width=PREVIEW_WIDTH,
            size=(cfg.video.width, cfg.video.height),
            dim=cfg.brand.dim,
            title=slide.title,
            subtitle=slide.subtitle,
            index=index,
            total=total,
            accent=cfg.brand.accent,
            brand=cfg.brand.name,
            kicker=cfg.brand.kicker,
            bold_fonts=cfg.fonts.bold,
            regular_fonts=cfg.fonts.regular,
        )
    draft.revision += 1


def apply_edits(draft: Draft, form) -> None:
    """Applique les corrections du formulaire d'aperçu au script du brouillon.

    Les slides supprimées disparaissent, les autres sont réordonnées selon le
    champ « position ». Lève ValueError si tout a été supprimé.
    """
    entries: list[tuple[float, Slide, int]] = []
    for index in range(len(draft.script.slides)):
        if form.get(f"delete_{index}") == "on":
            continue
        title = (form.get(f"title_{index}") or "").strip()
        if not title:
            continue
        slide = Slide(
            title=title,
            subtitle=(form.get(f"subtitle_{index}") or "").strip(),
            duration=max(1.2, _as_float(form.get(f"duration_{index}"), draft.cfg.video.slide_duration)),
        )
        position = _as_float(form.get(f"position_{index}"), index + 1)
        image_index = _as_int(form.get(f"image_{index}"), draft.image_index_at(index))
        entries.append((position, slide, image_index % len(draft.images)))

    if not entries:
        raise ValueError("Il faut garder au moins une slide.")

    entries.sort(key=lambda item: item[0])
    draft.script.slides = [slide for _, slide, _ in entries]
    draft.slide_images = [image for _, _, image in entries]


def resolve_music(cfg: Config, form, uploaded: Path | None) -> Path | None:
    mode = form.get("music_mode", "library")
    if mode == "none":
        return None
    if mode == "upload":
        if uploaded is None:
            raise ValueError("Mode « fichier importé » choisi mais aucun fichier envoyé.")
        return uploaded
    track = music_mod.select_track(
        cfg.audio.library,
        explicit=form.get("library_track") or None,
        mood=form.get("mood", ""),
    )
    return track.path if track else None


# --------------------------------------------------------------------------- #
# Application
# --------------------------------------------------------------------------- #

def create_app(
    *, config_path: str = "", workdir: str = "out/web", token: str = ""
) -> Flask:
    app = Flask(__name__)
    app.config["MAX_CONTENT_LENGTH"] = MAX_UPLOAD_BYTES
    app.secret_key = secrets.token_hex(16)

    root = Path(workdir).resolve()
    root.mkdir(parents=True, exist_ok=True)
    jobs = JobStore()
    drafts = DraftStore()

    def base_config() -> Config:
        # Rechargée à chaque requête : modifier .env ou config.yaml ne demande
        # pas de redémarrer le serveur.
        return load_config(config_path or None)

    # -- authentification facultative par jeton partagé ---------------------

    @app.before_request
    def _check_token():
        if not token:
            return None
        if request.endpoint in {"login", "static"}:
            return None
        if session.get("authenticated"):
            return None
        if request.args.get("token") == token:
            session["authenticated"] = True
            return None
        return redirect(url_for("login", next=request.path))

    @app.route("/login", methods=["GET", "POST"])
    def login():
        if not token:
            return redirect(url_for("index"))
        error = ""
        if request.method == "POST":
            if secrets.compare_digest(request.form.get("token", ""), token):
                session["authenticated"] = True
                return redirect(request.args.get("next") or url_for("index"))
            error = "Jeton incorrect."
        return render_template("login.html", error=error)

    # -- pages ---------------------------------------------------------------

    @app.route("/")
    def index():
        cfg = base_config()
        tracks = music_mod.load_library(cfg.audio.library)
        moods = sorted({t.mood for t in tracks if t.mood})
        return render_template(
            "index.html",
            cfg=cfg,
            tracks=tracks,
            moods=moods,
            llm_ready=credentials_available(cfg.anthropic_api_key),
            ffmpeg_ready=_ffmpeg_ready(),
            jobs=[j for j in jobs.all() if j.kind == "build"][:8],
        )

    def _collect_submission(directory: Path):
        """Lit le formulaire commun à l'aperçu et au montage direct."""
        run_cfg = base_config()
        images = save_uploads(request.files.getlist("images"), directory / "images")

        text = (request.form.get("text") or "").strip()
        text_file = request.files.get("text_file")
        if text_file and text_file.filename:
            text = text_file.read().decode("utf-8", errors="replace").strip()
        if not text:
            raise ValueError("Le texte d'actualité est vide.")

        uploaded_music = None
        music_file = request.files.get("music_file")
        if music_file and music_file.filename:
            uploaded_music = save_music(music_file, directory / "audio")

        config_from_form(run_cfg, request.form)
        track = resolve_music(run_cfg, request.form, uploaded_music)
        options = {
            "use_llm": request.form.get("no_llm") != "on",
            "instructions": (request.form.get("instructions") or "").strip(),
        }
        return run_cfg, images, text, track, options

    @app.route("/preview", methods=["POST"])
    def create_preview():
        draft_id = uuid.uuid4().hex[:12]
        directory = root / draft_id
        job = jobs.create("preview", job_id=f"{draft_id}-preview")

        try:
            run_cfg, images, text, track, options = _collect_submission(directory)
        except ValueError as exc:
            job.status = "erreur"
            job.error = str(exc)
            return redirect(url_for("draft_page", draft_id=draft_id))

        draft = drafts.put(
            Draft(
                id=draft_id,
                directory=directory,
                images=images,
                text=text,
                cfg=run_cfg,
                options=options,
                music=track,
            )
        )
        threading.Thread(target=_run_preview, args=(job, draft), daemon=True).start()
        return redirect(url_for("draft_page", draft_id=draft_id))

    @app.route("/drafts/<draft_id>")
    def draft_page(draft_id: str):
        job = jobs.get(f"{draft_id}-preview")
        if job is None:
            abort(404)
        draft = drafts.get(draft_id)
        return render_template(
            "draft.html",
            job=job,
            draft=draft,
            cfg=draft.cfg if draft else base_config(),
            notice=request.args.get("notice", ""),
        )

    @app.route("/drafts/<draft_id>/slides/<int:index>.jpg")
    def draft_slide(draft_id: str, index: int):
        return _send_artifact(
            root, draft_id, f"preview/slide_{index:02d}.jpg", "image/jpeg"
        )

    @app.route("/drafts/<draft_id>/update", methods=["POST"])
    def update_draft(draft_id: str):
        draft = drafts.get(draft_id)
        if draft is None or draft.script is None:
            abort(404)
        try:
            apply_edits(draft, request.form)
            render_previews(draft)
        except (ValueError, render.RenderError) as exc:
            return redirect(url_for("draft_page", draft_id=draft_id, notice=str(exc)))
        return redirect(url_for("draft_page", draft_id=draft_id))

    @app.route("/drafts/<draft_id>/regenerate", methods=["POST"])
    def regenerate_draft(draft_id: str):
        draft = drafts.get(draft_id)
        if draft is None:
            abort(404)
        job = jobs.create("preview", job_id=f"{draft_id}-preview")
        draft.slide_images = []
        threading.Thread(target=_run_preview, args=(job, draft), daemon=True).start()
        return redirect(url_for("draft_page", draft_id=draft_id))

    @app.route("/drafts/<draft_id>/build", methods=["POST"])
    def build_draft(draft_id: str):
        draft = drafts.get(draft_id)
        if draft is None or draft.script is None:
            abort(404)
        try:
            apply_edits(draft, request.form)
        except ValueError as exc:
            return redirect(url_for("draft_page", draft_id=draft_id, notice=str(exc)))

        job = jobs.create("build", job_id=draft_id)
        threading.Thread(
            target=_run_build,
            args=(
                job,
                draft.cfg,
                draft.build_images(),
                draft.text,
                draft.music,
                draft.directory,
                draft.options,
            ),
            kwargs={"script": draft.script},
            daemon=True,
        ).start()
        return redirect(url_for("job_page", job_id=job.id))

    @app.route("/jobs", methods=["POST"])
    def create_job():
        job = jobs.create("build")
        job_dir = root / job.id

        try:
            run_cfg, images, text, track, options = _collect_submission(job_dir)
        except ValueError as exc:
            job.status = "erreur"
            job.error = str(exc)
            return redirect(url_for("job_page", job_id=job.id))

        threading.Thread(
            target=_run_build,
            args=(job, run_cfg, images, text, track, job_dir, options),
            daemon=True,
        ).start()
        return redirect(url_for("job_page", job_id=job.id))

    @app.route("/jobs/<job_id>")
    def job_page(job_id: str):
        job = jobs.get(job_id)
        if job is None:
            abort(404)
        cfg = base_config()
        publish_job = jobs.get(f"{job_id}-pub")
        return render_template(
            "job.html",
            job=job,
            cfg=cfg,
            publish_job=publish_job,
            needs_url=cfg.hosting.backend == "url",
            ig_ready=bool(cfg.instagram.ig_user_id and cfg.instagram.access_token),
        )

    @app.route("/api/jobs/<job_id>")
    def job_status(job_id: str):
        job = jobs.get(job_id)
        if job is None:
            abort(404)
        payload = job.to_dict()
        publish_job = jobs.get(f"{job_id}-pub")
        payload["publish"] = publish_job.to_dict() if publish_job else None
        return jsonify(payload)

    @app.route("/jobs/<job_id>/video")
    def job_video(job_id: str):
        return _send_artifact(root, job_id, "reel.mp4", "video/mp4")

    @app.route("/jobs/<job_id>/download")
    def job_download(job_id: str):
        return _send_artifact(root, job_id, "reel.mp4", "video/mp4", as_attachment=True)

    @app.route("/jobs/<job_id>/publish", methods=["POST"])
    def publish(job_id: str):
        job = jobs.get(job_id)
        if job is None or job.status != "terminé":
            abort(404)

        existing = jobs.get(f"{job_id}-pub")
        if existing and existing.status in {"en attente", "en cours"}:
            return redirect(url_for("job_page", job_id=job_id))

        cfg = base_config()
        pub = jobs.create("publish", job_id=f"{job_id}-pub")
        caption = request.form.get("caption", "")
        video = Path(job.result["video"])

        # La légende relue par l'utilisateur remplace celle générée.
        video.with_suffix(".caption.txt").write_text(caption, encoding="utf-8")

        thread = threading.Thread(
            target=_run_publish,
            args=(
                pub,
                cfg,
                video,
                caption,
                request.form.get("video_url", "").strip(),
                request.form.get("dry_run") == "on",
                request.form.get("audio_name", "").strip(),
            ),
            daemon=True,
        )
        thread.start()
        return redirect(url_for("job_page", job_id=job_id))

    return app


def _ffmpeg_ready() -> bool:
    try:
        ffmpeg.ffmpeg_binary()
        return True
    except ffmpeg.FFmpegError:
        return False


def _send_artifact(root: Path, job_id: str, name: str, mimetype: str, *, as_attachment=False):
    """Sert un fichier du dossier de travail, en refusant toute évasion de chemin."""
    safe_id = secure_filename(job_id)
    path = (root / safe_id / name).resolve()
    if not str(path).startswith(str(root)) or not path.is_file():
        abort(404)
    return send_file(
        path,
        mimetype=mimetype,
        as_attachment=as_attachment,
        download_name=f"reel-{safe_id}.mp4",
        conditional=True,
    )


# --------------------------------------------------------------------------- #
# Exécution en arrière-plan
# --------------------------------------------------------------------------- #

def _write_script(job: Job, cfg: Config, text: str, options: dict) -> ReelScript:
    log = job.log.append
    log("Rédaction du script…")
    script = build_script(
        text,
        api_key=cfg.anthropic_api_key,
        use_llm=options["use_llm"],
        on_fallback=lambda reason: log(f"Claude indisponible ({reason}) — découpage heuristique."),
        model=cfg.script.model,
        effort=cfg.script.effort,
        max_slides=cfg.script.max_slides,
        hashtag_count=cfg.script.hashtags,
        slide_duration=cfg.video.slide_duration,
        extra_instructions=options["instructions"],
    )
    log(f"{len(script.slides)} slides ({script.source})")
    return script


def _run_preview(job: Job, draft: Draft) -> None:
    """Rédige le script puis rend une image fixe par slide. Pas de ffmpeg."""
    log = job.log.append
    job.status = "en cours"
    try:
        log(f"{len(draft.images)} image(s) reçue(s)")
        draft.script = _write_script(job, draft.cfg, draft.text, draft.options)
        if not draft.slide_images:
            draft.slide_images = [
                i % len(draft.images) for i in range(len(draft.script.slides))
            ]
        log("Rendu des aperçus…")
        render_previews(draft)
        job.result = {
            "slides": len(draft.script.slides),
            "source": draft.script.source,
        }
        job.status = "terminé"
        log("Aperçu prêt.")
    except Exception as exc:
        job.status = "erreur"
        job.error = f"{type(exc).__name__}: {exc}"
        log(job.error)
        traceback.print_exc()


def _run_build(
    job: Job,
    cfg: Config,
    images: list[Path],
    text: str,
    music: Path | None,
    job_dir: Path,
    options: dict,
    script: ReelScript | None = None,
) -> None:
    log = job.log.append
    job.status = "en cours"
    started = time.monotonic()
    try:
        log(f"{len(images)} image(s) reçue(s)")
        if script is None:
            script = _write_script(job, cfg, text, options)
        else:
            log(f"{len(script.slides)} slides validées à l'aperçu")

        if music:
            log(f"Musique : {music.name}")
        else:
            log("Aucune musique — la vidéo sera muette.")

        log("Montage vidéo…")
        output = job_dir / "reel.mp4"
        result = build_reel(images, script, output, cfg, music=music, log=log)

        output.with_suffix(".caption.txt").write_text(
            script.full_caption(), encoding="utf-8"
        )
        output.with_suffix(".script.json").write_text(
            json.dumps(script.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8"
        )

        job.result = {
            "video": str(result.path),
            "duration": round(result.duration, 1),
            "slides": result.slides,
            "caption": script.full_caption(),
            "script": script.to_dict(),
            "source": script.source,
        }
        job.status = "terminé"
        log(f"Terminé en {time.monotonic() - started:.0f} s.")
    except Exception as exc:  # le thread ne doit jamais mourir en silence
        job.status = "erreur"
        job.error = f"{type(exc).__name__}: {exc}"
        job.log.append(job.error)
        traceback.print_exc()


def _run_publish(
    job: Job,
    cfg: Config,
    video: Path,
    caption: str,
    video_url: str,
    dry_run: bool,
    audio_name: str,
) -> None:
    log = job.log.append
    job.status = "en cours"
    try:
        log("Mise à disposition de la vidéo…")
        url = resolve_public_url(video, cfg, explicit_url=video_url, log=log)
        log(f"URL : {url}")

        if dry_run:
            job.result = {"dry_run": True, "url": url, "caption": caption}
            job.status = "terminé"
            log("Simulation : rien n'a été publié.")
            return

        publisher = InstagramPublisher(
            cfg.instagram.ig_user_id,
            cfg.instagram.access_token,
            api_version=cfg.instagram.api_version,
        )
        log("Publication sur Instagram…")
        result = publisher.publish_reel(
            url,
            caption,
            share_to_feed=cfg.instagram.share_to_feed,
            thumb_offset_ms=cfg.instagram.thumb_offset_ms,
            audio_name=audio_name,
            log=log,
        )
        job.result = {
            "dry_run": False,
            "media_id": result.media_id,
            "permalink": result.permalink,
        }
        job.status = "terminé"
        log("Publié.")
    except (HostingError, InstagramError) as exc:
        job.status = "erreur"
        job.error = str(exc)
        log(job.error)
    except Exception as exc:
        job.status = "erreur"
        job.error = f"{type(exc).__name__}: {exc}"
        log(job.error)
        traceback.print_exc()


# --------------------------------------------------------------------------- #
# Lancement
# --------------------------------------------------------------------------- #

def serve(
    *,
    host: str = "127.0.0.1",
    port: int = 5000,
    config_path: str = "",
    workdir: str = "out/web",
    token: str = "",
    debug: bool = False,
) -> None:
    if host not in LOOPBACK_HOSTS and not token:
        raise SystemExit(
            f"Refus d'écouter sur {host} sans jeton : l'interface peut publier sur ton "
            "compte Instagram. Ajoute --token <secret> (ou REELGEN_WEB_TOKEN), "
            "ou garde --host 127.0.0.1."
        )

    app = create_app(config_path=config_path, workdir=workdir, token=token)
    print(f"reelgen — interface web sur http://{host}:{port}")
    if token:
        print("Jeton d'accès requis (défini via --token / REELGEN_WEB_TOKEN).")
    app.run(host=host, port=port, debug=debug, threaded=True)

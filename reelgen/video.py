"""Assemblage vidéo : effet Ken Burns, incrustation du texte, transitions, musique."""

from __future__ import annotations

import shutil
from dataclasses import dataclass
from pathlib import Path

from . import ffmpeg, render
from .config import Config
from .script import ReelScript


@dataclass
class BuildResult:
    path: Path
    duration: float
    slides: int
    music: Path | None
    workdir: Path


def pair_images(images: list[str | Path], count: int) -> list[Path]:
    """Associe une image à chaque slide, en bouclant si les images manquent."""
    paths = [Path(p) for p in images]
    if not paths:
        raise ValueError("Au moins une image est nécessaire.")
    return [paths[i % len(paths)] for i in range(count)]


def total_duration(durations: list[float], transition: float) -> float:
    """Durée finale : somme des clips moins le recouvrement des fondus."""
    overlap = max(0, len(durations) - 1) * max(0.0, transition)
    return max(0.5, sum(durations) - overlap)


def _zoompan_filter(
    *, frames: int, zoom: float, fps: int, width: int, height: int, zoom_in: bool
) -> str:
    zmax = max(1.001, zoom)
    step = (zmax - 1.0) / max(1, frames)
    if zoom_in:
        expr = f"min(zoom+{step:.6f},{zmax:.4f})"
    else:
        expr = f"if(eq(on,0),{zmax:.4f},max(zoom-{step:.6f},1.0))"
    return (
        f"zoompan=z='{expr}'"
        f":x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)'"
        f":d={frames}:s={width}x{height}:fps={fps},setsar=1"
    )


def _build_clip(
    *,
    background: Path,
    overlay: Path,
    dest: Path,
    duration: float,
    cfg: Config,
    zoom_in: bool,
) -> Path:
    v = cfg.video
    frames = max(2, int(round(duration * v.fps)))
    fade_in = min(0.4, duration / 4)
    fade_out = min(0.35, duration / 4)

    chain = (
        f"[0:v]{_zoompan_filter(frames=frames, zoom=v.zoom, fps=v.fps, width=v.width, height=v.height, zoom_in=zoom_in)}[bg];"
        f"[1:v]format=rgba,"
        f"fade=t=in:st=0:d={fade_in:.3f}:alpha=1,"
        f"fade=t=out:st={max(0.0, duration - fade_out):.3f}:d={fade_out:.3f}:alpha=1[tx];"
        f"[bg][tx]overlay=0:0:format=auto,format=yuv420p[v]"
    )

    ffmpeg.run(
        [
            "-i", str(background),
            "-loop", "1", "-t", f"{duration:.3f}", "-i", str(overlay),
            "-filter_complex", chain,
            "-map", "[v]",
            "-t", f"{duration:.3f}",
            "-r", str(v.fps),
            "-c:v", "libx264",
            "-preset", v.preset,
            "-crf", str(v.crf),
            "-pix_fmt", "yuv420p",
            str(dest),
        ]
    )
    return dest


def _video_chain(durations: list[float], transition: float) -> str:
    """Chaîne xfade (ou concat si pas de transition) reliant tous les clips."""
    n = len(durations)
    if n == 1:
        return "[0:v]null[v]"

    if transition <= 0:
        inputs = "".join(f"[{i}:v]" for i in range(n))
        return f"{inputs}concat=n={n}:v=1:a=0[v]"

    parts = []
    acc = durations[0]
    current = "[0:v]"
    for i in range(1, n):
        offset = max(0.0, acc - transition)
        label = "[v]" if i == n - 1 else f"[vx{i}]"
        parts.append(
            f"{current}[{i}:v]xfade=transition=fade:duration={transition:.3f}"
            f":offset={offset:.3f}{label}"
        )
        current = label
        acc = acc + durations[i] - transition
    return ";".join(parts)


def _audio_chain(index: int, total: float, cfg: Config) -> str:
    a = cfg.audio
    fade_out_start = max(0.0, total - a.fade_out)
    return (
        f"[{index}:a]atrim=0:{total:.3f},asetpts=N/SR/TB,"
        f"afade=t=in:st=0:d={a.fade_in:.3f},"
        f"afade=t=out:st={fade_out_start:.3f}:d={a.fade_out:.3f},"
        f"volume={a.volume},aformat=sample_fmts=fltp:sample_rates=44100:channel_layouts=stereo[a]"
    )


def build_reel(
    images: list[str | Path],
    script: ReelScript,
    output: str | Path,
    cfg: Config,
    *,
    music: str | Path | None = None,
    workdir: str | Path | None = None,
    keep_workdir: bool = False,
    log=print,
) -> BuildResult:
    """Produit le fichier .mp4 final à partir des images et du script."""
    output = Path(output)
    output.parent.mkdir(parents=True, exist_ok=True)

    work = Path(workdir) if workdir else output.parent / f".{output.stem}_work"
    if work.exists():
        shutil.rmtree(work)
    work.mkdir(parents=True, exist_ok=True)

    v = cfg.video
    slides = script.slides
    sources = pair_images(images, len(slides))

    clips: list[Path] = []
    durations: list[float] = []

    for i, (slide, source) in enumerate(zip(slides, sources)):
        log(f"  slide {i + 1}/{len(slides)} — {slide.title[:60]}")
        bg = render.prepare_background(
            source,
            work / f"bg_{i:02d}.jpg",
            size=(v.width, v.height),
            dim=cfg.brand.dim,
        )
        overlay = render.render_overlay(
            work / f"tx_{i:02d}.png",
            title=slide.title,
            subtitle=slide.subtitle,
            index=i,
            total=len(slides),
            size=(v.width, v.height),
            accent=cfg.brand.accent,
            brand=cfg.brand.name,
            kicker=cfg.brand.kicker,
            bold_fonts=cfg.fonts.bold,
            regular_fonts=cfg.fonts.regular,
        )
        duration = max(1.2, float(slide.duration or v.slide_duration))
        clips.append(
            _build_clip(
                background=bg,
                overlay=overlay,
                dest=work / f"clip_{i:02d}.mp4",
                duration=duration,
                cfg=cfg,
                zoom_in=(i % 2 == 0),
            )
        )
        durations.append(duration)

    transition = min(v.transition, min(durations) / 2) if len(durations) > 1 else 0.0
    total = total_duration(durations, transition)

    args: list[str] = []
    for clip in clips:
        args += ["-i", str(clip)]

    chains = [_video_chain(durations, transition)]
    maps = ["-map", "[v]"]

    music_path = Path(music) if music else None
    if music_path:
        args += ["-stream_loop", "-1", "-i", str(music_path)]
        chains.append(_audio_chain(len(clips), total, cfg))
        maps += ["-map", "[a]", "-c:a", "aac", "-b:a", "128k", "-ar", "44100"]
    else:
        maps += ["-an"]

    log(f"  montage final ({total:.1f} s)…")
    ffmpeg.run(
        args
        + ["-filter_complex", ";".join(chains)]
        + maps
        + [
            "-t", f"{total:.3f}",
            "-r", str(v.fps),
            "-c:v", "libx264",
            "-profile:v", "high",
            "-level", "4.1",
            "-preset", v.preset,
            "-crf", str(v.crf),
            "-pix_fmt", "yuv420p",
            "-movflags", "+faststart",
            str(output),
        ]
    )

    if not keep_workdir:
        shutil.rmtree(work, ignore_errors=True)

    return BuildResult(
        path=output,
        duration=total,
        slides=len(slides),
        music=music_path,
        workdir=work,
    )

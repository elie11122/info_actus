"""Rendu Pillow : préparation des images de fond et des calques de texte."""

from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageDraw, ImageEnhance, ImageFilter, ImageFont

MARGIN = 80
TEXT_BASELINE = 1440  # bas du bloc de texte (zone sûre au-dessus de l'UI Instagram)
SCRIM_START = 780


class RenderError(RuntimeError):
    """Une image source est illisible, ou aucune police n'est disponible."""


# --------------------------------------------------------------------------- #
# Polices
# --------------------------------------------------------------------------- #

def load_font(candidates: list[str], size: int) -> ImageFont.FreeTypeFont:
    """Charge la première police disponible parmi les chemins fournis."""
    for path in candidates:
        try:
            return ImageFont.truetype(path, size)
        except (OSError, ValueError):
            continue
    try:
        return ImageFont.load_default(size=size)
    except TypeError:  # Pillow < 9.2 n'accepte pas `size`
        return ImageFont.load_default()


def available_font(candidates: list[str]) -> str | None:
    for path in candidates:
        if Path(path).is_file():
            return path
    return None


# --------------------------------------------------------------------------- #
# Couleurs
# --------------------------------------------------------------------------- #

def hex_to_rgb(value: str) -> tuple[int, int, int]:
    raw = (value or "").strip().lstrip("#")
    if len(raw) == 3:
        raw = "".join(c * 2 for c in raw)
    if len(raw) != 6:
        return (232, 70, 74)
    try:
        return tuple(int(raw[i : i + 2], 16) for i in (0, 2, 4))  # type: ignore[return-value]
    except ValueError:
        return (232, 70, 74)


# --------------------------------------------------------------------------- #
# Image de fond
# --------------------------------------------------------------------------- #

def prepare_background(
    source: str | Path,
    dest: str | Path,
    *,
    size: tuple[int, int],
    dim: float = 0.28,
    upscale: float = 1.5,
) -> Path:
    """Recadre l'image au format vertical et l'assombrit légèrement.

    L'image est rendue plus grande que la cible (`upscale`) pour que le zoom
    Ken Burns appliqué ensuite par ffmpeg reste net.
    """
    try:
        img = Image.open(source)
        img.load()
    except Exception as exc:
        raise RenderError(f"Image illisible : {source} ({exc})") from exc

    img = img.convert("RGB")
    target_w = int(size[0] * upscale)
    target_h = int(size[1] * upscale)

    # Fond flouté pour les images qui ne couvrent pas le cadre après recadrage.
    canvas = _cover(img, (target_w, target_h))

    if dim > 0:
        canvas = ImageEnhance.Brightness(canvas).enhance(max(0.0, 1.0 - dim))

    dest = Path(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    canvas.save(dest, "JPEG", quality=94)
    return dest


def _cover(img: Image.Image, size: tuple[int, int]) -> Image.Image:
    """Redimensionne en couvrant le cadre, puis recadre au centre."""
    tw, th = size
    iw, ih = img.size
    scale = max(tw / iw, th / ih)
    new = img.resize((max(1, round(iw * scale)), max(1, round(ih * scale))), Image.LANCZOS)
    left = (new.width - tw) // 2
    top = (new.height - th) // 2
    return new.crop((left, top, left + tw, top + th))


def make_blurred_pad(img: Image.Image, size: tuple[int, int]) -> Image.Image:
    """Variante « contain » : image entière centrée sur un fond flouté."""
    background = _cover(img, size).filter(ImageFilter.GaussianBlur(40))
    foreground = img.copy()
    foreground.thumbnail(size, Image.LANCZOS)
    offset = ((size[0] - foreground.width) // 2, (size[1] - foreground.height) // 2)
    background.paste(foreground, offset)
    return background


# --------------------------------------------------------------------------- #
# Calque de texte
# --------------------------------------------------------------------------- #

def wrap_text(text: str, font: ImageFont.FreeTypeFont, max_width: int) -> list[str]:
    """Retour à la ligne mot à mot en fonction de la largeur rendue."""
    words = (text or "").split()
    if not words:
        return []
    lines: list[str] = []
    current = words[0]
    for word in words[1:]:
        candidate = f"{current} {word}"
        if font.getlength(candidate) <= max_width:
            current = candidate
        else:
            lines.append(current)
            current = word
    lines.append(current)
    return lines


def fit_text(
    text: str,
    candidates: list[str],
    *,
    max_width: int,
    max_lines: int,
    start_size: int,
    min_size: int,
) -> tuple[ImageFont.FreeTypeFont, list[str]]:
    """Réduit la taille de police jusqu'à ce que le texte tienne en `max_lines`."""
    size = start_size
    font = load_font(candidates, size)
    lines = wrap_text(text, font, max_width)
    while len(lines) > max_lines and size > min_size:
        size -= 4
        font = load_font(candidates, size)
        lines = wrap_text(text, font, max_width)
    return font, lines[:max_lines]


def _vertical_gradient(size: tuple[int, int], start_y: int, max_alpha: int) -> Image.Image:
    """Voile noir dégradé, transparent en haut, opaque en bas."""
    w, h = size
    mask = Image.new("L", (1, h), 0)
    pixels = []
    span = max(1, h - start_y)
    for y in range(h):
        if y < start_y:
            pixels.append(0)
        else:
            ratio = (y - start_y) / span
            pixels.append(int(max_alpha * (ratio**1.35)))
    mask.putdata(pixels)
    mask = mask.resize((w, h))
    layer = Image.new("RGBA", (w, h), (0, 0, 0, 255))
    layer.putalpha(mask)
    return layer


def _rounded_badge(
    draw: ImageDraw.ImageDraw,
    xy: tuple[int, int],
    text: str,
    font: ImageFont.FreeTypeFont,
    color: tuple[int, int, int],
) -> int:
    """Dessine un badge arrondi et retourne sa hauteur."""
    pad_x, pad_y = 22, 12
    tw = int(font.getlength(text))
    th = font.size
    x, y = xy
    draw.rounded_rectangle(
        (x, y, x + tw + 2 * pad_x, y + th + 2 * pad_y),
        radius=(th + 2 * pad_y) // 2,
        fill=color + (255,),
    )
    draw.text((x + pad_x, y + pad_y - 2), text, font=font, fill=(255, 255, 255, 255))
    return th + 2 * pad_y


def _progress_bar(
    draw: ImageDraw.ImageDraw,
    *,
    width: int,
    index: int,
    total: int,
    y: int,
    color: tuple[int, int, int],
) -> None:
    if total <= 1:
        return
    gap = 8
    usable = width - 2 * MARGIN - gap * (total - 1)
    seg = usable / total
    for i in range(total):
        x0 = MARGIN + i * (seg + gap)
        fill = color + (255,) if i <= index else (255, 255, 255, 70)
        draw.rounded_rectangle((x0, y, x0 + seg, y + 6), radius=3, fill=fill)


def render_overlay(
    dest: str | Path,
    *,
    title: str,
    subtitle: str = "",
    index: int = 0,
    total: int = 1,
    size: tuple[int, int] = (1080, 1920),
    accent: str = "#E8464A",
    brand: str = "",
    kicker: str = "",
    bold_fonts: list[str] | None = None,
    regular_fonts: list[str] | None = None,
) -> Path:
    """Génère le PNG transparent (texte + habillage) superposé à la vidéo."""
    bold_fonts = bold_fonts or []
    regular_fonts = regular_fonts or []
    w, h = size
    accent_rgb = hex_to_rgb(accent)

    layer = Image.new("RGBA", size, (0, 0, 0, 0))
    layer.alpha_composite(_vertical_gradient(size, SCRIM_START, 225))
    draw = ImageDraw.Draw(layer)

    # Habillage haut : barre de progression, marque, badge.
    _progress_bar(draw, width=w, index=index, total=total, y=168, color=accent_rgb)

    cursor_y = 206
    if brand:
        brand_font = load_font(bold_fonts, 30)
        draw.text(
            (MARGIN, cursor_y),
            brand.upper(),
            font=brand_font,
            fill=(255, 255, 255, 235),
        )
        cursor_y += 52

    if kicker and index == 0:
        badge_font = load_font(bold_fonts, 30)
        _rounded_badge(draw, (MARGIN, cursor_y), kicker.upper(), badge_font, accent_rgb)

    # Bloc de texte, ancré par le bas.
    max_width = w - 2 * MARGIN
    title_font, title_lines = fit_text(
        title,
        bold_fonts,
        max_width=max_width,
        max_lines=4,
        start_size=86,
        min_size=48,
    )
    title_leading = int(title_font.size * 1.16)

    sub_lines: list[str] = []
    sub_font = None
    if subtitle:
        sub_font, sub_lines = fit_text(
            subtitle,
            regular_fonts,
            max_width=max_width,
            max_lines=3,
            start_size=40,
            min_size=28,
        )
    sub_leading = int(sub_font.size * 1.3) if sub_font else 0

    block_h = len(title_lines) * title_leading
    if sub_lines:
        block_h += 26 + len(sub_lines) * sub_leading

    y = TEXT_BASELINE - block_h

    # Filet d'accent à gauche du titre.
    draw.rounded_rectangle(
        (MARGIN - 26, y + 8, MARGIN - 18, y + block_h - 8),
        radius=4,
        fill=accent_rgb + (255,),
    )

    for line in title_lines:
        draw.text(
            (MARGIN, y),
            line,
            font=title_font,
            fill=(255, 255, 255, 255),
            stroke_width=2,
            stroke_fill=(0, 0, 0, 120),
        )
        y += title_leading

    if sub_lines and sub_font:
        y += 26
        for line in sub_lines:
            draw.text((MARGIN, y), line, font=sub_font, fill=(235, 235, 240, 240))
            y += sub_leading

    dest = Path(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    layer.save(dest, "PNG")
    return dest

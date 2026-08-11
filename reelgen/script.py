"""Transformation d'un texte d'actualité en script de reel (slides + légende).

Deux chemins :
  * `generate_script` interroge Claude (rédaction éditoriale, légende, hashtags) ;
  * `heuristic_script` découpe le texte sans appel réseau, et sert de secours.
"""

from __future__ import annotations

import json
import os
import re
import unicodedata
from dataclasses import asdict, dataclass, field
from pathlib import Path

MAX_CAPTION_CHARS = 2200
MAX_HASHTAGS = 30
MAX_TITLE_CHARS = 95
MAX_SUBTITLE_CHARS = 140

SYSTEM_PROMPT = """\
Tu es rédacteur social media pour un média d'actualité francophone. Tu transformes \
une dépêche en script de Reel Instagram vertical.

Règles de rédaction :
- Une slide = une idée. Titre percutant, phrase nominale de préférence, sans point final.
- La slide 1 est l'accroche : elle doit donner envie de rester, sans être racoleuse.
- La dernière slide conclut ou ouvre (conséquence, prochaine étape, question).
- Le sous-titre est facultatif : il précise un chiffre, une source, une date. Laisse la \
chaîne vide s'il n'apporte rien.
- N'invente aucun fait, chiffre, citation ou date absent du texte fourni.
- Pas d'emoji dans les titres et sous-titres (l'affichage vidéo ne les gère pas).
- La légende peut contenir des emoji, fait 2 à 5 phrases, et se termine par un appel \
à l'interaction.
- Les hashtags sont en minuscules, sans accents, sans espaces, pertinents pour le sujet."""


class ScriptGenerationError(RuntimeError):
    """La génération assistée par modèle a échoué (clé absente, refus, réseau…)."""


@dataclass
class Slide:
    title: str
    subtitle: str = ""
    # 0 = durée non fixée : celle de la configuration sera appliquée.
    duration: float = 0.0


@dataclass
class ReelScript:
    slides: list[Slide] = field(default_factory=list)
    caption: str = ""
    hashtags: list[str] = field(default_factory=list)
    source: str = "heuristic"  # "claude" ou "heuristic"

    @property
    def duration(self) -> float:
        return sum(s.duration for s in self.slides)

    def full_caption(self) -> str:
        """Légende + hashtags, tronquée à la limite Instagram."""
        tags = " ".join(self.hashtags)
        text = f"{self.caption.strip()}\n\n{tags}".strip() if tags else self.caption.strip()
        if len(text) > MAX_CAPTION_CHARS:
            text = text[: MAX_CAPTION_CHARS - 1].rstrip() + "…"
        return text

    def to_dict(self) -> dict:
        return {
            "slides": [asdict(s) for s in self.slides],
            "caption": self.caption,
            "hashtags": self.hashtags,
            "source": self.source,
            "duration": round(self.duration, 2),
        }


# --------------------------------------------------------------------------- #
# Normalisation
# --------------------------------------------------------------------------- #

_STOPWORDS = {
    "alors", "après", "aussi", "autre", "avant", "avec", "avoir", "bien", "cela",
    "cette", "chaque", "comme", "dans", "depuis", "deux", "dont", "elle", "elles",
    "encore", "entre", "être", "faire", "fait", "leur", "leurs", "mais", "meme",
    "même", "moins", "notre", "nous", "pour", "plus", "sans", "selon", "sont",
    "sous", "suis", "tout", "toute", "toutes", "tous", "très", "vers", "votre",
    "vous", "quand", "quel", "quelle", "cette", "ceux", "dune", "dun", "lors",
}


def _strip_accents(value: str) -> str:
    decomposed = unicodedata.normalize("NFKD", value)
    return "".join(c for c in decomposed if not unicodedata.combining(c))


def clean_hashtag(raw: str) -> str:
    """Normalise un hashtag : minuscules, sans accent, sans caractère parasite."""
    tag = _strip_accents(raw.strip().lstrip("#")).lower()
    tag = re.sub(r"[^a-z0-9_]+", "", tag)
    return f"#{tag}" if tag else ""


def normalize_hashtags(raw_tags, limit: int = MAX_HASHTAGS) -> list[str]:
    seen: list[str] = []
    for raw in raw_tags or []:
        if not isinstance(raw, str):
            continue
        tag = clean_hashtag(raw)
        if tag and tag != "#" and tag not in seen:
            seen.append(tag)
        if len(seen) >= min(limit, MAX_HASHTAGS):
            break
    return seen


def _shorten(text: str, limit: int, *, drop_final_period: bool = False) -> str:
    text = re.sub(r"\s+", " ", (text or "")).strip().strip('"“”')
    if drop_final_period:
        # Les titres se lisent mieux sans point final ; ? et ! sont conservés.
        text = re.sub(r"\.+$", "", text).strip()
    if len(text) <= limit:
        return text
    cut = text[:limit].rsplit(" ", 1)[0].rstrip(",;:–- ")
    return (cut or text[:limit]).rstrip() + "…"


def split_sentences(text: str) -> list[str]:
    """Découpe grossier en phrases, tolérant les abréviations courantes."""
    normalized = re.sub(r"\s+", " ", text or "").strip()
    if not normalized:
        return []
    protected = re.sub(
        r"\b(M|Mme|Mlle|Dr|St|Ste|av|apr|J\.-C|etc|cf|ex|n°|art)\.",
        lambda m: m.group(0).replace(".", "\0"),
        normalized,
    )
    parts = re.split(r"(?<=[.!?…])\s+", protected)
    return [p.replace("\0", ".").strip() for p in parts if p.strip()]


def normalize_script(
    slides: list[Slide],
    caption: str,
    hashtags,
    *,
    max_slides: int,
    hashtag_count: int,
    slide_duration: float,
    source: str,
) -> ReelScript:
    """Applique les limites de longueur et de nombre sur un script brut."""
    cleaned: list[Slide] = []
    for slide in slides:
        title = _shorten(slide.title, MAX_TITLE_CHARS, drop_final_period=True)
        if not title:
            continue
        cleaned.append(
            Slide(
                title=title,
                subtitle=_shorten(slide.subtitle, MAX_SUBTITLE_CHARS),
                duration=slide.duration or slide_duration,
            )
        )
        if len(cleaned) >= max(2, max_slides):
            break

    if not cleaned:
        raise ScriptGenerationError("Aucune slide exploitable n'a pu être produite.")

    return ReelScript(
        slides=cleaned,
        caption=re.sub(r"\n{3,}", "\n\n", (caption or "").strip()),
        hashtags=normalize_hashtags(hashtags, hashtag_count),
        source=source,
    )


# --------------------------------------------------------------------------- #
# Chemin heuristique (sans réseau)
# --------------------------------------------------------------------------- #

DEFAULT_HASHTAGS = ["#actu", "#actualite", "#info", "#news", "#infos"]


def _keywords(text: str, limit: int) -> list[str]:
    words = re.findall(r"\b[\wÀ-ÿ]{5,}\b", text)
    counts: dict[str, int] = {}
    for word in words:
        low = word.lower()
        if low in _STOPWORDS:
            continue
        counts[low] = counts.get(low, 0) + 1
    ranked = sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))
    return [w for w, _ in ranked[:limit]]


def heuristic_script(
    text: str,
    *,
    max_slides: int = 6,
    hashtag_count: int = 12,
    slide_duration: float = 3.6,
) -> ReelScript:
    """Construit un script en découpant le texte, sans appeler de modèle."""
    sentences = split_sentences(text)
    if not sentences:
        raise ScriptGenerationError("Le texte d'actualité est vide.")

    slides: list[Slide] = []
    for sentence in sentences[: max(2, max_slides)]:
        # Une phrase longue devient titre + précision.
        if len(sentence) > MAX_TITLE_CHARS and "," in sentence:
            head, _, tail = sentence.partition(",")
            slides.append(Slide(title=head, subtitle=tail, duration=slide_duration))
        else:
            slides.append(Slide(title=sentence, subtitle="", duration=slide_duration))

    caption = " ".join(sentences[:2])
    tags = [clean_hashtag(k) for k in _keywords(text, hashtag_count)]
    tags = [t for t in tags if len(t) > 4] + DEFAULT_HASHTAGS

    return normalize_script(
        slides,
        caption,
        tags,
        max_slides=max_slides,
        hashtag_count=hashtag_count,
        slide_duration=slide_duration,
        source="heuristic",
    )


# --------------------------------------------------------------------------- #
# Chemin Claude
# --------------------------------------------------------------------------- #

_JSON_SCHEMA = {
    "type": "object",
    "properties": {
        "slides": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "title": {"type": "string"},
                    "subtitle": {"type": "string"},
                },
                "required": ["title", "subtitle"],
                "additionalProperties": False,
            },
        },
        "caption": {"type": "string"},
        "hashtags": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["slides", "caption", "hashtags"],
    "additionalProperties": False,
}


def _build_prompt(text: str, *, max_slides: int, hashtag_count: int, extra: str) -> str:
    consigne = (
        f"Produis {max_slides} slides maximum (minimum 3) et {hashtag_count} hashtags.\n"
    )
    if extra:
        consigne += f"Consigne éditoriale supplémentaire : {extra}\n"
    return (
        f"{consigne}\nVoici le texte d'actualité à adapter :\n\n<actualite>\n{text.strip()}\n</actualite>"
    )


def _pydantic_models():
    from pydantic import BaseModel

    class SlideModel(BaseModel):
        title: str
        subtitle: str

    class ReelScriptModel(BaseModel):
        slides: list[SlideModel]
        caption: str
        hashtags: list[str]

    return ReelScriptModel


def credentials_available(api_key: str = "") -> bool:
    """Vrai si le SDK Anthropic a une chance de s'authentifier.

    Le SDK accepte une clé API, un jeton, ou un profil OAuth créé par
    `ant auth login` : une variable d'environnement vide ne veut pas dire
    « pas d'identifiants ».
    """
    if api_key or os.getenv("ANTHROPIC_API_KEY") or os.getenv("ANTHROPIC_AUTH_TOKEN"):
        return True
    config_dir = os.getenv("ANTHROPIC_CONFIG_DIR")
    candidates = [Path(config_dir)] if config_dir else []
    candidates += [Path.home() / ".config" / "anthropic"]
    appdata = os.getenv("APPDATA")
    if appdata:
        candidates.append(Path(appdata) / "Anthropic")
    return any((c / "credentials").is_dir() for c in candidates)


def generate_script(
    text: str,
    *,
    api_key: str = "",
    model: str = "claude-opus-5",
    effort: str = "medium",
    max_slides: int = 6,
    hashtag_count: int = 12,
    slide_duration: float = 3.6,
    extra_instructions: str = "",
) -> ReelScript:
    """Rédige le script du reel avec Claude. Lève ScriptGenerationError en cas d'échec."""
    if not (text or "").strip():
        raise ScriptGenerationError("Le texte d'actualité est vide.")

    try:
        import anthropic
    except ImportError as exc:
        raise ScriptGenerationError(
            "Le paquet `anthropic` n'est pas installé (pip install anthropic)."
        ) from exc

    # Sans clé explicite, on laisse le SDK résoudre lui-même les identifiants
    # (ANTHROPIC_API_KEY, ANTHROPIC_AUTH_TOKEN, ou profil `ant auth login`).
    client = anthropic.Anthropic(api_key=api_key) if api_key else anthropic.Anthropic()
    prompt = _build_prompt(
        text, max_slides=max_slides, hashtag_count=hashtag_count, extra=extra_instructions
    )
    request = {
        "model": model,
        "max_tokens": 8000,
        "system": SYSTEM_PROMPT,
        "output_config": {"effort": effort},
        "messages": [{"role": "user", "content": prompt}],
    }

    try:
        payload = _call_with_parse(client, request)
    except (AttributeError, TypeError):
        # SDK trop ancien pour messages.parse : on repasse par create + JSON schema.
        payload = _call_with_create(client, request)
    except anthropic.APIError as exc:
        raise ScriptGenerationError(f"Appel Claude en échec : {exc}") from exc

    slides = [
        Slide(
            title=item.get("title", ""),
            subtitle=item.get("subtitle", ""),
            duration=slide_duration,
        )
        for item in payload.get("slides", [])
    ]
    return normalize_script(
        slides,
        payload.get("caption", ""),
        payload.get("hashtags", []),
        max_slides=max_slides,
        hashtag_count=hashtag_count,
        slide_duration=slide_duration,
        source="claude",
    )


def _check_refusal(response) -> None:
    if getattr(response, "stop_reason", None) == "refusal":
        details = getattr(response, "stop_details", None)
        category = getattr(details, "category", None) if details else None
        raise ScriptGenerationError(
            "Le modèle a refusé de traiter ce texte"
            + (f" (catégorie : {category})" if category else "")
            + ". Bascule sur le découpage heuristique ou reformule la source."
        )


def _call_with_parse(client, request: dict) -> dict:
    model_cls = _pydantic_models()
    response = client.messages.parse(**request, output_format=model_cls)
    _check_refusal(response)
    parsed = getattr(response, "parsed_output", None)
    if parsed is None:
        raise ScriptGenerationError("Réponse Claude vide ou non conforme au schéma.")
    return parsed.model_dump()


def _call_with_create(client, request: dict) -> dict:
    request = dict(request)
    request["output_config"] = {
        **request.get("output_config", {}),
        "format": {"type": "json_schema", "schema": _JSON_SCHEMA},
    }
    response = client.messages.create(**request)
    _check_refusal(response)
    text = next((b.text for b in response.content if b.type == "text"), "")
    try:
        return json.loads(text)
    except json.JSONDecodeError as exc:
        raise ScriptGenerationError(f"Réponse Claude non parsable en JSON : {exc}") from exc


def build_script(
    text: str,
    *,
    api_key: str = "",
    use_llm: bool = True,
    on_fallback=None,
    **kwargs,
) -> ReelScript:
    """Tente Claude puis retombe sur l'heuristique, en signalant la bascule."""
    heuristic_kwargs = {
        k: kwargs[k]
        for k in ("max_slides", "hashtag_count", "slide_duration")
        if k in kwargs
    }
    if use_llm:
        if credentials_available(api_key):
            try:
                return generate_script(text, api_key=api_key, **kwargs)
            except ScriptGenerationError as exc:
                if on_fallback:
                    on_fallback(str(exc))
            except Exception as exc:  # erreur SDK/réseau inattendue : on dégrade
                if on_fallback:
                    on_fallback(f"{type(exc).__name__}: {exc}")
        elif on_fallback:
            on_fallback("aucun identifiant Anthropic détecté")
    return heuristic_script(text, **heuristic_kwargs)

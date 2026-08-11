"""Publication d'un Reel via l'API Instagram Graph (Content Publishing).

Prérequis côté Meta :
  * un compte Instagram **Professionnel** (Business ou Creator) ;
  * ce compte lié à une Page Facebook ;
  * une app Meta avec les permissions `instagram_basic`,
    `instagram_content_publish`, `pages_read_engagement`, `pages_show_list` ;
  * un jeton d'accès long terme (IG_ACCESS_TOKEN).

Flux en trois temps : création du conteneur média → attente du transcodage →
publication. La vidéo doit être accessible sur une URL HTTPS publique.
"""

from __future__ import annotations

import time
from dataclasses import dataclass

import requests

GRAPH_HOST = "https://graph.facebook.com"
DEFAULT_TIMEOUT = 60


class InstagramError(RuntimeError):
    """L'API Graph a renvoyé une erreur, ou le conteneur n'a jamais été prêt."""


@dataclass
class PublishResult:
    creation_id: str
    media_id: str
    permalink: str = ""


class InstagramPublisher:
    def __init__(
        self,
        ig_user_id: str,
        access_token: str,
        *,
        api_version: str = "v21.0",
        session: requests.Session | None = None,
    ):
        if not ig_user_id or not access_token:
            raise InstagramError(
                "IG_USER_ID et IG_ACCESS_TOKEN sont requis pour publier "
                "(voir .env.example)."
            )
        self.ig_user_id = ig_user_id
        self.access_token = access_token
        self.api_version = api_version
        self.session = session or requests.Session()

    # -- bas niveau ---------------------------------------------------------

    def _url(self, path: str) -> str:
        return f"{GRAPH_HOST}/{self.api_version}/{path.lstrip('/')}"

    def _request(self, method: str, path: str, **params) -> dict:
        params["access_token"] = self.access_token
        try:
            response = self.session.request(
                method, self._url(path), data=params if method == "POST" else None,
                params=None if method == "POST" else params,
                timeout=DEFAULT_TIMEOUT,
            )
        except requests.RequestException as exc:
            raise InstagramError(f"Erreur réseau vers l'API Graph : {exc}") from exc

        try:
            payload = response.json()
        except ValueError:
            raise InstagramError(
                f"Réponse non-JSON de l'API Graph (HTTP {response.status_code}) : "
                f"{response.text[:300]}"
            )

        if "error" in payload:
            err = payload["error"]
            raise InstagramError(
                "API Graph : {} (type={}, code={}, subcode={})".format(
                    err.get("message", "erreur inconnue"),
                    err.get("type"),
                    err.get("code"),
                    err.get("error_subcode"),
                )
            )
        if response.status_code >= 400:
            raise InstagramError(
                f"API Graph HTTP {response.status_code} : {response.text[:300]}"
            )
        return payload

    # -- haut niveau --------------------------------------------------------

    def create_container(
        self,
        video_url: str,
        caption: str,
        *,
        share_to_feed: bool = True,
        cover_url: str = "",
        thumb_offset_ms: int | None = None,
        audio_name: str = "",
        location_id: str = "",
    ) -> str:
        """Crée le conteneur média REELS et retourne son creation_id."""
        params = {
            "media_type": "REELS",
            "video_url": video_url,
            "caption": caption,
            "share_to_feed": "true" if share_to_feed else "false",
        }
        if cover_url:
            params["cover_url"] = cover_url
        elif thumb_offset_ms is not None:
            params["thumb_offset"] = str(int(thumb_offset_ms))
        if audio_name:
            # Renomme l'audio original du Reel. N'attache PAS un son du catalogue
            # Instagram : ce n'est pas possible via l'API.
            params["audio_name"] = audio_name
        if location_id:
            params["location_id"] = location_id

        payload = self._request("POST", f"{self.ig_user_id}/media", **params)
        creation_id = payload.get("id")
        if not creation_id:
            raise InstagramError(f"Aucun creation_id dans la réponse : {payload}")
        return creation_id

    def container_status(self, creation_id: str) -> tuple[str, str]:
        payload = self._request(
            "GET", creation_id, fields="status_code,status"
        )
        return payload.get("status_code", "UNKNOWN"), payload.get("status", "")

    def wait_until_ready(
        self,
        creation_id: str,
        *,
        timeout: int = 600,
        interval: int = 5,
        log=print,
    ) -> None:
        """Attend la fin du transcodage côté Instagram."""
        deadline = time.time() + timeout
        last = ""
        while time.time() < deadline:
            code, detail = self.container_status(creation_id)
            if code != last:
                log(f"  statut du conteneur : {code}")
                last = code
            if code == "FINISHED":
                return
            if code in {"ERROR", "EXPIRED"}:
                raise InstagramError(
                    f"Le conteneur {creation_id} est en état {code}. Détail : {detail}"
                )
            time.sleep(interval)
        raise InstagramError(
            f"Le conteneur {creation_id} n'était pas prêt après {timeout} s "
            "(transcodage Instagram trop long ou vidéo inaccessible)."
        )

    def publish(self, creation_id: str) -> str:
        payload = self._request(
            "POST", f"{self.ig_user_id}/media_publish", creation_id=creation_id
        )
        media_id = payload.get("id")
        if not media_id:
            raise InstagramError(f"Aucun id de média publié : {payload}")
        return media_id

    def permalink(self, media_id: str) -> str:
        try:
            return self._request("GET", media_id, fields="permalink").get("permalink", "")
        except InstagramError:
            return ""

    def publish_reel(
        self,
        video_url: str,
        caption: str,
        *,
        share_to_feed: bool = True,
        cover_url: str = "",
        thumb_offset_ms: int | None = None,
        audio_name: str = "",
        timeout: int = 600,
        log=print,
    ) -> PublishResult:
        log("  création du conteneur média…")
        creation_id = self.create_container(
            video_url,
            caption,
            share_to_feed=share_to_feed,
            cover_url=cover_url,
            thumb_offset_ms=thumb_offset_ms,
            audio_name=audio_name,
        )
        self.wait_until_ready(creation_id, timeout=timeout, log=log)
        log("  publication…")
        media_id = self.publish(creation_id)
        return PublishResult(
            creation_id=creation_id,
            media_id=media_id,
            permalink=self.permalink(media_id),
        )

    def publishing_limit(self) -> dict:
        """Quota de publication restant sur les dernières 24 h."""
        return self._request(
            "GET",
            f"{self.ig_user_id}/content_publishing_limit",
            fields="config,quota_usage",
        )

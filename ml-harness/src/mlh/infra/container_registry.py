"""コンテナレジストリへの問い合わせによる、イメージの名前からdigestへの解決。"""

import json
import re
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from typing import Any

from mlh.models.errors import MlhError

_DOCKER_HUB = "registry-1.docker.io"
_MANIFEST_TYPES = ", ".join(
    [
        "application/vnd.oci.image.index.v1+json",
        "application/vnd.docker.distribution.manifest.list.v2+json",
        "application/vnd.oci.image.manifest.v1+json",
        "application/vnd.docker.distribution.manifest.v2+json",
    ]
)
_GOOGLE_HOSTS = (".pkg.dev", "gcr.io")


class ContainerRegistryError(MlhError):
    pass


def parse_image_reference(image: str) -> tuple[str, str, str]:
    """イメージの名前を、レジストリのホスト・リポジトリ・タグに分ける。"""
    name, _, tag = image.rpartition(":")
    if not name or "/" in tag:
        name, tag = image, "latest"
    first, _, rest = name.partition("/")
    if rest and ("." in first or ":" in first or first == "localhost"):
        return first, rest, tag
    return _DOCKER_HUB, name if "/" in name else f"library/{name}", tag


def resolve_image_digest(
    image: str, open_url: Callable[[urllib.request.Request], Any] = urllib.request.urlopen
) -> str:
    """イメージの名前が今指している内容を調べ、`名前@sha256:...` の形で返す。

    digestで指定済みのイメージは、そのまま返す。
    """
    if "@sha256:" in image:
        return image
    host, repository, tag = parse_image_reference(image)
    url = f"https://{host}/v2/{repository}/manifests/{tag}"
    headers = {"Accept": _MANIFEST_TYPES}
    if host.endswith(_GOOGLE_HOSTS):
        headers["Authorization"] = f"Bearer {_google_access_token()}"
    try:
        try:
            response = open_url(urllib.request.Request(url, headers=headers, method="HEAD"))
        except urllib.error.HTTPError as error:
            challenge = error.headers.get("WWW-Authenticate", "")
            if error.code != 401 or not challenge.startswith("Bearer "):
                raise
            headers["Authorization"] = f"Bearer {_anonymous_token(challenge, open_url)}"
            response = open_url(urllib.request.Request(url, headers=headers, method="HEAD"))
    except (urllib.error.URLError, OSError, ValueError) as error:
        raise ContainerRegistryError(
            f"イメージ {image} のdigestを {host} から取得できません: {error}"
        ) from error
    digest = response.headers.get("Docker-Content-Digest")
    if not digest:
        raise ContainerRegistryError(f"{host} がイメージ {image} のdigestを返しませんでした")
    return f"{image.rpartition(':')[0] if _has_tag(image) else image}@{digest}"


def _has_tag(image: str) -> bool:
    return ":" in image.rsplit("/", 1)[-1]


def _anonymous_token(challenge: str, open_url: Callable[[urllib.request.Request], Any]) -> str:
    """レジストリが示した発行元から、公開イメージを読むためのトークンを取得する。"""
    fields = dict(re.findall(r'(\w+)="([^"]*)"', challenge))
    query = urllib.parse.urlencode(
        {key: fields[key] for key in ("service", "scope") if key in fields}
    )
    response = open_url(urllib.request.Request(f"{fields['realm']}?{query}"))
    body = json.loads(response.read())
    return body.get("token") or body["access_token"]


def _google_access_token() -> str:
    try:
        import google.auth
        from google.auth.transport.requests import Request

        credentials, _ = google.auth.default(
            scopes=["https://www.googleapis.com/auth/cloud-platform"]
        )
        credentials.refresh(Request())
        return credentials.token
    except Exception as error:
        raise ContainerRegistryError(
            f"Google Cloudのレジストリを読むための認証情報を取得できません: {error}"
        ) from error


"""All GitHub API calls live here."""
import re
import threading
import time

import jwt  # PyJWT
import requests

from app.core.config import GITHUB_APP_ID, GITHUB_PRIVATE_KEY_PATH

API = "https://api.github.com"
_NEXT_LINK_RE = re.compile(r'<([^>]+)>;\s*rel="next"')
_TOKEN_CACHE: dict[int, tuple[str, float]] = {}
_TOKEN_LOCK = threading.Lock()
_TOKEN_TTL_SECONDS = 50 * 60  # GitHub installation tokens expire after 60m


def _app_jwt():
    """Short-lived token that proves we are the GitHub App."""
    now = int(time.time())
    payload = {"iat": now - 60, "exp": now + 9 * 60, "iss": GITHUB_APP_ID}
    private_key = open(GITHUB_PRIVATE_KEY_PATH, "r").read()
    return jwt.encode(payload, private_key, algorithm="RS256")


def get_app_info():
    """Used to test that our App ID + private key work."""
    headers = {"Authorization": f"Bearer {_app_jwt()}", "Accept": "application/vnd.github+json"}
    r = requests.get(f"{API}/app", headers=headers, timeout=20)
    r.raise_for_status()
    return r.json()


def get_installation_token(installation_id):
    """Token that lets us read the client's repo / write checks (cached for 50 min)."""
    now = time.monotonic()
    with _TOKEN_LOCK:
        cached = _TOKEN_CACHE.get(installation_id)
        if cached and cached[1] > now:
            return cached[0]

    headers = {"Authorization": f"Bearer {_app_jwt()}", "Accept": "application/vnd.github+json"}
    r = requests.post(
        f"{API}/app/installations/{installation_id}/access_tokens", headers=headers, timeout=20
    )
    r.raise_for_status()
    token = r.json()["token"]
    with _TOKEN_LOCK:
        _TOKEN_CACHE[installation_id] = (token, time.monotonic() + _TOKEN_TTL_SECONDS)
    return token


def gh_get(installation_id, path, params=None):
    """Generic authenticated GET, e.g. gh_get(id, '/repos/a/b/commits')."""
    token = get_installation_token(installation_id)
    headers = {"Authorization": f"token {token}", "Accept": "application/vnd.github+json"}
    r = requests.get(f"{API}{path}", headers=headers, params=params, timeout=30)
    r.raise_for_status()
    return r.json()


def _parse_next_link(link_header: str) -> str | None:
    """Extract the rel='next' URL from a GitHub Link header, if present."""
    if not link_header:
        return None
    match = _NEXT_LINK_RE.search(link_header)
    return match.group(1) if match else None


def gh_get_paginated(installation_id, path, params=None, max_pages=10, per_page=100):
    """Paginated GET for GitHub list endpoints following Link rel='next' headers.

    Returns (items, is_complete, pages_fetched).
    is_complete is False if max_pages is reached while a rel='next' link still exists.
    """
    token = get_installation_token(installation_id)
    headers = {"Authorization": f"token {token}", "Accept": "application/vnd.github+json"}

    items = []
    next_url = f"{API}{path}"
    next_params = dict(params or {})
    next_params["per_page"] = per_page
    pages_fetched = 0

    while next_url and pages_fetched < max_pages:
        r = requests.get(next_url, headers=headers, params=next_params, timeout=30)
        r.raise_for_status()
        batch = r.json()
        pages_fetched += 1
        if not isinstance(batch, list) or not batch:
            return items, True, pages_fetched
        items.extend(batch)

        next_url = _parse_next_link(r.headers.get("Link", ""))
        next_params = None  # query params are already embedded in GitHub's next URL

    is_complete = next_url is None
    return items, is_complete, pages_fetched


def get_all_installed_repos() -> list[dict]:
    """Query GitHub API for the exact set of repositories currently accessible to this GitHub App."""
    headers = {"Authorization": f"Bearer {_app_jwt()}", "Accept": "application/vnd.github+json"}
    r = requests.get(f"{API}/app/installations", headers=headers, timeout=20)
    r.raise_for_status()
    installed = []
    for inst in r.json():
        inst_id = inst["id"]
        token = get_installation_token(inst_id)
        inst_headers = {"Authorization": f"token {token}", "Accept": "application/vnd.github+json"}
        rr = requests.get(f"{API}/installation/repositories", headers=inst_headers, params={"per_page": 100}, timeout=20)
        rr.raise_for_status()
        for repo in rr.json().get("repositories", []):
            installed.append({"full_name": repo["full_name"], "installation_id": inst_id})
    return installed

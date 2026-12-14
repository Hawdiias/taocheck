"""Taoswap API client: stdlib-only, cached, rate-limit aware.

Primary data source: https://api.taoswap.org (public, no key required).
Responses are cached on disk with a TTL so repeated runs are fast and we
stay well inside the API's per-IP rate limits. On 429/503 we back off and
retry a bounded number of times, then fail with a clear error — we never
fabricate data to fill a gap.
"""

from __future__ import annotations

import hashlib
import json
import os
import time
import urllib.error
import urllib.request
from pathlib import Path

BASE_URL = "https://api.taoswap.org"
USER_AGENT = "taocheck/0.1.0 (+https://github.com/Hawdiias/taocheck)"
DEFAULT_TTL_SECONDS = 300


class TaoCheckError(Exception):
    """Base error surfaced to the CLI user."""


class NotFoundError(TaoCheckError):
    pass


class RateLimitError(TaoCheckError):
    pass


class ApiError(TaoCheckError):
    pass


def default_cache_dir() -> Path:
    env = os.environ.get("TAOCHECK_CACHE_DIR")
    if env:
        return Path(env)
    xdg = os.environ.get("XDG_CACHE_HOME")
    base = Path(xdg) if xdg else Path.home() / ".cache"
    return base / "taocheck"


class TaoswapClient:
    def __init__(
        self,
        base_url: str = BASE_URL,
        cache_dir: Path | None = None,
        ttl_seconds: int = DEFAULT_TTL_SECONDS,
        use_cache: bool = True,
        timeout: float = 20.0,
        max_retries: int = 3,
        opener=None,  # injectable for tests: callable(url, headers) -> (status, headers, body_bytes)
        sleep=time.sleep,
        now=time.time,
    ):
        self.base_url = base_url.rstrip("/")
        self.cache_dir = Path(cache_dir) if cache_dir else default_cache_dir()
        self.ttl_seconds = ttl_seconds
        self.use_cache = use_cache
        self.timeout = timeout
        self.max_retries = max_retries
        self._opener = opener
        self._sleep = sleep
        self._now = now

    # -- cache ---------------------------------------------------------
    def _cache_path(self, url: str) -> Path:
        digest = hashlib.sha256(url.encode("utf-8")).hexdigest()
        return self.cache_dir / f"{digest}.json"

    def _read_cache(self, url: str):
        if not self.use_cache:
            return None
        path = self._cache_path(url)
        try:
            entry = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        if entry.get("url") != url:
            return None
        age = self._now() - float(entry.get("fetched_at", 0))
        if age > self.ttl_seconds:
            return None
        return entry.get("data")

    def _write_cache(self, url: str, data) -> None:
        if not self.use_cache:
            return
        try:
            self.cache_dir.mkdir(parents=True, exist_ok=True)
            path = self._cache_path(url)
            tmp = path.with_suffix(".tmp")
            tmp.write_text(
                json.dumps({"url": url, "fetched_at": self._now(), "data": data}),
                encoding="utf-8",
            )
            tmp.replace(path)
        except OSError:
            pass  # cache is best-effort; a read-only home must not break the tool

    # -- HTTP ----------------------------------------------------------
    def _fetch(self, url: str):
        """Return (status, headers_dict_lowercased, body_bytes)."""
        if self._opener is not None:
            return self._opener(url, {"User-Agent": USER_AGENT, "Accept": "application/json"})
        req = urllib.request.Request(
            url, headers={"User-Agent": USER_AGENT, "Accept": "application/json"}
        )
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                return resp.status, {k.lower(): v for k, v in resp.headers.items()}, resp.read()
        except urllib.error.HTTPError as exc:
            headers = {k.lower(): v for k, v in (exc.headers.items() if exc.headers else [])}
            return exc.code, headers, exc.read() if exc.fp else b""
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            raise ApiError(f"network error fetching {url}: {exc}") from exc

    def get_json(self, path: str):
        url = f"{self.base_url}{path}"
        cached = self._read_cache(url)
        if cached is not None:
            return cached

        last_error = None
        for attempt in range(self.max_retries + 1):
            status, headers, body = self._fetch(url)
            if status == 200:
                try:
                    data = json.loads(body.decode("utf-8"))
                except (ValueError, UnicodeDecodeError) as exc:
                    raise ApiError(f"invalid JSON from {url}: {exc}") from exc
                self._write_cache(url, data)
                return data
            if status == 404:
                raise NotFoundError(f"not found: {path} (the API returned 404)")
            if status in (429, 503):
                last_error = RateLimitError(
                    f"Taoswap API rate-limited/unavailable (HTTP {status}) for {path}; "
                    "wait a minute and retry, or raise --ttl to lean on the cache."
                )
                if attempt < self.max_retries:
                    delay = self._retry_delay(headers, attempt)
                    self._sleep(delay)
                    continue
                raise last_error
            raise ApiError(f"Taoswap API returned HTTP {status} for {path}")
        raise last_error or ApiError(f"failed to fetch {path}")

    @staticmethod
    def _retry_delay(headers: dict, attempt: int) -> float:
        retry_after = headers.get("retry-after")
        if retry_after:
            try:
                return min(float(retry_after), 30.0)
            except ValueError:
                pass
        return min(2.0 ** attempt, 16.0)  # 1s, 2s, 4s ...

    # -- endpoints -----------------------------------------------------
    def list_subnets(self) -> dict:
        """GET /v2/subnets/ — every subnet with market + concentration summary."""
        return self.get_json("/v2/subnets/")

    def get_subnet(self, netuid: int) -> dict:
        """GET /v2/subnets/{netuid}/ — one subnet incl. neurons + hyperparameters."""
        return self.get_json(f"/v2/subnets/{netuid}/")

    def get_validators(self, netuid: int) -> dict:
        """GET /v2/subnets/{netuid}/validators/ — validator stake/take/yield rows."""
        return self.get_json(f"/v2/subnets/{netuid}/validators/")

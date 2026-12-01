"""Key-value storage for user data.

On Vercel: Upstash Redis over its REST API (add "Upstash for Redis" from the Vercel Marketplace;
it sets KV_REST_API_URL / KV_REST_API_TOKEN). Locally (dev_server.py): a JSON file in .localdata/.
Values are strings; callers encrypt anything private before storing it (see security.py).
"""
from __future__ import annotations

import json
import os
import threading
import time
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parent.parent


class StoreError(Exception):
    """Storage is not configured or not reachable."""


class UpstashStore:
    def __init__(self, url: str, token: str):
        self.url = url.rstrip("/")
        self.s = requests.Session()
        self.s.headers["Authorization"] = f"Bearer {token}"

    def _cmd(self, *args):
        try:
            r = self.s.post(self.url, json=[str(a) for a in args], timeout=15)
            data = r.json()
        except (requests.RequestException, ValueError) as e:
            raise StoreError(f"database not reachable: {type(e).__name__}") from e
        if r.status_code != 200 or "error" in data:
            raise StoreError(f"database error: {data.get('error', r.status_code)}")
        return data.get("result")

    def get(self, key: str) -> str | None:
        return self._cmd("GET", key)

    def set(self, key: str, value: str, ttl: int | None = None) -> None:
        if ttl:
            self._cmd("SET", key, value, "EX", int(ttl))
        else:
            self._cmd("SET", key, value)

    def delete(self, *keys: str) -> None:
        if keys:
            self._cmd("DEL", *keys)

    def incr(self, key: str, ttl: int) -> int:
        n = int(self._cmd("INCR", key))
        if n == 1:
            self._cmd("EXPIRE", key, int(ttl))
        return n

    def expire(self, key: str, ttl: int) -> None:
        self._cmd("EXPIRE", key, int(ttl))

    def mget(self, *keys: str) -> list:
        return list(self._cmd("MGET", *keys)) if keys else []

    def sadd(self, key: str, *members: str) -> None:
        if members:
            self._cmd("SADD", key, *members)

    def srem(self, key: str, *members: str) -> None:
        if members:
            self._cmd("SREM", key, *members)

    def smembers(self, key: str) -> list[str]:
        return list(self._cmd("SMEMBERS", key) or [])

    def zadd(self, key: str, score: float, member: str) -> None:
        self._cmd("ZADD", key, score, member)

    def zrem(self, key: str, member: str) -> None:
        self._cmd("ZREM", key, member)

    def zdue(self, key: str, max_score: float, count: int) -> list[str]:
        """Members with score <= max_score, lowest score first."""
        return list(self._cmd("ZRANGE", key, "-inf", max_score, "BYSCORE", "LIMIT", 0, count) or [])

    def scan_keys(self, pattern: str, limit: int = 100_000) -> list[str]:
        out, cursor = [], "0"
        while True:
            cursor, keys = self._cmd("SCAN", cursor, "MATCH", pattern, "COUNT", 1000)
            out += keys
            if str(cursor) == "0" or len(out) >= limit:
                return out[:limit]


class FileStore:
    """Single-process store for local development only."""

    def __init__(self, path: Path):
        self.path = path
        self.lock = threading.Lock()
        path.parent.mkdir(parents=True, exist_ok=True)

    def _load(self) -> dict:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        now = time.time()
        return {k: v for k, v in data.items() if not v[1] or v[1] > now}

    def _save(self, data: dict) -> None:
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data), encoding="utf-8")
        os.replace(tmp, self.path)

    def get(self, key):
        with self.lock:
            v = self._load().get(key)
            return v[0] if v else None

    def set(self, key, value, ttl=None):
        with self.lock:
            d = self._load()
            d[key] = [value, time.time() + ttl if ttl else 0]
            self._save(d)

    def delete(self, *keys):
        with self.lock:
            d = self._load()
            for k in keys:
                d.pop(k, None)
            self._save(d)

    def incr(self, key, ttl):
        with self.lock:
            d = self._load()
            v = d.get(key)
            n = int(v[0]) + 1 if v else 1
            d[key] = [str(n), v[1] if v else time.time() + ttl]
            self._save(d)
            return n

    def expire(self, key, ttl):
        with self.lock:
            d = self._load()
            if key in d:
                d[key][1] = time.time() + ttl
                self._save(d)

    def mget(self, *keys):
        with self.lock:
            d = self._load()
            return [d[k][0] if k in d else None for k in keys]

    # sets are stored as a JSON list of strings
    def sadd(self, key, *members):
        with self.lock:
            d = self._load()
            cur = json.loads(d[key][0]) if key in d else []
            d[key] = [json.dumps(sorted(set(cur) | set(members))), d[key][1] if key in d else 0]
            self._save(d)

    def srem(self, key, *members):
        with self.lock:
            d = self._load()
            if key in d:
                d[key][0] = json.dumps(sorted(set(json.loads(d[key][0])) - set(members)))
                self._save(d)

    def smembers(self, key):
        with self.lock:
            v = self._load().get(key)
            return json.loads(v[0]) if v else []

    # sorted sets are stored as a JSON object {member: score}
    def zadd(self, key, score, member):
        with self.lock:
            d = self._load()
            cur = json.loads(d[key][0]) if key in d else {}
            cur[member] = float(score)
            d[key] = [json.dumps(cur), 0]
            self._save(d)

    def zrem(self, key, member):
        with self.lock:
            d = self._load()
            if key in d:
                cur = json.loads(d[key][0]); cur.pop(member, None)
                d[key][0] = json.dumps(cur)
                self._save(d)

    def zdue(self, key, max_score, count):
        with self.lock:
            v = self._load().get(key)
            cur = json.loads(v[0]) if v else {}
            return [m for m, s in sorted(cur.items(), key=lambda x: x[1]) if s <= max_score][:count]

    def scan_keys(self, pattern, limit=100_000):
        import fnmatch
        with self.lock:
            return [k for k in self._load() if fnmatch.fnmatchcase(k, pattern)][:limit]


_store = None
_store_lock = threading.Lock()


def get_store():
    global _store
    with _store_lock:
        if _store is None:
            url = os.environ.get("KV_REST_API_URL") or os.environ.get("UPSTASH_REDIS_REST_URL")
            token = os.environ.get("KV_REST_API_TOKEN") or os.environ.get("UPSTASH_REDIS_REST_TOKEN")
            if url and token:
                _store = UpstashStore(url, token)
            elif os.environ.get("VERCEL"):
                raise StoreError("database not configured: connect Upstash Redis to this Vercel project")
            else:
                _store = FileStore(ROOT / ".localdata" / "store.json")
        return _store

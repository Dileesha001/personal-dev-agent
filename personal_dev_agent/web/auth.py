"""Expiring, revocable single-owner sessions for the loopback preview."""
import hashlib
import hmac
import secrets
import re
import threading
import time
from http.cookies import SimpleCookie, CookieError


class OwnerAuth:
    def __init__(self, secret, *, owner_id="local-owner", ttl=1800, clock=time.monotonic):
        if not isinstance(secret, str) or not 32 <= len(secret) <= 512 or not all(32 <= ord(c) <= 126 for c in secret):
            raise ValueError("AGENT_OWNER_SECRET must contain 32-512 printable ASCII characters")
        if not owner_id or not 0 < ttl <= 86400:
            raise ValueError("Invalid owner or session lifetime")
        self._digest = hashlib.sha256(secret.encode()).digest()
        self.owner_id, self.ttl, self.clock = owner_id, ttl, clock
        self._sessions, self._attempts = {}, []
        self._lock = threading.Lock()

    def login(self, secret):
        with self._lock:
            now = self.clock()
            self._attempts = [stamp for stamp in self._attempts if stamp > now - 60]
            if len(self._attempts) >= 5:
                return None
            self._attempts.append(now)
            if (not isinstance(secret, str) or not 32 <= len(secret) <= 512
                    or not all(32 <= ord(c) <= 126 for c in secret)):
                return None
            if not hmac.compare_digest(
                    hashlib.sha256(secret.encode()).digest(), self._digest):
                return None
            self._sessions = {key: expiry for key, expiry in self._sessions.items() if expiry > now}
            if len(self._sessions) >= 16:
                del self._sessions[next(iter(self._sessions))]
            token = secrets.token_urlsafe(32)
            self._sessions[hashlib.sha256(token.encode()).digest()] = now + self.ttl
            return token

    def issue_session(self):
        """Issue an authenticated session token directly for verified loopback desktop bootstrap."""
        with self._lock:
            now = self.clock()
            self._sessions = {key: expiry for key, expiry in self._sessions.items() if expiry > now}
            if len(self._sessions) >= 16:
                del self._sessions[next(iter(self._sessions))]
            token = secrets.token_urlsafe(32)
            self._sessions[hashlib.sha256(token.encode()).digest()] = now + self.ttl
            return token

    def _key(self, cookie):
        try:
            if not isinstance(cookie, str) or sum(
                    part.partition("=")[0].strip() == "agent_session" for part in cookie.split(";")) != 1:
                return None
            parsed = SimpleCookie()
            parsed.load(cookie or "")
            token = parsed["agent_session"].value
            return hashlib.sha256(token.encode()).digest() if re.fullmatch(r"[A-Za-z0-9_-]{43}", token) else None
        except (CookieError, KeyError):
            return None

    def owner(self, cookie):
        with self._lock:
            key = self._key(cookie)
            if self._sessions.get(key, 0) <= self.clock():
                self._sessions.pop(key, None)
                return None
            return self.owner_id

    def logout(self, cookie):
        with self._lock:
            self._sessions.pop(self._key(cookie), None)

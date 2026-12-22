"""Local settings and short-lived login state owned by one visible host."""

import base64
from dataclasses import asdict, dataclass
import hmac
import json
import os
from pathlib import Path
import re
import secrets
import tempfile
import time

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa

from .envelope import seal, unseal

PROFILE = Path.home() / ".config/freedesktop/profile.json"


@dataclass(frozen=True)
class Profile:
    username: str
    password: str

    def __post_init__(self):
        if not re.fullmatch(r"[a-zA-Z0-9_.\-\u4e00-\u9fff]{1,32}", self.username):
            raise ValueError("ID 可用中英文、数字、点、短横线和下划线，最多 32 个字符")
        if not re.fullmatch("[0-9]{6}", self.password):
            raise ValueError("密码需为 6 位数字")

    @staticmethod
    def new_password():
        return f"{secrets.randbelow(1_000_000):06}"

    @classmethod
    def load(cls, path=PROFILE):
        if not path.exists():
            profile = cls(
                str(secrets.randbelow(900_000_000) + 100_000_000), cls.new_password()
            )
            profile.save(path)
            return profile
        if (
            path.is_symlink()
            or path.stat().st_uid != os.getuid()
            or path.stat().st_mode & 0o077
        ):
            raise ValueError("请将个人配置文件设为仅本人可读写")
        return cls(**json.loads(path.read_text(encoding="utf8")))

    def save(self, path=PROFILE):
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=path.parent) as tmp:
            stage = Path(tmp) / "profile.json"
            stage.write_text(json.dumps(asdict(self)), encoding="utf8")
            stage.chmod(0o600)
            stage.replace(path)


class Login:
    """A challenge and a session key are each consumed exactly once."""

    def __init__(self, profile):
        self.profile = profile
        self.private = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        self.public = self.private.public_key().public_bytes(
            serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo
        )
        self.pending = {}
        self.attempts = 0
        self.blocked_until = 0
        self.ticket = None
        self.ticket_until = 0
        self.retry_ticket = self.resuming = None

    def issue_ticket(self, *, wait_for_ack=False):
        """Only send over the established encrypted session."""
        # If the new ticket is lost in transit, only the ticket used for this
        # recovery may be retried, and only until its original expiration.
        self.retry_ticket = self.resuming if wait_for_ack else None
        self.resuming = None
        self.ticket = os.urandom(32)
        self.ticket_until = None
        return base64.b64encode(self.ticket).decode()

    def confirm_ticket(self):
        self.retry_ticket = None

    def disconnected(self):
        self.resuming = None
        if self.ticket_until is None:
            self.ticket_until = time.monotonic() + 60

    def revoke(self):
        self.retry_ticket = self.resuming = None
        self.ticket = None
        self.ticket_until = 0

    def handle(self, wire, ice):
        if not re.fullmatch(r"[HLO][0-9a-f]{32}[A-Za-z0-9+/=]{0,65536}", wire):
            raise ValueError("Invalid request")
        kind, sid, data = wire[0], wire[1:33], wire[33:]
        now = time.monotonic()
        self.pending = {
            sid: item for sid, item in self.pending.items() if now < item[0]
        }
        if now < self.blocked_until:
            return sid, "B", None
        if kind == "H":
            if len(self.pending) >= 64:
                return sid, "B", None
            challenge = os.urandom(16)
            self.pending[sid] = (now + 35, "L", challenge)
            return sid, "P" + base64.b64encode(challenge + self.public).decode(), None
        item = self.pending.pop(sid, None)
        if not item or item[1] != kind:
            return sid, "E", None
        if kind == "L":
            try:
                raw = self.private.decrypt(
                    base64.b64decode(data, validate=True),
                    padding.OAEP(
                        mgf=padding.MGF1(hashes.SHA256()),
                        algorithm=hashes.SHA256(),
                        label=sid.encode(),
                    ),
                )
            except ValueError:
                return sid, "E", None
            if len(raw) not in (54, 80) or raw[:16] != item[2]:
                return sid, "E", None
            resumed = None
            if len(raw) == 80:
                if not self.ticket_until or now >= self.ticket_until:
                    return sid, "E", None
                if hmac.compare_digest(raw[16:48], self.ticket):
                    resumed = (self.ticket, self.ticket_until)
                elif (
                    self.retry_ticket
                    and now < self.retry_ticket[1]
                    and hmac.compare_digest(raw[16:48], self.retry_ticket[0])
                ):
                    resumed = self.retry_ticket
                else:
                    return sid, "E", None
            elif not hmac.compare_digest(raw[16:22], self.profile.password.encode()):
                self.attempts += 1
                if self.attempts >= 5:
                    self.attempts = 0
                    self.blocked_until = now + 60
                    return sid, "B", None
                return sid, "E", None
            self.attempts = 0
            key = raw[-32:]
            self.pending[sid] = (now + 35, "O", key, resumed)
            return sid, "A" + seal(key, "ice", sid, ice), None
        key = item[2]
        remote, sdp = unseal(key, "offer", data)
        if remote != sid:
            return sid, "E", None
        self.resuming = item[3]
        self.pending.clear()
        return sid, None, (key, sdp)

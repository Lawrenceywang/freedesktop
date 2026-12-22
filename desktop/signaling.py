"""Outbound-only HTTPS signaling. No screen capture or control messages here."""

import socket
import json
import os
import re
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

from .envelope import room

PAGES = "https://lawrenceywang.github.io/freedesktop/?v=0.2.6"
PIPE = "https://ppng.io/"
CONFIG = Path.home() / ".config/freedesktop/config.json"


@dataclass(frozen=True)
class Settings:
    site: str = ""
    token: str = ""
    direct: bool = False

    @classmethod
    def load(cls, path=None, direct=False):
        file = path or CONFIG
        cfg = (
            json.loads(file.read_text(encoding="utf-8"))
            if path or file.is_file()
            else {}
        )
        site = os.getenv("FD_SITE", cfg.get("site", "")).rstrip("/")
        token = os.getenv("FD_HOST_TOKEN", cfg.get("token", ""))
        if site or token:
            url = urlsplit(site)
            local = url.scheme == "http" and url.hostname in ("127.0.0.1", "localhost")
            if (
                (url.scheme != "https" and not local)
                or not url.hostname
                or url.username
                or url.path
                or url.query
                or url.fragment
                or len(token) < 32
            ):
                raise ValueError(
                    "请设置 HTTPS 站点根地址 site 和至少 32 字符的主机 token"
                )
            host = url.hostname.encode("idna").decode()
            if ":" in host:
                host = f"[{host}]"
            port = url.port or (443 if url.scheme == "https" else 80)
            default = port == (443 if url.scheme == "https" else 80)
            site = f"{url.scheme}://{host}" + ("" if default else f":{port}")
        return cls(site, token, direct or cfg.get("direct", False))


@dataclass(frozen=True)
class Offer:
    wire: str
    ticket: str = ""
    ice: tuple = ()


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


class HttpClient(urllib.request.HTTPSHandler, urllib.request.HTTPHandler):
    """Use urllib proxy handling, keeping the pending socket interruptible."""

    def __init__(self):
        super().__init__()
        self.connection = self.response_socket = None
        self.closed = False
        self.http = urllib.request.build_opener(NoRedirect, self)

    def do_open(self, http_class, request, **kwargs):
        def create(*args, **options):
            if self.closed:
                raise ConnectionAbortedError()
            self.connection = http_class(*args, **options)
            return self.connection

        response = super().do_open(create, request, **kwargs)
        # urllib detaches HTTPConnection.sock once the headers have arrived.
        # A blocked body read still needs to be interruptible on Pause.
        raw = getattr(getattr(response, "fp", None), "raw", None)
        self.response_socket = getattr(raw, "_sock", None)
        if self.closed:
            self.close()
            response.close()
            raise ConnectionAbortedError()
        return response

    def close(self):
        self.closed = True
        for sock in (getattr(self.connection, "sock", None), self.response_socket):
            if sock is None:
                continue
            try:
                sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass


class Signaling(HttpClient):
    def __init__(self, settings, profile):
        super().__init__()
        self.settings = settings
        self.room = room(profile.username, None if settings.site else profile.password)

    def request(self, path, data=None):
        headers = {"Cache-Control": "no-store", "Content-Type": "text/plain"}
        if self.settings.site:
            headers["Authorization"] = "Bearer " + self.settings.token
        url = (self.settings.site + "/api/" if self.settings.site else PIPE) + path
        request = urllib.request.Request(
            url, data.encode("ascii") if data else None, headers
        )
        with self.http.open(request, timeout=15 if data else 40) as response:
            body = response.read(98305)
            if len(body) > 98304:
                raise ValueError("Signaling response too large")
            return body.decode("ascii")

    def wait(self):
        if not self.settings.site:
            return Offer(self.request("fd-remote2-" + self.room))
        data = self.request(
            "wait/" + self.room + ("?direct=1" if self.settings.direct else "")
        )
        if not data:
            return None
        obj = json.loads(data)
        if not re.fullmatch("[a-f0-9]{40}", obj["ticket"]):
            raise ValueError("Invalid ticket")
        return Offer(obj["offer"], obj["ticket"], tuple(obj["ice"]))

    def answer(self, offer, sid, wire):
        if self.settings.site:
            self.request("answer/" + offer.ticket, wire)
        elif "Sent successfully" not in self.request(
            "fd-remote2-" + offer.wire[0] + "-" + sid, wire
        ):
            raise ConnectionError("浏览器未接收应答")

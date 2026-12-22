"""AES-GCM envelopes for ICE credentials and session descriptions."""

import base64
import hashlib
import json
import os
import re
import time
import zlib

from cryptography.hazmat.primitives.ciphers.aead import AESGCM


def room(username, public_password=None):
    name = ("freedesktop/v2/" + username.lower()).encode()
    if public_password is not None:
        # A public mailbox has no host token. An ID alone must not disclose
        # where a public host listens for its next request.
        return hashlib.pbkdf2_hmac(
            "sha256", public_password.encode(), name, 600_000, 20
        ).hex()
    return hashlib.sha256(name).hexdigest()[:40]


def seal(key, direction, sid, data):
    body = json.dumps({"sid": sid, "t": int(time.time()), "data": data}).encode()
    iv = os.urandom(12)
    encrypted = AESGCM(key).encrypt(iv, zlib.compress(body), direction.encode())
    return base64.b64encode(iv + encrypted).decode()


def unseal(key, direction, wire):
    if not isinstance(wire, str) or len(wire) > 65536:
        raise ValueError("Invalid message length")
    data = base64.b64decode(wire, validate=True)
    compressed = AESGCM(key).decrypt(data[:12], data[12:], direction.encode())
    decoder = zlib.decompressobj()
    body = decoder.decompress(compressed, 65536)
    if not decoder.eof:
        raise ValueError("Invalid message")
    doc = json.loads(body)
    if not re.fullmatch("[a-f0-9]{32}", doc["sid"]):
        raise ValueError("Invalid session ID")
    if type(doc["t"]) is not int or abs(time.time() - doc["t"]) > 90:
        raise ValueError("Expired message")
    sdp = doc["data"]
    if (
        direction == "offer"
        and isinstance(sdp, dict)
        and set(sdp) == {"transport", "viewer"}
        and sdp["transport"] == "https-v1"
        and isinstance(sdp["viewer"], str)
        and re.fullmatch(r"(?:a=x-fd-viewer:[0-9a-f]{16}\r\n)?", sdp["viewer"])
    ):
        return doc["sid"], sdp
    if (
        not isinstance(sdp, str)
        or "a=candidate:" not in sdp
        or "a=fingerprint:" not in sdp
    ):
        raise ValueError("Incomplete SDP")
    return doc["sid"], sdp

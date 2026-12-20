"""Short-lived, authenticated SDP envelopes. No frame or input traffic here."""
import base64
import hashlib
import json
import os
import re
import time
import zlib
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

STUN = "stun:stun.cloudflare.com:3478"
RETRY_STUN = "stun:stun.l.google.com:19302"


def topic(key):
    return "freedesktop010" + hashlib.sha256(key).hexdigest()[:40]


def validate(sdp, *, allow_turn=False):
    if not isinstance(sdp, str) or len(sdp) > 30000:
        raise ValueError("bad SDP")
    if not allow_turn and re.search(r"\btyp\s+relay\b", sdp, re.I):
        raise ValueError("relay refused")
    if "a=candidate:" not in sdp or "a=fingerprint:" not in sdp:
        raise ValueError("no candidates or DTLS fingerprint")


def seal(key, direction, sid, sdp, *, allow_turn=False):
    validate(sdp, allow_turn=allow_turn)
    data = json.dumps(dict(sid=sid, t=int(time.time()), sdp=sdp)).encode()
    nonce = os.urandom(12)
    payload = AESGCM(key).encrypt(nonce, zlib.compress(data), direction.encode())
    wire = base64.b64encode(nonce + payload).decode()
    if len(wire) > 4000:
        raise ValueError("signaling message too large")
    return wire


def unseal(key, direction, wire, *, allow_turn=False):
    if not isinstance(wire, str) or len(wire) > 4000:
        raise ValueError("size")
    payload = base64.b64decode(wire, validate=True)
    data = AESGCM(key).decrypt(payload[:12], payload[12:], direction.encode())
    decoder = zlib.decompressobj()
    obj = json.loads(decoder.decompress(data, 35000))
    if not decoder.eof or not re.fullmatch("[a-f0-9]{32}", obj["sid"]):
        raise ValueError("invalid envelope")
    if type(obj["t"]) != int or abs(time.time() - obj["t"]) > 90:
        raise ValueError("expired")
    validate(obj["sdp"], allow_turn=allow_turn)
    return obj["sid"], obj["sdp"]

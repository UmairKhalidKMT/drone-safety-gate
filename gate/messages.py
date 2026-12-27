"""Strict message parsing and signatures. Everything arriving from outside is untrusted."""
import json
import math

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey

MAX_MESSAGE_BYTES = 2048


class BadMessage(ValueError):
    pass


def _no_duplicates(pairs):
    out = {}
    for key, value in pairs:
        if key in out:
            raise BadMessage(f"field given twice: {key}")
        out[key] = value
    return out


def _no_constants(name):
    raise BadMessage(f"not a real number: {name}")


def parse(line: bytes) -> dict:
    if len(line) > MAX_MESSAGE_BYTES:
        raise BadMessage("message too long")
    try:
        message = json.loads(line.decode("utf-8"), object_pairs_hook=_no_duplicates,
                             parse_constant=_no_constants)
    except BadMessage:
        raise
    except (ValueError, RecursionError) as error:
        raise BadMessage("not valid JSON") from error
    if not isinstance(message, dict):
        raise BadMessage("message must be an object")
    return message


def number(message: dict, field: str) -> float:
    value = message.get(field)
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise BadMessage(f"{field} must be a number")
    try:
        value = float(value)
    except OverflowError as error:
        raise BadMessage(f"{field} is too large") from error
    if not math.isfinite(value):
        raise BadMessage(f"{field} must be a finite number")
    return value


def only_fields(message: dict, allowed: set):
    extra = set(message) - allowed
    if extra:
        raise BadMessage(f"unexpected field: {sorted(extra)[0][:40]}")


def canonical(message: dict) -> bytes:
    """One exact byte form per message, so a signature covers exactly what is executed."""
    return json.dumps(message, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


def sign(private_key: Ed25519PrivateKey, message: dict) -> str:
    return private_key.sign(canonical(message)).hex()


def signature_ok(public_key: Ed25519PublicKey, message: dict, signature) -> bool:
    if not isinstance(signature, str):
        return False
    try:
        public_key.verify(bytes.fromhex(signature), canonical(message))
        return True
    except (InvalidSignature, ValueError):
        return False


def load_private(path) -> Ed25519PrivateKey:
    with open(path, "rb") as f:
        return serialization.load_pem_private_key(f.read(), password=None)


def load_public(path) -> Ed25519PublicKey:
    with open(path, "rb") as f:
        return serialization.load_pem_public_key(f.read())

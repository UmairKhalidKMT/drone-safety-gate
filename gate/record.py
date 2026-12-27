"""A record where any later edit, removal or cut-off can be detected."""
import hashlib
import os
import time

from . import messages

START = "0" * 64


def _digest(entry: dict) -> str:
    return hashlib.sha256(messages.canonical(entry)).hexdigest()


class Record:
    def __init__(self, path, private_key, clock=time.time):
        self._file = os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb")
        self._key = private_key
        self._clock = clock
        self._previous = START
        self._number = 0

    def write(self, event: str, **details):
        entry = {"n": self._number, "t": round(self._clock(), 3), "event": event,
                 "details": details, "previous": self._previous}
        digest = _digest(entry)
        line = {**entry, "hash": digest, "signature": self._key.sign(digest.encode()).hex()}
        self._file.write(messages.canonical(line) + b"\n")
        self._file.flush()
        self._previous = digest
        self._number += 1

    def close(self):
        self.write("record_closed")
        os.fsync(self._file.fileno())
        self._file.close()


def verify(path, public_key) -> tuple:
    """Return (entries, problem). A missing closing entry means a crash or a cut-off record."""
    entries, previous = [], START
    with open(path, "rb") as f:
        for number, line in enumerate(f):
            try:
                entry = messages.json.loads(line)
                digest, signature = entry.pop("hash"), bytes.fromhex(entry.pop("signature"))
                if entry["n"] != number or entry["previous"] != previous or _digest(entry) != digest:
                    return entries, f"entry {number} was changed, moved or removed"
                public_key.verify(signature, digest.encode())
            except Exception:
                return entries, f"entry {number} is damaged or was not written by this gate"
            previous = digest
            entries.append(entry)
    if not entries or entries[-1]["event"] != "record_closed":
        return entries, "the record does not end properly: the gate stopped early or the end was cut off"
    return entries, None

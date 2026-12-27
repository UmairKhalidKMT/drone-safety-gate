"""Make the keys for two people and the gate, and have both people sign the rules."""
import json
import os
import sys
from pathlib import Path

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from gate import messages  # noqa: E402
from gate.rules import Rules  # noqa: E402


def make(folder: Path, rules_path: Path):
    folder.mkdir(parents=True, exist_ok=True)
    rules = messages.parse(rules_path.read_bytes())
    Rules.from_dict(rules)
    signatures = {}
    for name in ("person_a", "person_b", "gate"):
        key = Ed25519PrivateKey.generate()
        private = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                    serialization.NoEncryption())
        with os.fdopen(os.open(folder / f"{name}.private.pem", os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "wb") as f:
            f.write(private)
        (folder / f"{name}.public.pem").write_bytes(key.public_key().public_bytes(
            serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo))
        if name != "gate":
            signatures[name] = messages.sign(key, rules)
    (folder / "rules.signatures.json").write_text(json.dumps(signatures, indent=2) + "\n")


if __name__ == "__main__":
    root = Path(__file__).resolve().parent.parent
    make(root / "keys", root / "rules.json")
    print("Keys and signatures are in", root / "keys")

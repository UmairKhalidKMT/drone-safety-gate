import json
import random

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from conftest import ROOT
from gate import messages
from gate.record import Record, verify
from gate.rules import Position, Rules, load_signed

RULES = messages.parse((ROOT / "rules.json").read_bytes())


def test_straight_flight_between_allowed_points_never_leaves_the_area():
    rules, rng = Rules.from_dict(RULES), random.Random(1)
    points = []
    while len(points) < 200:
        p = Position(rng.uniform(-80, 160), rng.uniform(-120, 130), 20)
        if not rules.broken_by_move(p, 5):
            points.append(p)
    for a, b in zip(points, points[1:]):
        for step in range(21):
            t = step / 20
            assert rules.edge_distance(a.north + (b.north - a.north) * t, a.east + (b.east - a.east) * t) >= 5 - 1e-6


def test_known_points():
    rules = Rules.from_dict(RULES)
    assert rules.edge_distance(0, 0) == pytest.approx(60)
    assert rules.edge_distance(-70, 0) == pytest.approx(-10)
    for p in (Position(400, 5, 90), Position(-90, -300, 1), Position(130, 20, 59.5)):
        assert not rules.broken_by_move(rules.nearest_allowed(p), 5)


@pytest.mark.parametrize("change", [
    {"area_m": [[-60, -90], [-60, 90], [0, 0], [80, 110], [100, -100]]}, {"area_m": RULES["area_m"][::-1]},
    {"area_m": [[-60, 0], [90, 60], [0, -90], [0, 90], [90, -60]]}, {"area_m": [[50, 50], [50, 90], [90, 90]]}, {"max_height_m": 6}, {"max_speed_mps": 1}])
def test_unsafe_rule_files_are_rejected(change):
    with pytest.raises(ValueError):
        Rules.from_dict({**RULES, **change})


def test_rules_need_two_different_valid_signatures(tmp_path):
    a, b, stranger = (Ed25519PrivateKey.generate() for _ in range(3))
    public = {"person_a": a.public_key(), "person_b": b.public_key()}
    rules_file, signature_file = tmp_path / "rules.json", tmp_path / "signatures.json"

    def load(rules, signatures):
        rules_file.write_text(json.dumps(rules))
        signature_file.write_text(json.dumps(signatures))
        return load_signed(rules_file, signature_file, public)

    good = {"person_a": messages.sign(a, RULES), "person_b": messages.sign(b, RULES)}
    assert load(RULES, good)[1] == ["person_a", "person_b"]
    for bad in ({"person_a": good["person_a"]}, {**good, "person_b": good["person_a"]},
                {**good, "person_b": messages.sign(stranger, RULES)}):
        with pytest.raises(PermissionError):
            load(RULES, bad)
    with pytest.raises(PermissionError):
        load({**RULES, "max_height_m": 500}, good)


def test_any_change_to_the_record_is_noticed(tmp_path):
    key = Ed25519PrivateKey.generate()
    path = tmp_path / "record.jsonl"
    record = Record(path, key)
    for i in range(5):
        record.write("ai_refused", number=i)
    record.close()
    assert path.stat().st_mode & 0o777 == 0o600
    assert verify(path, key.public_key())[1] is None
    lines = path.read_bytes().splitlines(keepends=True)
    changes = [lines[:2] + [lines[2].replace(b'"number":2', b'"number":9')] + lines[3:],
               lines[:2] + lines[3:], lines[:-1], [lines[1], lines[0]] + lines[2:], lines + [lines[-1]], []]
    for changed in changes:
        path.write_bytes(b"".join(changed))
        assert verify(path, key.public_key())[1]
    path.write_bytes(b"".join(lines))
    assert verify(path, Ed25519PrivateKey.generate().public_key())[1]

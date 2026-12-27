"""Check that a flight record has not been changed: check_record.py record.jsonl gate.public.pem"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from gate import messages  # noqa: E402
from gate.record import verify  # noqa: E402

entries, problem = verify(sys.argv[1], messages.load_public(sys.argv[2]))
print(f"{len(entries)} entries read.", problem or "The record is complete and unchanged.")
sys.exit(1 if problem else 0)

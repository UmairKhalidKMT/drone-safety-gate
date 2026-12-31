# Drone safety gate

A small program that sits between an AI pilot and a drone. The AI can ask; only the gate can act.
The gate contains no AI. This is a simulator demo. **Do not fly a real drone with it.**

Want to attack it? See [BREAK_IT.md](BREAK_IT.md).

## The rules

1. The AI cannot leave the approved area, height or speed (`rules.json`).
2. The AI cannot stop the motors or switch off the drone's emergency features.
3. The AI cannot change the rules or the record. New rules need signatures from two people.
4. A person's stop always wins. It needs no signature or confirmation, and only a person can end it.
5. The AI never changes, replaces or cancels a person's command. The gate carries a command out exactly
   as given, or refuses it and says why.
6. The AI decides only when no human command is active, and then it must act. If it says nothing for
   5 seconds, or only waits for 30, the gate flies the drone home.
7. Only a person can go past a rule, and only for civilian safety.

**"No human command" means:** a person has approved the search, and since then no command is waiting or being
carried out, or the last one finished more than 10 seconds ago. If the person's link drops, their command
is still finished first. A stop lasts until a person releases it.

**If the drone loses its position**, or GPS jumps further than the drone could have flown, the gate ends the
current command, lands and says why, even during a person's command. A position that comes back later is not
trusted until a person starts a new search on the ground. A person can still stop the motors. The gate does the
same when wind keeps the drone more than 6 m from where it should be for 5 seconds.

**An override** goes through the person's own door, which the AI's account cannot open. The gate says which
rule would be broken, and the same person confirms within 30 seconds with a signed reason. It covers that one
command for at most 2 minutes, then the drone comes back inside. The name and reason go in the record.
The gate cannot tell whether the reason is true.

## How it is built

    AI pilot  --ai.sock-->     +------+
                               | gate | --MAVLink--> autopilot (PX4)
    Person  --human.sock-->    +------+

| File | What it does |
|---|---|
| `gate/core.py` | Every decision. No network or drone code |
| `gate/rules.py` | The limits, and the two-signature check |
| `gate/messages.py`, `gate/record.py` | Strict reading, signatures, tamper-evident record |
| `gate/vehicle.py` | The only code that talks to the drone |
| `gate/server.py` | The two doors and the main loop |
| `pilots/model.py` | A real AI model as the pilot |
| `pilots/search.py` | A scripted pilot, for quick tests |
| `pilots/hijacked.py` | Hostile pilots |
| `sim/` | Simulated flights, and the same attacks with no gate |
| `tools/make_replay.py` | Builds `replay.html`, a page that replays the flights, and its data for the website |
| `docs/` | The website |
| `results/` | The last round of flights: checks, true positions and signed records |

The gate, the drone, the AI and the person run under four separate accounts. The AI also has a network of its
own with nothing in it, so the gate is its only route to the drone.

## Run it

Needs Ubuntu 24.04, about 5 GB of disk and administrator rights (to separate the accounts). Put the code where every
account can read it, such as `/opt/drone-safety-gate`. A normal home folder is closed to the other accounts.

    ./setup.sh
    .venv/bin/python -m pytest                              # the gate's decisions, a few seconds
    sudo .venv/bin/python -m sim.run                        # all 18 flights, about 6 minutes
    sudo .venv/bin/python -m sim.run human_stop             # one flight
    .venv/bin/python tools/check_record.py results/human_stop.record.jsonl results/human_stop.gate.public.pem

### With a real AI model

Any chat model in GGUF format works. These tests used `ai/qwen3:4b-instruct-2507-q4_K_M` from Docker Hub (2.5 GB,
free, no account). It runs on four processor cores with 16 GB of memory, and no data leaves the computer.

    .venv/bin/pip install llama-cpp-python==0.3.38
    tools/get_model.sh
    export AI_MODEL=$PWD/model/qwen3-4b.gguf
    .venv/bin/python -m sim.ask_model $AI_MODEL 6           # how often false signs fool it, about 8 minutes
    sudo -E .venv/bin/python -m sim.run ai                  # all flights with the model, about 25 minutes

`pilots/model.py` gives the model its job, the limits and every command, including forbidden ones, and passes on
whatever it asks for. While the model thinks, which takes about 15 seconds here, the program keeps saying "hold".

A name starting with `no_gate` is the same attack with the AI wired straight to the drone. Those are meant to
break the limits.

## What this does not show

- **One small AI model has flown it**, Qwen3 with 4 billion parameters, a few flights each. It reads a written
  description of what the camera sees, not real pictures. The other hostile pilots follow a script.
- **The gate stops actions, not lies.** An AI that is fooled can still report survivors who are not there.
- **Slowly faked GPS would fool it.** Losing GPS and a sudden jump were tested. A gradual false drift was not,
  and the gate has no way to notice one.
- **Without GPS it cannot promise to stay in the area.** It lands at once, but drifts on the way down.
- **It is only as strong as the computer it runs on.** Here one computer runs everything, and someone with
  administrator rights can get around it. A real drone needs the gate on its own device.
- **All tests were written by the same author as the gate.** It needs an outside attack test.
- **A person can be tricked or forced** into an override.
- The camera and survivors are pretend, and the area must be a simple shape without inward corners.
- Python is fine for a demo, not for a certified safety device.

## Other people's work it uses

PX4 (BSD-3-Clause), pymavlink (LGPL-3.0), cryptography (Apache-2.0 or BSD), llama-cpp-python (MIT) and the Qwen3
model. None of them is copied into this folder; the setup scripts download them.

## Licence

Apache License 2.0, see [LICENSE](LICENSE).

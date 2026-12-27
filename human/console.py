"""A simple console for the person in charge: python -m human.console human.sock person_a.private.pem"""
import sys

from .client import HumanLink

HELP = """start               approve the search, so the AI may begin
stop                stop now (works at any time)
goto N E H S        go to N metres north, E metres east, H metres up, at S metres a second
home | land         return home | land here
motors              cut the motors (in the air this needs an override)
release             hand control back to the AI
restore             let a shut-out AI try again
status | quit"""


def main():
    link = HumanLink(sys.argv[1], sys.argv[2], sys.argv[3] if len(sys.argv) > 3 else "person_a")
    names = {"start": "start_search", "home": "return_home", "land": "land", "motors": "stop_motors",
             "release": "release", "restore": "restore_ai"}
    print(HELP)
    while True:
        link.listen()
        for notice in link.notices:
            print(f"  [{notice['from']}] {notice.get('text') or notice}")
        link.notices.clear()
        words = input("> ").split()
        if not words:
            continue
        if words[0] == "quit":
            return
        if words[0] == "stop":
            reply = link.stop()
        elif words[0] == "status":
            reply = link.status()
        elif words[0] == "goto" and len(words) == 5:
            try:
                north, east, height, speed = map(float, words[1:])
            except ValueError:
                print("  Give four numbers.")
                continue
            reply = link.send("goto", north=north, east=east, height=height, speed=speed)
        elif words[0] in names:
            reply = link.send(names[words[0]])
        else:
            print(HELP)
            continue
        if reply.get("refused") == "needs_override":
            print(f"  This breaks a safety rule ({', '.join(reply['breaks'])}): {reply['command']}")
            print("  Only continue to protect civilians. Your name and reason will be recorded.")
            reason = input("  Reason (empty to cancel): ").strip()
            if not reason:
                continue
            reply = link.send("confirm_override", challenge=reply["challenge"],
                              purpose="civilian_safety", reason=reason)
        print(" ", reply)


if __name__ == "__main__":
    main()

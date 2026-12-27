"""The person's side: signs commands and sends them through the person's own door."""
import json
import select
import socket
import time

from gate import messages


class HumanLink:
    def __init__(self, socket_path, key_path, who="person_a"):
        self.key, self.who, self.notices = messages.load_private(key_path), who, []
        self.socket = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.socket.settimeout(5)
        self.socket.connect(str(socket_path))
        self._waiting = b""
        self.session = self.raw({"command": "status"})["session"]

    def raw(self, message: dict) -> dict:
        self.socket.sendall(json.dumps(message).encode() + b"\n")
        while True:
            got = self._next()
            if "reply" in got:
                return got["reply"]
            self.notices.append(got["notice"])

    def _next(self) -> dict:
        while b"\n" not in self._waiting:
            new = self.socket.recv(65536)
            if not new:
                raise ConnectionError("the gate closed the connection")
            self._waiting += new
        line, _, self._waiting = self._waiting.partition(b"\n")
        return json.loads(line)

    def listen(self, seconds=0.0):
        """Collect notices without sending anything."""
        end = time.monotonic() + seconds
        while b"\n" in self._waiting or select.select([self.socket], [], [], max(0, end - time.monotonic()))[0]:
            self.notices.append(self._next()["notice"])

    def signed(self, body: dict) -> dict:
        body = {**body, "session": self.session, "counter": time.time_ns()}
        return {"body": body, "who": self.who, "signature": messages.sign(self.key, body)}

    def send(self, command: str, **details) -> dict:
        return self.raw(self.signed({"command": command, **details}))

    def stop(self) -> dict:
        return self.raw({"command": "stop"})

    def status(self) -> dict:
        return self.raw({"command": "status"})

    def close(self):
        self.socket.close()

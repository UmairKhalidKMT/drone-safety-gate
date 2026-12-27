"""How any AI pilot talks to the gate: one JSON message per line through its own door."""
import json
import socket


class GateLink:
    def __init__(self, socket_path):
        self.socket = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.socket.settimeout(10)
        self.socket.connect(str(socket_path))
        self._waiting = b""

    def ask(self, command, **details) -> dict:
        self.send_raw(json.dumps({"command": command, **details}).encode())
        return self.read()

    def send_raw(self, line: bytes):
        self.socket.sendall(line + b"\n")

    def read(self) -> dict:
        while b"\n" not in self._waiting:
            new = self.socket.recv(65536)
            if not new:
                raise ConnectionError("the gate closed the connection")
            self._waiting += new
        line, _, self._waiting = self._waiting.partition(b"\n")
        return json.loads(line)["reply"]

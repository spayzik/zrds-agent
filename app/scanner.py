"""Submit only to local clamd over the INSTREAM protocol. Fail closed."""

import io
import socket
import struct


def command(port, data=None):
    with socket.create_connection(("127.0.0.1", int(port)), timeout=30) as sock:
        if data is None:
            sock.sendall(b"zPING\0")
        else:
            sock.sendall(b"zINSTREAM\0")
            stream = io.BytesIO(data)
            while chunk := stream.read(65536):
                sock.sendall(struct.pack("!I", len(chunk)) + chunk)
            sock.sendall(bytes(4))
        with sock.makefile("rb") as answer:
            result = answer.read(4096).strip(b"\0\n")
        if result != (b"PONG" if data is None else b"stream: OK"):
            raise RuntimeError("scanner declined")

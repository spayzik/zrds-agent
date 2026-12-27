"""Receive EML one at a time from the local CLI, with no host bind mount."""

import json
import sys

from .db import cfg, cutoff, db, scope
from .ingest import mark, register
from .state import freeze


def receive(stream):
    if not cfg.get("trusted_offline"):
        raise PermissionError("Требуется доверенный экспорт")
    count = 0
    with db() as c:
        c.execute("select pg_advisory_lock(hashtext(%s))", (scope,))
        for folder in cfg["folders"]:
            header = json.loads(stream.readline())
            if header.get("folder") != folder:
                raise ValueError("Разные профили загрузки")
            if not header["available"]:
                mark(c, scope, folder, error="Папка недоступна")
                c.commit()
                continue
            mark(c, scope, folder, error="Идёт сверка")
            c.commit()
            while record := json.loads(stream.readline()):
                size = record["size"]
                if size < 1:
                    raise ValueError("Пустой EML")
                raw = stream.read(size)
                if len(raw) != size:
                    raise EOFError("Передача прервана")
                register(c, scope, folder, record["path"], raw)
                mark(c, scope, folder, record["path"], "Идёт сверка")
                c.commit()
                count += 1
            mark(c, scope, folder)
            c.commit()
        if not c.execute(
            "select 1 from run where state in ('running','ready')"
        ).fetchone():
            freeze(c, scope, cutoff())
    print("Писем передано:", count)


if __name__ == "__main__":
    receive(sys.stdin.buffer)

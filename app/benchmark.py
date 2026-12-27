"""Run only on a provisioned internal evaluation host with an empty scope."""

import json
import resource
import sys
import time
from pathlib import Path

from .db import cfg, cutoff, db, enabled, scope
from .ingest import directory
from .qwen import MODEL
from .worker import drain


def evaluate(folder):
    if (
        not enabled("QWEN")
        or cfg.get("outbound")
        or not cfg.get("trusted_offline")
        or not cfg.get("scanner")
    ):
        raise SystemExit(
            "Нужны отдельная доверенная выборка, сканер, внутренний профиль Qwen и отключённая отправка"
        )
    with db() as c:
        if c.execute("select 1 from message where scope=%s", (scope,)).fetchone():
            raise SystemExit("Нужна новая область проверки")
    start = time.monotonic()
    directory(folder)
    sid = drain(at=cutoff())
    with db() as c:
        d = c.execute(
            "select data from snapshot where id=%s and scope=%s", (sid, scope)
        ).fetchone()["data"]
        calls = c.execute(
            """select count(*) calls, sum(bytes) bytes,count(*) filter(where result!='ok') failures,percentile_cont(.50) within group(order by ms) p50_ms,percentile_cont(.95) within group(order by ms) p95_ms from model_call where fragment=any(%s)""",
            ([f["id"] for f in d["fragments"]],),
        ).fetchone()
        paths = {v["id"]: v["paths"] for v in d["versions"]}
        elapsed = time.monotonic() - start
        summary = dict(
            snapshot=sid,
            model=MODEL,
            seconds=elapsed,
            completed=sum(v["state"] == "done" for v in d["versions"]),
            peak_kib=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
            partial=d["partial"],
            **calls,
        )
        print(json.dumps(summary, ensure_ascii=False))
        # Protected local output for adjudication, never a technical log.
        dest = Path(sys.argv[2])
        with dest.open("x") as out:
            dest.chmod(0o600)
            json.dump(
                dict(
                    metrics=summary,
                    paths=paths,
                    questions=d["q"],
                    applications=d["z"],
                    parts=d["parts"],
                    fragments=d["fragments"],
                ),
                out,
                ensure_ascii=False,
            )


if __name__ == "__main__":
    evaluate(sys.argv[1])

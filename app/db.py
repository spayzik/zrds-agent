import hashlib
import json
import os
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb as J  # noqa: F401

cfg = json.loads(
    os.getenv("ZRDS_PROFILE")
    or Path(os.getenv("ZRDS_CONFIG", "fixture/config.demo.json")).read_text()
)
if not cfg.get("demo"):
    for variable, name in (
        ("LLM_BASE_URL", "endpoint"),
        ("LLM_MODEL", "model"),
        ("LLM_TIMEOUT", "timeout"),
    ):
        if os.getenv(variable):
            cfg[name] = (
                int(os.environ[variable])
                if name == "timeout"
                else os.environ[variable].strip()
            )
    if "LLM_NON_THINKING" in os.environ:
        cfg["non_thinking"] = os.environ["LLM_NON_THINKING"].lower() in {
            "true",
            "1",
            "yes",
        }
demo = cfg.get("demo", False)
scope = cfg.get("scope", "demo")
zone = ZoneInfo(cfg["timezone"])


def now():
    return datetime.now(zone)


def cutoff():
    return datetime.fromisoformat(cfg["as_of"]) if demo else now()


def url():
    return os.environ["DATABASE_URL"]


def db():
    return psycopg.connect(
        url(), row_factory=dict_row, options="-c timezone=" + cfg["timezone"]
    )


def key(*values):
    h = hashlib.sha256()
    for v in values:
        b = v if isinstance(v, bytes) else str(v).encode()
        h.update(len(b).to_bytes(8, "big"))
        h.update(b)
    return h.hexdigest()


def blob(c, s, raw):
    k = key(s, raw)
    c.execute("insert into vault.blob values(%s,%s) on conflict do nothing", (k, raw))
    return k


def read(c, k):
    return c.execute("select raw from vault.blob where id=%s", (k,)).fetchone()["raw"]


def enabled(service):
    return (
        not demo
        and cfg.get("network") is True
        and os.getenv("ZRDS_" + service) == "enabled"
    )


def role(addr):
    return next(
        (
            r
            for r, l in [
                ("auditor", "auditor"),
                ("employee", "employees"),
                ("bank", "bank"),
            ]
            if addr and addr.lower() in [x.lower() for x in cfg[l]]
        ),
        "unknown",
    )

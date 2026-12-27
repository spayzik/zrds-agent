import hashlib
import io
import json
import resource
import time
import uuid
from pathlib import Path

import httpx
import openpyxl
import pytest
from fastapi.testclient import TestClient

from app import ingest, reports, worker
from app.api import app
from app.db import cutoff, db
from app.state import S, freeze


@pytest.fixture
def area(monkeypatch):
    s = uuid.uuid4().hex
    tokens = [uuid.uuid4().hex for _ in range(3)]
    users = {
        hashlib.sha256(token.encode()).hexdigest(): dict(
            scope=s if i < 2 else s + "x",
            rights=["view", "review", "export"] if i == 0 else ["view"],
            name="test",
        )
        for i, token in enumerate(tokens)
    }
    monkeypatch.setenv("ZRDS_USERS", json.dumps(users))
    return s, [
        TestClient(
            app, headers={"Authorization": "Bearer " + token, "X-ZRDS": "review"}
        )
        for token in tokens
    ]


def metrics(c, s, elapsed):
    r = c.execute(
        """select count(*) n,percentile_cont(.5) within group(order by extract(epoch from (finished-started))) p50,
 percentile_cont(.95) within group(order by extract(epoch from (finished-started))) p95,sum(tries-1) retries
 from run r join message_version v on v.id=r.version join message m on v.message=m.id where scope=%s and state='done'""",
        (s,),
    ).fetchone()
    r.update(
        c.execute(
            """select count(distinct p.id) parts,count(distinct p.id) filter(where p.state='error') errors,count(distinct p.id) filter(where p.state='cached') cached,
 count(distinct p.id) filter(where p.state='ready') pending,count(distinct f.id) fragments,count(mc.id) calls,coalesce(sum(mc.bytes),0) bytes
 from source_part p join message_version v on p.version=v.id join message m on m.id=v.message left join fragment f on f.part=p.id left join model_call mc on mc.fragment=f.id where scope=%s""",
            (s,),
        ).fetchone()
    )
    r.update(
        seconds=round(elapsed, 3),
        per_sec=round(r["n"] / elapsed, 2),
        peak_kib=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
        child_kib=resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss,
        cgroup_peak=int(Path("/sys/fs/cgroup/memory.peak").read_text()),
    )
    return r


def test_T08_T09_T10_T11_T12_T14_T15(area, monkeypatch):
    s, (client, viewer, other) = area
    monkeypatch.setattr(reports, "scope", s)
    reports.tick()
    with db() as c:
        assert not c.execute("select * from delivery where scope=%s", (s,)).fetchone()
    start = time.perf_counter()
    ingest.directory("fixture", s)
    sid = worker.drain(s, cutoff())
    path = "/api/" + sid + "/"
    with db() as c:
        d = c.execute("select data from snapshot where id=%s", (sid,)).fetchone()[
            "data"
        ]
        cold = metrics(c, s, time.perf_counter() - start)
        print("cold", cold)
        assert (
            len(d["events"]) == 29
            and cold["parts"] == 20
            and cold["pending"] == 0
            and cold["errors"] == 1
        )
        assert [f["letters"] for f in d["folders"]] == [13, 6]
        for link in json.load(open("tests/expected/mapping.json")):
            v = next(v for v in d["versions"] if link["path"] in v["paths"])
            assert len([e for e in d["events"] if e["source"] == v["id"]]) == len(
                link["events"]
            )
        expected = json.load(open("tests/expected/demo.json"))
        for x in expected["q"]:
            y = next(r for r in d["q"] if r["body"] == x["body"])
            assert {k: y[k] for k in x if k != "id"} == {
                k: v for k, v in x.items() if k != "id"
            }
        for x in expected["z"]:
            y = next(b for b in d["z"] if b["z"] == x["z"])
            assert y["bank"] == x["bank"] and y["condition"] == x["condition"]
            assert [r["text"] for r in y["risks"]] == [r["text"] for r in x["risks"]]
    start = time.perf_counter()
    ingest.directory("fixture", s)
    worker.drain(s, cutoff())
    with db() as c:
        warm = metrics(c, s, time.perf_counter() - start)
        print("warm", warm)
        assert warm["calls"] == cold["calls"] and warm["n"] == 19
    resp = client.get(path + "registry?view=2").json()
    m = resp["stats"]
    assert [
        m[k]
        for k in [
            "z",
            "questions",
            "open",
            "open_z",
            "late",
            "answered",
            "check",
            "risks",
            "risk_z",
        ]
    ] == [6, 10, 4, 3, 1, 5, 1, 4, 3]
    assert len(resp["analytics"]["series"][-1][-1]) == 4
    assert len(client.get(path + "registry?page=2&limit=3").json()["rows"]) == 3
    assert client.get(path + "registry?text=A-001").json()["stats"]["questions"] == 2
    assert (
        client.get(path + "registry?section=Без+номера").json()["stats"]["questions"]
        == 0
    )
    for mode, n in [("all", 10), ("some", 2)]:

        def book():
            r = client.get(path + "excel/" + mode, params={"status": S[0]})
            return openpyxl.load_workbook(io.BytesIO(r.content))

        b = book()
        assert len(b.sheetnames) == 6 and b.worksheets[0].max_row == 6 + n
        assert list(b.worksheets[0].values) == list(book().worksheets[0].values)
        assert b.worksheets[0]["R7"].hyperlink
        assert viewer.get(path + "excel/" + mode).status_code == 403
    assert client.get(path + "report").json()["sections"][0]["count"] == m["open"]
    reports.tick()
    reports.tick()
    with db() as c:
        delivery = c.execute("select * from delivery where scope=%s", (s,)).fetchall()
        assert len(delivery) == 1 and delivery[0]["state"] == "preview"
    with pytest.raises(PermissionError):
        reports.send_one()
    bad = next(p for p in d["parts"] if p["reason"])
    src = "source/" + bad["version"] + "?file=true&part=" + bad["id"]
    assert client.get(path + src).status_code == 409
    for suffix in [
        src,
        "registry?text=срок",
        "journal",
        "report",
        "excel/all",
        "question/" + d["q"][0]["id"],
        "zrds/A-001",
        "source/" + bad["version"],
    ]:
        assert other.get(path + suffix).status_code in (403, 404)
    assert other.get("/api/snapshots").json()["list"] == []
    d["q"][0]["title"] = "=1+2"
    b = openpyxl.load_workbook(
        io.BytesIO(reports.workbook(d, d["q"], d["z"], {}, True, limit=4))
    )
    assert b.worksheets[0]["D7"].data_type == "s" and len(b.sheetnames) > 6


def test_review_T13(area):
    s, (client, viewer, _) = area
    ingest.directory("fixture", s)
    sid = worker.drain(s, cutoff())

    def rows(sid):
        return client.get("/api/" + sid + "/registry").json()["rows"]

    x = rows(sid)[0]

    def patch(sid, op, value, who=client):
        return who.post(
            "/review/" + sid,
            json=dict(
                id=x["id"],
                z=x["z"],
                op=op,
                value=value,
                reason="Проверено по оригиналу",
            ),
        )

    assert patch(sid, "topic", "Новая тема", viewer).status_code == 403
    new = patch(sid, "topic", "Новая тема").json()["id"]
    assert patch(sid, "status", S[1]).status_code == 409
    assert rows(sid)[0]["topic"] != rows(new)[0]["topic"]
    split = patch(new, "split", "Проверить бюджет").json()["id"]
    extra = next(q for q in rows(split) if q["title"] == "Проверить бюджет")
    assert len(rows(split)) == 11
    assert patch(split, "merge", extra["id"]).status_code == 200
    assert len(rows(worker.drain(s, cutoff()))) == 10
    with db() as c:
        assert (
            len(c.execute("select * from correction where scope=%s", (s,)).fetchall())
            == 3
        )


def test_exchange_and_late_mail(area):
    s, (client, *_) = area
    raw = Path("fixture/Inbox/M-001.eml").read_bytes()
    seen = []

    def handler(r):
        seen.append(r.method)
        if "/Sent/" in str(r.url):
            return httpx.Response(403)
        if "$value" in str(r.url):
            return httpx.Response(200, content=raw)
        if len(seen) == 1:
            return httpx.Response(410)
        return httpx.Response(
            200,
            json={
                "value": [dict(id="new")],
                "@odata.deltaLink": str(r.url).split("?")[0] + "?cursor=abc",
            },
        )

    ingest.exchange(httpx.MockTransport(handler), s)
    sid = worker.drain(s, cutoff())

    def data(sid):
        return client.get("/api/" + sid + "/registry").json()

    assert (
        set(seen) == {"GET"}
        and data(sid)["partial"]
        and data(sid)["stats"]["check"] == 2
    )
    with db() as c:
        ingest.register(c, s, "Sent", "copy", raw)
        ingest.register(
            c, s, "Sent", "later", Path("fixture/Sent/M-004.eml").read_bytes()
        )
        ingest.mark(c, s, "Sent", "ok")
    new = worker.drain(s, cutoff())
    assert data(new)["stats"]["answered"] == 1 and data(sid)["stats"]["answered"] == 0
    assert data(new)["stats"]["questions"] == 2
    with db() as c:
        empty = freeze(c, s, cutoff().replace(year=2025))
    assert data(empty)["stats"]["percent"] is None


def test_timeout_and_recipient_boundary(area, monkeypatch):
    s, (client, *_) = area
    ingest.directory("fixture", s)
    worker.drain(s, cutoff())
    monkeypatch.setattr(reports, "scope", s)
    monkeypatch.setattr(reports, "demo", False)
    monkeypatch.setattr(reports, "enabled", lambda service: True)
    monkeypatch.setenv("SMTP_PASSWORD", "mock")
    for k, v in dict(
        outbound=True,
        sender="report@example.invalid",
        smtp="smtp.invalid",
        audience="board",
        groups={"board": dict(scope=s, addresses=["board@example.invalid"])},
    ).items():
        monkeypatch.setitem(reports.cfg, k, v)
    deliveries = []

    class FakeSMTP:
        def __init__(self, *args, **kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *_):
            return False

        def login(self, *_):
            pass

        def send_message(self, msg, to_addrs):
            deliveries.append(to_addrs)
            raise TimeoutError

    monkeypatch.setattr(reports.smtplib, "SMTP_SSL", FakeSMTP)
    reports.tick()
    with pytest.raises(TimeoutError):
        reports.send_one()
    reports.tick()
    reports.send_one()
    assert deliveries == [["board@example.invalid"]]
    with db() as c:
        assert (
            c.execute("select state from delivery where scope=%s", (s,)).fetchone()[
                "state"
            ]
            == "unknown"
        )


def test_model_adapter_and_combined_evidence(area, monkeypatch):
    from app import qwen
    from tests.test_documents import mail

    s, (client, *_) = area
    monkeypatch.setattr(qwen, "demo", False)
    monkeypatch.setattr(worker, "demo", False)
    monkeypatch.setattr(qwen.llm, "enabled", lambda service: True)
    monkeypatch.setattr(qwen.llm, "demo", False)
    monkeypatch.setitem(qwen.cfg, "endpoint", "https://qwen.invalid/v1")
    monkeypatch.setattr(qwen, "MODEL", "selected")
    calls = []

    def post(url, content, headers, timeout, trust_env):
        assert not trust_env
        raw = json.loads(content)
        task = json.loads(raw["messages"][1]["content"])
        calls.append(task)
        p = task["parts"][0]
        e = dict(
            z=["АК26-016992"],
            proof=[[p["id"], p["text"]]],
            ref=None,
            summary="Указать разбивку",
        )
        if p["role"] == "auditor":
            e.update(kind="request")
        else:
            a = task["candidates"][0]
            e.update(
                kind="answer",
                ref=a["ref"],
                coverage="full" if a.get("history") else "partial",
            )
            if len(task["parts"]) > 1:
                e["proof"].append([a["ref"], a["quote"]])
        return httpx.Response(
            200,
            request=httpx.Request("POST", url),
            json=dict(
                model="selected",
                choices=[
                    dict(
                        finish_reason="stop",
                        message=dict(content=json.dumps(dict(events=[e], issues=[]))),
                    )
                ],
            ),
        )

    monkeypatch.setattr(qwen.httpx, "post", post)
    with db() as c:
        for i, t in enumerate(
            [
                "АК26-016992. Нужна разбивка на день и ночь.",
                "Дневных — 30.",
                "И ещё 18 ночных.",
            ]
        ):
            m = mail()
            m.set_content(t)
            if i:
                m.replace_header("From", ingest.cfg["employees"][0])
            ingest.register(c, s, "Sent" if i else "Inbox", str(i), m.as_bytes())
    sid = worker.drain(s, cutoff())
    rows = client.get("/api/" + sid + "/registry").json()["rows"]
    assert (
        len(calls) == 5
        and rows[0]["status"] == S[4]
        and rows[0]["history"][1]["after"] == S[1]
    )
    assert calls[-1]["parts"][1]["context_only"]
    monkeypatch.setattr(qwen, "MODEL", "another")
    with pytest.raises(PermissionError):
        qwen.transport(qwen.payload([calls[0]["parts"][0]], []))

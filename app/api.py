import base64
import hashlib
import json
import os
import uuid
from datetime import timedelta
from urllib.parse import quote

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse, PlainTextResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from .db import J, db, demo, now, read, scope
from .query import analytics, options, select, stats
from .qwen import norm, valid_id
from .reports import coverage, draft, workbook
from .state import S, dt, freeze

app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
app.mount("/static", StaticFiles(directory="app/static"), name="static")


def principal(request):
    value = request.headers.get("authorization", "")
    if not value and demo and request.url.path != "/review":
        return dict(scope=scope, name="Наблюдатель", rights=["view", "export"])
    if value.startswith("Basic "):
        try:
            value = base64.b64decode(value[6:]).decode().split(":", 1)[1]
        except Exception:
            return {}
    elif value.startswith("Bearer "):
        value = value[7:]
    else:
        return {}
    return json.loads(os.getenv("ZRDS_USERS") or "{}").get(
        hashlib.sha256(value.encode()).hexdigest(), {}
    )


@app.middleware("http")
async def guard(request: Request, call_next):
    p = principal(request)
    request.state.user = p
    path = request.url.path
    if "view" not in p.get("rights", []) or (
        path.startswith("/review") and "review" not in p["rights"]
    ):
        res = PlainTextResponse(
            "Нет доступа",
            401 if not p else 403,
            headers={"WWW-Authenticate": 'Basic realm="ZRDS"'},
        )
    else:
        res = await call_next(request)
    res.headers.update(
        {
            "X-Content-Type-Options": "nosniff",
            "Content-Security-Policy": "default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; object-src 'none'; frame-ancestors 'none'; base-uri 'none'",
            "Cache-Control": "private, no-store",
            "Referrer-Policy": "no-referrer",
        }
    )
    with db() as c:
        c.execute(
            "insert into access_log(scope,actor,path,status) values(%s,%s,%s,%s)",
            (p.get("scope"), p.get("name"), path[:350], res.status_code),
        )
    return res


@app.get("/")
@app.get("/review")
def index():
    return FileResponse("app/static/index.html")


def load(req, sid):
    with db() as c:
        r = c.execute(
            "select data from snapshot where id=%s and scope=%s",
            (sid, req.state.user["scope"]),
        ).fetchone()
    if not r:
        raise HTTPException(404, "Срез недоступен")
    return r["data"]


@app.get("/api/snapshots")
def snapshots(request: Request):
    p = request.state.user
    with db() as c:
        rows = c.execute(
            "select id,at,created from snapshot where scope=%s order by created desc",
            (p["scope"],),
        ).fetchall()
        queue = c.execute(
            """select count(*) pending,min(v.loaded) oldest from run r join message_version v on r.version=v.id join message m on v.message=m.id where m.scope=%s and r.state in ('ready','running')""",
            (p["scope"],),
        ).fetchone()
    return dict(list=rows, user=p, queue=queue)


def filters(req, d):
    f = {
        k: v
        for k, v in req.query_params.items()
        if v and k not in ["limit", "page", "view"]
    }
    if req.query_params.get("view") == "2" and "from" not in f:
        f["from"] = str(dt(d["asof"]).date() - timedelta(days=29))
    for k in ("from", "to", "replyday"):
        if f.get(k):
            try:
                if len(f[k]) != 10:
                    raise ValueError
                dt(f[k])
            except ValueError:
                raise HTTPException(422, "Дата")
    return f


@app.get("/api/{sid}/registry")
def registry(
    request: Request,
    sid: str,
    page: int = Query(1, ge=1),
    limit: int = Query(50, ge=1, le=500),
    view: int = 0,
):
    d = load(request, sid)
    f = filters(request, d)
    q, z = select(d, f)
    i = (page - 1) * limit
    from collections import Counter

    totals = Counter(x["z"] for x in q)
    for b in z:
        b["selected"] = totals[b["z"]]
    rows = q[i : i + limit]
    keys = {x["z"] for x in rows}
    return dict(
        rows=rows,
        objects=z[i : i + limit] if view == 1 else [b for b in z if b["z"] in keys],
        stats=stats(q, z),
        total=stats(d["q"], d["z"]),
        opts=options(d),
        filters=f,
        asof=d["asof"],
        zone=d["zone"],
        demo=d["demo"],
        partial=d["partial"],
        coverage=coverage(d),
        stale=not d["demo"] and now() - dt(d["asof"]) > timedelta(minutes=15),
        analytics=analytics(d, q, z, f) if view == 2 else None,
    )


@app.get("/api/{sid}/question/{identity}")
def question(request: Request, sid: str, identity: str):
    d = load(request, sid)
    rows = [q for q in d["q"] if q["id"] == identity]
    if not rows:
        raise HTTPException(404)
    return dict(
        rows=rows, objects=[z for z in d["z"] if z["z"] in {q["z"] for q in rows}]
    )


@app.get("/api/{sid}/zrds/{identity}")
def zrds(request: Request, sid: str, identity: str):
    d = load(request, sid)
    z = next((x for x in d["z"] if x["z"] == identity), None)
    if not z:
        raise HTTPException(404)
    return dict(rows=[x for x in d["q"] if x["z"] == identity], object=z)


@app.get("/api/{sid}/journal")
def journal(request: Request, sid: str):
    d = load(request, sid)
    return {
        k: d[k]
        for k in [
            "versions",
            "fragments",
            "parts",
            "folders",
            "fixes",
            "partial",
            "sent",
        ]
    }


@app.get("/api/{sid}/report")
def report(request: Request, sid: str):
    return draft(load(request, sid))


@app.get("/api/{sid}/source/{v}")
def source(request: Request, sid: str, v: str, part: str = "", file: bool = False):
    d = load(request, sid)
    if not any(x["id"] == v for x in d["versions"]):
        raise HTTPException(404)
    parts = [
        x for x in d["parts"] if x["version"] == v and (not part or part == x["id"])
    ]
    if part and not parts:
        raise HTTPException(404)
    with db() as c:
        meta = c.execute(
            "select meta from message_version where id=%s", (v,)
        ).fetchone()["meta"]
        original = meta.pop("original")
        if file:
            if part:
                if parts[0]["reason"]:
                    raise HTTPException(409, "Файл недоступен")
                original = c.execute(
                    "select blob from source_part where id=%s and version=%s", (part, v)
                ).fetchone()["blob"]
            elif any("Карантин" in (p["reason"] or "") for p in parts):
                raise HTTPException(409)
            return Response(
                read(c, original),
                media_type="application/octet-stream",
                headers={
                    "Content-Disposition": "attachment; filename*=UTF-8''"
                    + quote(parts[0]["name"] if part else "message.eml", safe="")
                },
            )
        frags = c.execute(
            "select id,part,location,body,context_only from fragment where part=any(%s) and id=any(%s) order by ord",
            ([p["id"] for p in parts], [f["id"] for f in d["fragments"]]),
        ).fetchall()
    if "text/html" in request.headers.get("accept", ""):
        return PlainTextResponse(
            meta["subject"]
            + "\n"
            + meta["address"]
            + "\n"
            + str(meta["date"])
            + "\n"
            + "\n".join(f["location"] + "\n" + f["body"] for f in frags)
        )
    return dict(meta=meta, parts=parts, fragments=frags)


@app.get("/api/{sid}/excel/{mode}")
def excel(request: Request, sid: str, mode: str):
    if "export" not in request.state.user["rights"]:
        raise HTTPException(403)
    if mode not in ("all", "some"):
        raise HTTPException(404)
    d = load(request, sid)
    full = mode == "all"
    f = {"sort": request.query_params.get("sort", "0")} if full else filters(request, d)
    q, z = select(d, f)
    name = (
        "Реестр_ЗРДС_"
        + ("вся_история_" if full else "по_фильтрам_")
        + dt(d["asof"]).strftime("%Y%m%d_%H%M.xlsx")
    )
    return Response(
        workbook(d, q, z, f, full),
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": "attachment; filename*=UTF-8''" + quote(name)},
    )


class Edit(BaseModel):
    id: str
    z: str
    op: str
    value: str = Field(max_length=400)
    reason: str = Field(max_length=1500)


@app.post("/review/{sid}")
def correct(request: Request, sid: str, edit: Edit):
    p = request.state.user
    s = p["scope"]
    if request.headers.get("x-zrds") != "review":
        raise HTTPException(403)
    with db() as c:
        c.execute("select pg_advisory_lock(hashtext(%s))", (s,))
        current = c.execute(
            "select id,data from snapshot where scope=%s order by created desc limit 1",
            (s,),
        ).fetchone()
        if not current or current["id"] != sid:
            raise HTTPException(409, "Есть более новый срез. Обновите данные.")
        d = current["data"]
        q = next((q for q in d["q"] if (q["id"], q["z"]) == (edit.id, edit.z)), None)
        if not q:
            raise HTTPException(404)
        op = edit.op
        value = edit.value.strip()
        if (
            not value
            or not edit.reason.strip()
            or op not in ("z", "topic", "status", "split", "merge")
            or op == "status"
            and value not in S
            or op == "z"
            and (
                not valid_id(norm(value))
                or any(x["id"] == edit.id and x["z"] == norm(value) for x in d["q"])
            )
            or op == "merge"
            and not any(
                x["id"] == value and value != edit.id and x["z"] == edit.z
                for x in d["q"]
            )
        ):
            raise HTTPException(422, "Укажите корректные значения и основание")
        patch = dict(
            edit.model_dump(), value=value, new_id="Q-" + uuid.uuid4().hex[:12]
        )
        c.execute(
            "insert into correction(scope,actor,revision,reason,before_data,after_data) values(%s,%s,%s,%s,%s,%s)",
            (s, p["name"], sid, edit.reason, J(q), J(patch)),
        )
        return dict(id=freeze(c, s, dt(d["asof"]), inside=True))

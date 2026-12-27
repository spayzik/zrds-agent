import base64
import io
import json
import os
import re
import subprocess
import sys
import tempfile
import time

from . import qwen
from .db import J, cfg, cutoff, db, demo, key, read, scope
from .ingest import add, directory, exchange

PARSER = "r1.3"


def fragment(c, p, loc, body, context, image=None):
    ident = key(p, loc, body)
    c.execute(
        "insert into fragment(id,part,location,body,context_only,image) values(%s,%s,%s,%s,%s,%s) on conflict do nothing",
        (ident, p, loc, body.replace("\0", "�"), context, image),
    )
    return ident


def decode(c, s, p):
    start = time.monotonic()
    reason = None
    count = 0
    cache = key(
        s,
        p["blob"],
        PARSER,
        cfg.get("ocr"),
        cfg.get("scanner"),
        cfg.get("scanner_version"),
        p["mime"],
    )
    visual = p["mime"].startswith("image/") or p["name"].lower().endswith(
        (".png", ".jpg", ".jpeg", ".tif", ".webp", ".bmp", ".gif")
    )
    cached = (
        c.execute("select result from recognition where id=%s", (cache,)).fetchone()
        if visual
        else None
    )

    def consume(items):
        nonlocal count, reason
        for i, item in enumerate(items):
            if isinstance(item, dict):
                reason = item["error"]
                continue
            loc, text, context, encoded, name, mime, meta = item
            if encoded is not None:
                if p["meta"]["path"].count("/") >= 10:
                    reason = "Превышена глубина вложения"
                    continue
                add(
                    c,
                    s,
                    p["version"],
                    p["meta"]["path"] + "/" + str(i),
                    name,
                    mime,
                    base64.b64decode(encoded),
                    dict(meta or p["meta"], attachment=True, origin=loc),
                    p["id"],
                )
            else:
                if visual and not text.strip():
                    reason = "OCR не вернул текст"
                if (
                    visual
                    and (not text or re.search(r"OCR [0-6]?\d%", loc))
                    and cfg.get("vision")
                ):
                    reason = None
                fragment(
                    c,
                    p["id"],
                    loc,
                    text,
                    context or bool(meta),
                    p["blob"] if visual else None,
                )
            count += 1
            c.commit()

    if cached:
        consume(cached["result"])
    else:
        env = {
            k: os.environ[k]
            for k in ("PATH", "LANG", "TESSDATA_PREFIX", "ZRDS_CONFIG", "ZRDS_PROFILE")
            if k in os.environ
        }
        with tempfile.TemporaryFile() as temp:
            temp.write(qwen.encode(p) + b"\n")
            temp.write(read(c, p["blob"]))
            temp.seek(0)
            with subprocess.Popen(
                [sys.executable, "-m", "app.documents"],
                env=env,
                stdin=temp,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
            ) as proc:
                rows = (json.loads(line) for line in proc.stdout)
                if visual:
                    rows = list(rows)
                    if rows and not any(
                        isinstance(r, dict) or r[3] is not None for r in rows
                    ):
                        c.execute(
                            "insert into recognition values(%s,%s) on conflict do nothing",
                            (cache, J(rows)),
                        )
                consume(rows)
                if proc.wait():
                    reason = "Ошибка процесса разбора"
    if not count and not reason:
        reason = "Нет доступного содержания"
    c.execute(
        "update source_part set state=%s,reason=%s,ms=%s where id=%s",
        (
            "error" if reason else "cached" if cached else "parsed",
            reason,
            int((time.monotonic() - start) * 1000),
            p["id"],
        ),
    )
    c.commit()


def candidates(c, s, p):
    rows = c.execute(
        """select e.id,e.data,e.at,v.meta from event e join message_version v on e.version=v.id join message m on m.id=v.message
 where m.scope=%s and e.at<=coalesce(%s::timestamptz,now()) and not exists(select 1 from message_version n where n.message=m.id and n.seq>v.seq)
 order by e.at,e.seq""",
        (s, p.get("date")),
    ).fetchall()
    candidates = {}
    for r in rows:
        d = r["data"]
        ref = d.get("ref")
        a = dict(
            ref=r["id"],
            kind=d["kind"],
            z=d["z"],
            summary=d["summary"],
            quote=d["proof"][0][1],
            at=r["at"].isoformat(),
            value=d.get("value"),
            missing=d.get("missing"),
            coverage=d.get("coverage"),
            conditions=d.get("conditions"),
            mid=r["meta"]["mid"],
        )
        a["role"] = d.get("role")
        a["author"] = d.get("author")
        if ref in candidates:
            candidates[ref].setdefault("history", []).append(a)
        if d["kind"] in ["request", "bank", "risk"]:
            candidates[r["id"]] = a

    source_text = qwen.norm(p["subject"] + p["text"])

    def rank(a):
        return (
            any(
                x["mid"]
                and (x["mid"] in [p["reply"], p["mid"]] or x["mid"] in p["refs"])
                for x in [a] + a.get("history", [])
            ),
            any(z in source_text for z in a["z"]),
            a["at"],
        )

    return sorted(candidates.values(), key=rank, reverse=True)


def picture(c, f):
    if not f["image"] or not cfg.get("vision") or demo:
        return None
    from PIL import Image

    with Image.open(io.BytesIO(read(c, f["image"]))) as im:
        for size in (1600, 1200, 900, 650, 450, 300, 200):
            im.thumbnail((size, size))
            out = io.BytesIO()
            im.save(out, "PNG", optimize=True)
            encoded = base64.b64encode(out.getvalue()).decode()
            if len(encoded) < qwen.budget() * 0.55:
                return encoded
        return None


def process(c, s, f, depth=0):
    meta = f["meta"]
    fid = f["id"]

    def finish(state, issues):
        c.execute(
            "update fragment set state=%s,issues=%s where id=%s",
            (state, J(issues), fid),
        )
        c.commit()

    p = dict(
        id=fid,
        role=meta["role"],
        text=f["body"],
        subject=meta["subject"],
        file=f["name"],
        location=f["location"],
        context_only=f["context_only"],
        reply=meta["reply"],
        mid=meta["mid"],
        refs=meta["refs"],
        date=meta["date"],
        visual=bool(f["image"]),
    )
    if not p["text"].strip() and not (f["image"] and cfg.get("vision")):
        return finish("empty", [])
    try:
        img = picture(c, f)
        p["visual"] = bool(img)
        p["unreadable"] = (
            [
                r["name"] + " · " + r["reason"]
                for r in c.execute(
                    "select name,reason from source_part where version=%s and reason is not null",
                    (f["version"],),
                )
            ]
            if not demo
            else []
        )
        if len(qwen.encode(p["unreadable"])) > qwen.budget() // 4:
            p["unreadable"] = [str(len(p["unreadable"])) + " недоступных частей"]
        if not p["text"] and not img:
            return finish("failed", [dict(reason="Нет изображения в бюджете модели")])
        if len(qwen.payload([p], [], image=img)) > qwen.budget():
            raise qwen.Overflow()
        cand = []
        issues = []
        for a in candidates(c, s, p):
            if len(qwen.payload([p], cand + [a], image=img)) > qwen.budget():
                if not issues:
                    issues.append(dict(reason="Часть контекста не вместилась в запрос"))
                if not cand and a.get("history"):
                    # Keep the original question even if its cumulative history needs review.
                    a = dict(a)
                    a["history"] = a["history"][-2:]
                    if len(qwen.payload([p], [a], image=img)) <= qwen.budget():
                        cand.append(a)
                if cand:
                    break
                continue
            cand.append(a)
        result = qwen.ask(c, fid, qwen.payload([p], cand, image=img))
        events, problems = qwen.validate(result, [p], cand)
        if (
            not demo
            and (problems or any(e.get("ref") or e["kind"] == "answer" for e in events))
            and cand
        ):
            # Compare the new evidence with original quotations and accumulated answers.
            linked = {e["ref"] for e in events if e.get("ref")}
            selected = [a for a in cand if a["ref"] in linked] or cand
            context = [
                dict(id=a["ref"], text=a["quote"], role=a["role"], context_only=True)
                for a in selected
                if a["quote"]
            ]
            for a in selected:
                for old in a.get("history", []):
                    if old.get("quote"):
                        context.append(
                            dict(
                                id=old["ref"],
                                text=old["quote"],
                                role=old["role"],
                                context_only=True,
                            )
                        )
            for r in c.execute(
                "select f.id,f.body,p.meta from fragment f join source_part p on p.id=f.part where p.version=%s and f.id<>%s and length(f.body)<6000 order by abs(f.ord-%s) limit 4",
                (f["version"], fid, f["ord"]),
            ):
                context.append(
                    dict(
                        id=r["id"],
                        text=r["body"],
                        role=r["meta"]["role"],
                        context_only=True,
                    )
                )
            stage = "Сверь все события с доказательствами, учти ответы совокупно. Верни полный исправленный набор для нового фрагмента."
            raw = qwen.payload([p] + context, selected, stage, img)
            while len(raw) > qwen.budget() and context:
                context.pop()
                raw = qwen.payload([p] + context, selected, stage, img)
            if len(raw) <= qwen.budget():
                try:
                    checked, more = qwen.validate(
                        qwen.ask(c, fid, raw), [p] + context, selected
                    )

                    def anchors(rows):
                        return {(e["kind"], e.get("ref"), tuple(e["z"])) for e in rows}

                    if (
                        checked
                        and not more
                        and len(checked) >= len(events)
                        and anchors(events) <= anchors(checked)
                    ):
                        events, problems = checked, more
                    else:
                        issues.extend(
                            more
                            or [
                                dict(
                                    reason="Расхождение повторной проверки",
                                    alternatives=checked,
                                )
                            ]
                        )
                except Exception as e:
                    issues.append(
                        dict(reason="Не завершена сверка " + type(e).__name__)
                    )
            else:
                issues.append(dict(reason="Сверка не вместилась в контекст"))
        if any("alternatives" in item for item in issues) and not demo:
            for event in events:
                if event["kind"] == "answer" and event.get("coverage") == "full":
                    issues.append(
                        dict(
                            reason="Проверьте полноту при расхождении контекста",
                            candidate=event.copy(),
                        )
                    )
                    event.update(
                        coverage="unknown", missing="Нужна сверка оснований ответа"
                    )
        issues += problems
        if not meta["date"]:
            issues.append(dict(reason="Нет подтверждённой даты", candidates=events))
            events = []
        for e in events:
            eid = (
                "Q-"
                if e["kind"] == "request"
                else "R-"
                if e["kind"] == "risk"
                else "E-"
            ) + key(
                f["version"],
                e["kind"],
                e.get("ref"),
                e["z"],
                e["summary"],
                [q for a, q in e["proof"]],
            )[:12]
            e.update(author=meta["author"], address=meta["address"], role=meta["role"])
            if c.execute(
                "insert into event(id,version,at,data) values(%s,%s,%s,%s) on conflict do nothing returning id",
                (eid, f["version"], meta["date"], J(e)),
            ).fetchone():
                for a, q in e["proof"]:
                    if (
                        a != fid
                        and not c.execute(
                            "select 1 from fragment f join source_part p on p.id=f.part where f.id=%s and p.version=%s",
                            (a, f["version"]),
                        ).fetchone()
                    ):
                        row = c.execute(
                            "select fragment from evidence where event=%s limit 1", (a,)
                        ).fetchone()
                        if not row:
                            continue
                        a = row["fragment"]
                    c.execute("insert into evidence values(%s,%s,%s)", (eid, a, q))
        finish("review" if issues else "done" if events else "none", issues)
    except qwen.Overflow:
        if (
            depth >= 12
            or len(qwen.encode(p["text"])) < 5
            and len(qwen.encode(p)) < 1500
        ):
            return finish("failed", [dict(reason="Лимит деления")])
        field = max(
            ("subject", "file", "refs", "text", "location", "mid", "reply"),
            key=lambda k: len(qwen.encode(p[k])),
        )
        text = p[field]
        middle = len(text) // 2
        if middle < 1:
            return finish("failed", [dict(reason="Лимит контекста")])
        for i, chunk in enumerate([text[:middle], text[middle:]]):
            sub = dict(
                f, meta=meta.copy(), location=f["location"] + f" / {field} {i + 1}"
            )
            if field == "text":
                sub["body"] = chunk
            else:
                sub["body"] = chunk
                if field == "file":
                    sub["name"] = ""
                elif field == "location":
                    sub["location"] = "часть координат " + str(i)
                else:
                    sub["meta"][field] = ""
            sub["id"] = fragment(
                c,
                f["part"],
                sub["location"],
                sub["body"],
                f["context_only"],
                f["image"],
            )
            process(c, s, sub, depth + 1)
        if field != "text":
            sub = dict(f, meta=meta.copy(), location=f["location"] + " / тело")
            if field == "file":
                sub["name"] = ""
            elif field == "location":
                sub["location"] = "тело"
            else:
                sub["meta"][field] = ""
            sub["id"] = fragment(
                c,
                f["part"],
                sub["location"],
                sub["body"],
                f["context_only"],
                f["image"],
            )
            process(c, s, sub, depth + 1)
        finish("split", [])
    except (
        ValueError,
        PermissionError,
        KeyError,
        IndexError,
        TypeError,
        qwen.httpx.HTTPError,
    ) as e:
        finish("failed", [dict(reason="Модель · " + type(e).__name__)])


def run(c, s, v):
    while p := c.execute(
        "select * from source_part where version=%s and state='ready' order by ord limit 1",
        (v,),
    ).fetchone():
        decode(c, s, p)
    while f := c.execute(
        """select f.*,p.meta,p.version,p.name from fragment f join source_part p on p.id=f.part
 where p.version=%s and f.state='ready' order by f.ord limit 1""",
        (v,),
    ).fetchone():
        process(c, s, f)
    c.execute(
        "update run set state='done',finished=clock_timestamp(),error=null where version=%s",
        (v,),
    )
    c.commit()


def drain(s=scope, at=None):
    from .state import freeze

    with db() as c:
        if not c.execute(
            "select pg_try_advisory_lock(hashtext(%s)) locked", (s,)
        ).fetchone()["locked"]:
            return
        changed = False
        while job := c.execute(
            """select r.* from run r join message_version v on v.id=r.version join message m on v.message=m.id
   where m.scope=%s and r.state in ('ready','running') order by v.sent,v.seq limit 1 for update of r skip locked""",
            (s,),
        ).fetchone():
            v = job["version"]
            changed = True
            if job["tries"] >= 3:
                c.execute(
                    "update run set state='failed',error=coalesce(error,'Лимит перезапуска') where version=%s",
                    (v,),
                )
                c.commit()
                continue
            c.execute(
                "update run set state='running',started=clock_timestamp(),tries=tries+1,config=%s where version=%s",
                (J(dict(parser=PARSER, model=qwen.MODEL, prompt=key(qwen.SYSTEM))), v),
            )
            c.commit()
            try:
                run(c, s, v)
            except Exception as error:
                c.rollback()
                c.execute(
                    "update run set error=%s where version=%s",
                    (type(error).__name__, v),
                )
                c.commit()
                time.sleep(0.4)
        if (
            changed
            or at
            or not c.execute("select 1 from snapshot where scope=%s", (s,)).fetchone()
        ):
            return freeze(c, s, at or cutoff())


if __name__ == "__main__":
    cmd = sys.argv[1]
    if cmd == "import":
        directory(sys.argv[2])
        with db() as c:
            c.execute("select pg_advisory_lock(hashtext(%s))", (scope,))
            if not c.execute(
                "select 1 from run where state in ('running','ready')"
            ).fetchone():
                from .state import freeze

                freeze(c, scope, cutoff())
    elif cmd == "exchange":
        exchange()
        drain(at=cutoff())
    elif cmd == "sync":
        from .db import enabled

        if not enabled("EXCHANGE"):
            raise SystemExit("Exchange disabled")
        while True:
            exchange()
            with db() as c:
                c.execute("select pg_advisory_lock(hashtext(%s))", (scope,))
                from .state import freeze

                freeze(c, scope, cutoff())
            time.sleep(max(30, cfg.get("sync_seconds", 300)))
    elif cmd == "once":
        print(drain(at=cutoff()))
    elif cmd == "wait":
        for _ in range(120):
            with db() as c:
                if c.execute("select 1 from run where state='failed'").fetchone():
                    raise SystemExit("Ошибка очереди")
                if (
                    not c.execute(
                        "select 1 from run where state in ('ready','running')"
                    ).fetchone()
                    and c.execute(
                        "select 1 from snapshot where scope=%s and created >= coalesce((select max(finished) from run),'-infinity')",
                        (scope,),
                    ).fetchone()
                ):
                    break
            time.sleep(1)
        else:
            raise SystemExit(1)
    elif cmd == "serve":
        from .reports import tick

        while True:
            try:
                drain()
                tick()
            except Exception as error:
                print("worker:", type(error).__name__, flush=True)
            time.sleep(2)

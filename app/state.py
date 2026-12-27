"""Event-time projections. A snapshot is append-only and keyed by its scope."""

import json
import re
import uuid
from collections import defaultdict
from datetime import datetime

from .db import J, cfg, demo, zone
from .qwen import norm

S = [
    "Ожидает ответа",
    "Частично отвечен",
    "Требуется повторный ответ",
    "Не определён",
    "Ответ направлен",
]
OPEN = S[:3]
BANK = dict(
    approved="Согласовано",
    refused="Не согласовано",
    conditional="Согласовано с условием",
    review="На рассмотрении Сбера",
    withdrawn="Требуется проверка",
)
CHECK = "Требуется проверка"
NO = "Решение не обнаружено"
KIND = dict(
    request="Вопрос ТеДо",
    answer="Ответ сотрудника",
    repeat="Повторное требование",
    reaction="Реакция ТеДо",
    clarification="Уточнение",
    risk="Риск",
    bank="Позиция Сбера",
    condition="Исполнение условия",
    correction="Исправление",
)
dt = datetime.fromisoformat


def due(e):
    raw = e.get("due_raw", "").lower()
    for i, m in enumerate(
        "января февраля марта апреля мая июня июля августа сентября октября ноября декабря".split(),
        1,
    ):
        raw = raw.replace(" " + m, "." + str(i))
    match = re.search(
        r"(\d{1,2})\.(\d{1,2})(?:\.(\d{4}))?[, ]+(?:в )?(\d{1,2}):(\d\d)", raw
    )
    if match:
        d, m, y, h, mi = match.groups()
        try:
            return datetime(
                int(y or e["at"][:4]), int(m), int(d), int(h), int(mi), tzinfo=zone
            ).isoformat()
        except ValueError:
            pass
    try:
        date = dt(raw)
        if date.tzinfo:
            return date.astimezone(zone).isoformat()
    except ValueError:
        pass


def obj(z):
    return dict(
        z=z,
        bank=NO,
        risks=[],
        all_risks=[],
        history=[],
        condition="",
        at=None,
        author="",
        text="",
        decision=None,
        risk_note="Нет упоминаний",
    )


def apply_bank(b, e):
    old = b["bank"]
    value = e.get("value")
    ref = e.get("ref")
    if e["kind"] == "condition":
        if (
            value == "fulfilled"
            and b["decision"] == ref
            and old == BANK["conditional"]
            and e["role"] == "bank"
        ):
            b.update(bank=BANK["approved"], fulfilled=e["id"])
        else:
            b["pending"] = e["id"]
    else:
        new = BANK.get(value, CHECK)
        if (
            old not in [NO, BANK["review"]]
            and (old != new or b.get("version") != e.get("version") or old == CHECK)
            and (not ref or ref != b["decision"])
        ):
            new = CHECK
        b.update(
            bank=new,
            at=e["at"],
            author=e["author"],
            text=e["quote"],
            condition=" · ".join(e.get("conditions", [])),
            version=e.get("version"),
            decision=e["id"],
            fulfilled=None,
        )
    b["history"].append(dict(e, before=old, after=b["bank"]))


def apply_risk(b, e):
    risks = b["all_risks"]
    v = e.get("value")
    previous = next((x for x in risks if x["id"] == e["ref"]), None)
    old = previous["status"] if previous else ""
    if v == "absent":
        b["risk_note"] = "Явно указано отсутствие риска"
        status = b["risk_note"]
    elif v == "resolved" and previous:
        status = "Снят / устранён"
        previous.update(
            status=status, closed=e["at"], resolution=e["quote"], closure=e["id"]
        )
    else:
        status = "Открыт" if v == "opened" else "Не определён"
        risks.append(
            dict(
                id=e["id"],
                type=e.get("risk_type") or "Не установлено",
                text=e["quote"],
                at=e["at"],
                author=e["author"],
                status=status,
                source=e["source"],
            )
        )
    b["risks"] = [x for x in risks if x["status"] == "Открыт"]
    b["history"].append(dict(e, before=old, after=status))


def change(q, e):
    k = e["kind"]
    old = q["status"]
    t = e["at"]
    v = e.get("value")
    if k == "answer":
        q["status"] = {"full": S[4], "partial": S[1]}.get(e.get("coverage"), S[3])
        q["missing"] = e.get("missing", "")
        if q["status"] != S[3]:
            q.update(
                author=e["author"],
                reply=t,
                answer=e["quote"],
                last=e,
                first=q["first"] or e,
                reaction="Реакция не обнаружена",
            )
    elif k in ("reaction", "repeat", "clarification"):
        q.update(follow=t, detail=e["quote"], follow_event=e)
        if k == "repeat" or k == "reaction" and v == "rework":
            q.update(
                status=S[2],
                start=t,
                due=due(e),
                missing=e.get("missing") or e["summary"],
                repeats=q["repeats"] + 1,
            )
        elif k == "clarification" and e.get("due_raw"):
            q["due"] = due(e)
        if k in ("reaction", "repeat") and v:
            q["reaction"] = {
                "accepted": "Принято",
                "rework": "Отклонено / требуется уточнение",
            }.get(v, "Не определена")
    q["history"].append(dict(e, before=old, after=q["status"]))


def project(events, at, sent=True, corrections=()):
    qs = {}
    zs = {}
    for e in events:
        if dt(e["at"]) > at:
            continue
        kind = e["kind"]
        ref = e["ref"]
        for z in e["z"]:
            zs.setdefault(z, obj(z))
        if kind == "request":
            for z in e["z"] or [""]:
                status = S[0] if z and sent else S[3]
                q = dict(
                    z=z,
                    id=e["id"],
                    title=e["summary"],
                    auditor=e["author"],
                    body=e["quote"],
                    status=status,
                    at=e["at"],
                    start=e["at"],
                    topic=e.get("topic") or "Не установлена",
                    tags=e.get("tags", []),
                    due=due(e),
                    first=None,
                    last=None,
                    author="",
                    reply=None,
                    answer="",
                    missing=e.get("missing", "")
                    if status != S[3]
                    else (
                        "Не установлена ЗРДС" if not z else "Нет доступа к исходящим"
                    ),
                    follow=None,
                    detail="",
                    reaction="Реакция не обнаружена",
                    repeats=0,
                    history=[dict(e, before="", after=status)],
                )
                qs[e["id"], z] = q
        elif kind in ("bank", "condition", "risk"):
            for z in e["z"]:
                (apply_risk if kind == "risk" else apply_bank)(zs[z], e)
        else:
            for z in e["z"] or [""]:
                if (ref, z) in qs:
                    change(qs[ref, z], e)
    for fix in corrections:
        patch = fix["after_data"]
        identity = (patch["id"], patch["z"])
        if identity not in qs:
            continue
        q = qs[identity]
        old = q["status"]
        op = patch["op"]
        value = patch["value"]
        if op == "split":
            q = json.loads(json.dumps(q))
            q.update(
                id=patch["new_id"],
                title=value,
                status=S[3],
                missing="Проверить связь после разделения",
                first=None,
                last=None,
                answer="",
                reply=None,
                author="",
            )
        elif op == "merge":
            target = qs.get((value, q["z"]))
            if not target:
                continue
            del qs[identity]
            target["history"] += q["history"]
            target["history"].sort(key=lambda e: e["at"])
            q = target
            if q["status"] != old:
                q.update(status=S[3], missing="Проверить полноту после объединения")
        elif op == "z":
            del qs[identity]
            q["z"] = norm(value)
            zs.setdefault(q["z"], obj(q["z"]))
        else:
            q[op] = value
            if op == "status":
                q["missing"] = "" if value == S[4] else fix["reason"]
        q["manual"] = True
        q["history"].append(
            dict(
                id=str(fix["id"]),
                kind="correction",
                author=fix["actor"],
                at=fix["at"],
                quote=fix["reason"],
                summary=op + " → " + value,
                before=old,
                after=q["status"],
                source=None,
                loaded=fix["at"],
            )
        )
        qs[q["id"], q["z"]] = q
    by_id = defaultdict(list)
    by_z = defaultdict(list)
    for q in qs.values():
        by_id[q["id"]].append(q)
        by_z[q["z"]].append(q)
    for q in qs.values():
        q["late"] = bool(q["status"] in OPEN and q["due"] and dt(q["due"]) < at)
        q["age"] = (
            round((at - dt(q["start"])).total_seconds() / 3600, 1)
            if q["status"] in OPEN
            else None
        )
        q["speed"] = (
            round((dt(q["first"]["at"]) - dt(q["at"])).total_seconds() / 3600, 1)
            if q["first"] and q["status"] in (S[1], S[4])
            else None
        )
        group = by_id[q["id"]]
        q["group"] = (
            "open"
            if any(x["status"] in OPEN for x in group)
            else "check"
            if any(not x["z"] or x["status"] == S[3] for x in group)
            else "answered"
        )
    for z, b in zs.items():
        group = by_z[z]
        b["counts"] = [sum(q["status"] == k for q in group) for k in S]
        b["overall"] = (
            "Запросы не обнаружены"
            if not group
            else "Требуется ответ"
            if any(q["status"] in OPEN for q in group)
            else CHECK
            if b["counts"][3]
            else "Все запросы отвечены"
        )
        if b["all_risks"]:
            b["risk_note"] = (
                "Есть открытые риски"
                if b["risks"]
                else "Недостаточно данных"
                if any(r["status"] == "Не определён" for r in b["all_risks"])
                else "Риски сняты"
            )
    return sorted(qs.values(), key=priority), sorted(zs.values(), key=lambda z: z["z"])


def priority(q):
    return (
        0 if q["status"] in OPEN else 1 if q["status"] == S[3] else 2,
        not q["late"],
        q["due"] or "9999",
        -(q["age"] or 0),
        q["id"],
        q["z"],
    )


def freeze(c, s, at, inside=False):
    # Caller holds scope lock. Use one consistent read transaction.
    if not inside:
        c.commit()
        c.execute("set transaction isolation level repeatable read")
    folders = c.execute(
        """select f.*,min(v.sent) as first,max(v.sent) as last,count(distinct v.id) as letters from folder f left join (select l.folder,m.scope,v.* from locator l join message_version v on l.version=v.id join message m on m.id=v.message) v on v.scope=f.scope and v.folder=f.name and v.sent<=%s where f.scope=%s group by f.scope,f.name order by name""",
        (at, s),
    ).fetchall()
    for f in folders:
        f.pop("cursor")
        if not demo and (
            not f["synced"]
            or (at - f["synced"]).total_seconds() > cfg.get("max_sync_age", 900)
        ):
            f["error"] = f["error"] or "Синхронизация устарела"
    sent = all(
        any(f["name"] == n and not f["error"] for f in folders)
        for n in cfg.get("sent_folders", ["Sent"])
    )
    versions = c.execute(
        """select distinct on (m.id) v.id,v.sent,v.loaded,r.state,r.tries,r.error,r.config,round(extract(epoch from (r.finished-r.started))*1000)::int ms,
 array(select case when starts_with(path,folder||'/') then path else folder||'/'||path end from locator where version=v.id) paths from message m join message_version v on m.id=v.message join run r on r.version=v.id where m.scope=%s and v.sent<=%s order by m.id,v.seq desc""",
        (s, at),
    ).fetchall()
    keys = [r["id"] for r in versions]
    parts = c.execute(
        """select p.id,p.version,p.name,p.state,p.reason,p.ms,p.duplicate,p.parent,p.meta->>'attachment' attachment,p.meta->>'origin' origin,p.meta->>'path' locator,p.meta->>'address' address,p.meta->>'role' role,
 (select count(*) from fragment where part=p.id) fragments from source_part p where p.version=any(%s) order by p.ord""",
        (keys,),
    ).fetchall()
    fragments = c.execute(
        """select f.id,p.version,f.part,f.location,f.state,f.issues,
 (select count(*) from model_call where fragment=f.id) calls from fragment f join source_part p on p.id=f.part where p.version=any(%s) order by f.ord""",
        (keys,),
    ).fetchall()
    rows = c.execute(
        """select e.* from event e join run r on e.version=r.version where e.version=any(%s) and e.at<=%s and r.state='done' order by e.at,e.seq""",
        (keys, at),
    ).fetchall()
    events = [
        dict(
            r["data"],
            at=r["at"].isoformat(),
            loaded=r["loaded"].isoformat(),
            source=r["version"],
            id=r["id"],
            quote=r["data"]["proof"][0][1] or "Область изображения",
        )
        for r in rows
    ]
    by_event = defaultdict(list)
    for proof in c.execute(
        """select ev.event,ev.quote,p.version,p.name,f.location,f.id from evidence ev join fragment f on f.id=ev.fragment join source_part p on p.id=f.part
        where ev.event=any(%s) and p.version=any(%s) order by f.ord""",
        ([e["id"] for e in events], keys),
    ):
        by_event[proof.pop("event")].append(proof)
    for event in events:
        event["evidence"] = by_event[event["id"]]
    fixes = c.execute(
        "select * from correction where scope=%s order by id", (s,)
    ).fetchall()
    for fix in fixes:
        fix["at"] = fix["at"].isoformat()
    q, z = project(events, at, sent, fixes)
    for f in fragments:
        for issue in f["issues"]:
            bad = issue.get("candidate", {})
            if bad.get("kind") == "bank" and isinstance(bad.get("z"), list):
                for b in z:
                    if b["z"] in bad["z"]:
                        b.update(
                            bank=CHECK, doubt=issue["reason"], doubt_source=f["version"]
                        )
    gaps = [f["name"] for f in folders if f["error"]]
    partial = bool(
        gaps
        or not sent
        or len(folders) < len(cfg["folders"])
        or any(p["reason"] for p in parts)
        or any(f["issues"] for f in fragments)
        or any(v["state"] != "done" for v in versions)
    )
    sid = uuid.uuid4().hex
    data = dict(
        id=sid,
        asof=at,
        folders=folders,
        sent=sent,
        partial=partial,
        q=q,
        z=z,
        parts=parts,
        versions=versions,
        fragments=fragments,
        events=events,
        fixes=fixes,
        dictionary="1",
        demo=demo,
        zone=cfg["timezone"],
    )
    c.execute(
        "insert into snapshot(id,scope,at,data) values(%s,%s,%s,%s)",
        (sid, s, at, J(json.loads(json.dumps(data, default=lambda t: t.isoformat())))),
    )
    return sid

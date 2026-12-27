"""One transaction per page, including its cursor. No mailbox mutations."""

import os
from email import message_from_bytes, policy
from email.utils import parseaddr, parsedate_to_datetime
from pathlib import Path
from urllib.parse import quote, urlsplit

import httpx

from .db import J, blob, cfg, db, demo, enabled, key, now, role, scope, zone


def metadata(m, trusted=True):
    author, address = parseaddr(str(m["From"] or ""))
    try:
        sent = parsedate_to_datetime(str(m["Date"]))
        if not sent.tzinfo:
            raise ValueError()
    except (TypeError, ValueError, OverflowError):
        sent = None
    return dict(
        author=author or address,
        address=address,
        role=role(address)
        if trusted
        and len(m.get_all("From", [])) == 1
        and len(getattr(m["From"], "addresses", [])) == 1
        else "unknown",
        subject=str(m["Subject"] or ""),
        mid=str(m["Message-ID"] or ""),
        reply=str(m["In-Reply-To"] or ""),
        refs=str(m["References"] or ""),
        date=sent.astimezone(zone).isoformat() if sent else None,
        to=str(m["To"] or ""),
        headers=list((k, str(v)) for k, v in m.items()),
    )


def add(c, s, v, path, name, mime, raw, meta, parent=None):
    ident = key(v, path)
    b = blob(c, s, raw)
    dup = c.execute(
        "select id from source_part where blob=%s order by ord limit 1", (b,)
    ).fetchone()
    c.execute(
        "insert into source_part(id,version,name,mime,meta,blob,parent,duplicate) values(%s,%s,%s,%s,%s,%s,%s,%s) on conflict do nothing",
        (ident, v, name, mime, J(dict(meta, path=path)), b, parent, dup and dup["id"]),
    )
    return ident


def inventory(c, s, v, m, meta, path="0", parent=None, depth=0):
    if depth > 20:
        raise ValueError("MIME depth")
    for i, p in enumerate(
        m.iter_parts()
        if m.get_content_maintype() == "multipart" and m.is_multipart()
        else [m]
    ):
        loc = f"{path}.{i}"
        if p.get_content_maintype() == "multipart" and p.is_multipart():
            inventory(c, s, v, p, meta, loc, parent, depth + 1)
            continue
        mime = p.get_content_type()
        raw = p.get_payload(decode=True)
        if raw is None:
            raw = (
                p.get_payload(0).as_bytes(policy=policy.SMTP)
                if p.is_multipart()
                else b""
            )
        name = p.get_filename() or (
            "Вложенное письмо.eml"
            if mime == "message/rfc822"
            else "Текст письма"
            if mime.startswith("text/")
            else mime
        )
        add(
            c,
            s,
            v,
            loc,
            name,
            mime,
            raw,
            dict(
                meta,
                charset=p.get_content_charset(),
                attachment=bool(
                    p.get_filename()
                    or p.get_content_disposition() == "attachment"
                    or not mime.startswith("text/")
                ),
            ),
            parent,
        )


def register(c, s, folder, path, raw, verified=None, thread=None):
    if folder not in cfg["folders"]:
        raise PermissionError
    m = message_from_bytes(raw, policy=policy.default)
    meta = metadata(
        m,
        demo
        or (verified is None and cfg.get("trusted_offline") is True)
        or bool(verified and verified.lower() == parseaddr(str(m["From"]))[1].lower()),
    )
    meta["thread"] = thread
    mid = meta["mid"] or key(raw)
    msg = key(s, cfg["mailbox"], mid)
    v = key(msg, raw)
    c.execute(
        "insert into message values(%s,%s,%s,%s) on conflict do nothing",
        (msg, s, cfg["mailbox"], mid),
    )
    if c.execute(
        "insert into message_version(id,message,meta,sent) values(%s,%s,%s,%s) on conflict do nothing returning id",
        (v, msg, J(meta), meta["date"] or now()),
    ).fetchone():
        blob_id = blob(c, s, raw)
        c.execute(
            "update message_version set meta=meta || %s where id=%s",
            (J(dict(original=blob_id)), v),
        )
        c.execute("insert into run(version) values(%s)", (v,))
        try:
            with c.transaction():
                inventory(c, s, v, m, meta)
        except Exception as err:
            c.execute(
                "update run set state='failed',error=%s where version=%s",
                ("MIME " + type(err).__name__, v),
            )
    c.execute(
        "insert into locator values(%s,%s,%s) on conflict do nothing", (v, folder, path)
    )
    return v


def mark(c, s, name, cursor=None, error=None):
    c.execute(
        """insert into folder values(%s,%s,%s,%s,%s) on conflict(scope,name) do update set cursor=coalesce(excluded.cursor,folder.cursor),synced=coalesce(excluded.synced,folder.synced),error=excluded.error""",
        (s, name, cursor, None if error else now(), error),
    )


def directory(root, s=scope):
    root = Path(root).resolve()
    for name in cfg["folders"]:
        d = (root / name).resolve()
        if not d.is_relative_to(root):
            raise PermissionError
        if not d.is_dir():
            with db() as c:
                mark(c, s, name, error="Папка недоступна")
            continue
        with db() as c:
            mark(c, s, name, error="Идёт сверка")
        for f in sorted(d.rglob("*")):
            if f.suffix.lower() != ".eml" or not f.resolve().is_relative_to(d):
                continue
            with db() as c:
                register(c, s, name, str(f.relative_to(root)), f.read_bytes())
                mark(c, s, name, str(f.relative_to(root)), "Идёт сверка")
        with db() as c:
            mark(c, s, name)


def exchange(transport=None, s=scope):
    # Exchange Online via Graph. Never follow links outside configured folder.
    if transport is None and not enabled("EXCHANGE"):
        raise PermissionError()
    base = cfg.get("graph", "https://exchange.invalid/v1.0").rstrip("/")
    if urlsplit(base).scheme != "https":
        raise ValueError()
    account = base + "/users/" + quote(cfg["mailbox"], safe="")
    with httpx.Client(
        transport=transport,
        timeout=45,
        headers={
            "Authorization": "Bearer "
            + ("test" if transport else os.environ["EXCHANGE_TOKEN"])
        },
    ) as client:
        for folder in cfg["folders"]:
            endpoint = (
                account
                + "/mailFolders/"
                + quote(cfg.get("folder_ids", {}).get(folder, folder), safe="")
                + "/messages"
            )
            start = endpoint + "/delta?$select=id,conversationId,sender"
            with db() as c:
                row = c.execute(
                    "select cursor from folder where scope=%s and name=%s", (s, folder)
                ).fetchone()
            url = (row or {}).get("cursor") or start
            reset = False
            try:
                for _ in range(100000):
                    if url.split("?")[0] != start.split("?")[0]:
                        raise PermissionError()
                    r = client.get(url)
                    if r.status_code == 410 and not reset:
                        url = start
                        reset = True
                        continue
                    body = r.raise_for_status().json()
                    link = body.get("@odata.nextLink")
                    with db() as c:
                        for item in body["value"]:
                            if "@removed" in item:
                                continue
                            name = quote(item["id"], safe="")
                            raw = (
                                client.get(endpoint + "/" + name + "/$value")
                                .raise_for_status()
                                .content
                            )
                            register(
                                c,
                                s,
                                folder,
                                name,
                                raw,
                                item.get("sender", {})
                                .get("emailAddress", {})
                                .get("address")
                                or "",
                                item.get("conversationId"),
                            )
                        mark(
                            c,
                            s,
                            folder,
                            link or body["@odata.deltaLink"],
                            "Идёт сверка" if link else None,
                        )
                    if not link:
                        break
                else:
                    raise ValueError("pagination")
            except Exception as e:
                with db() as c:
                    mark(c, s, folder, error=type(e).__name__)

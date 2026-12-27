import io
import json
import os
import smtplib
import ssl
from email.message import EmailMessage
from pathlib import Path

import xlsxwriter

from .db import cfg, cutoff, db, demo, enabled, scope
from .query import stats
from .state import KIND, S, dt, freeze, obj

COLUMNS = json.loads(Path("app/columns.json").read_text())


def stamp(s):
    return dt(s).strftime("%d.%m.%Y %H:%M") if s else "—"


def base():
    return os.getenv("ZRDS_URL", cfg.get("url", "http://127.0.0.1:7310")).rstrip("/")


def coverage(d):
    return (
        ("Неполные данные. " if d["partial"] else "")
        + "Срез "
        + stamp(d["asof"])
        + " · "
        + d["zone"]
        + ". "
        + ("Исходящие недоступны. " if not d["sent"] else "")
        + " ".join(
            f"{f['name']} · {f['letters']} писем с {stamp(f['first'])}, синхронизация {stamp(f['synced'])} {f['error'] or ''}"
            for f in d["folders"]
        )
        + " "
        + " ".join(p["name"] + " · " + p["reason"] for p in d["parts"] if p["reason"])
    )


def draft(d):
    q, z = d["q"], d["z"]
    m = stats(q, z)
    sections = []
    for k, n in [
        ("open", "Требуют ответа"),
        ("check", "Нужна проверка"),
        ("bank", "Сбер и риски"),
        ("answered", "Ответ направлен"),
    ]:
        if k == "bank":
            items = [
                dict(
                    z=b["z"],
                    text=f"{b['bank']}. {b['condition']} "
                    + (" · ".join(r["type"] for r in b["risks"]) or b["risk_note"]),
                )
                for b in z
            ]
        else:
            items = [
                dict(
                    z=x["z"],
                    id=x["id"],
                    text=" · ".join(
                        filter(
                            None,
                            [
                                x["title"],
                                x["status"],
                                x["missing"],
                                "Срок " + stamp(x["due"]) if x["due"] else "",
                                "Просрочен" if x["late"] else "",
                                x["author"],
                                stamp(x["reply"]) if x["reply"] else "",
                            ],
                        )
                    ),
                )
                for x in q
                if x["group"] == k
            ]
        sections.append(
            dict(title=n, count=m[k] if k != "bank" else len(z), items=items)
        )
    return dict(
        subject="ЗРДС | Ежедневный статус запросов ТеДо | " + stamp(d["asof"])[:10],
        intro=f"{m['z']} ЗРДС · {m['questions']} запросов · {m['late']} просрочено. "
        + coverage(d),
        sections=sections,
        url=base() + "/?snapshot=" + d["id"],
    )


def render(report):
    lines = [report["intro"]]
    for section in report["sections"]:
        lines.append("\n" + section["title"] + " · " + str(section["count"]))
        for x in section["items"]:
            lines.append(
                (x["z"] or "Без номера") + " " + x.get("id", "") + " · " + x["text"]
            )
    lines.append(report["url"])
    return "\n".join(lines)


def tick():
    at = cutoff()
    if at.hour < 9 or at.weekday() not in cfg.get("days", range(7)):
        return
    day = at.date()
    group = cfg.get("audience", "preview")
    with db() as c:
        if not c.execute("select 1 from folder where scope=%s", (scope,)).fetchone():
            return
        if c.execute(
            "select 1 from folder where scope=%s and error='Идёт сверка'", (scope,)
        ).fetchone():
            return
        if c.execute(
            "select 1 from delivery where scope=%s and day=%s and audience=%s",
            (scope, day, group),
        ).fetchone():
            return
        if not c.execute(
            "select pg_try_advisory_lock(hashtext(%s)) ok", (scope,)
        ).fetchone()["ok"]:
            return
        if c.execute(
            "select 1 from run r join message_version v on r.version=v.id join message m on m.id=v.message where scope=%s and state in ('running','ready')",
            (scope,),
        ).fetchone():
            return
        sid = freeze(c, scope, at.replace(hour=9, minute=0, second=0, microsecond=0))
        c.execute(
            "insert into delivery(scope,day,audience,snapshot,state) values(%s,%s,%s,%s,%s) on conflict do nothing",
            (
                scope,
                day,
                group,
                sid,
                "preview" if demo or not cfg.get("outbound") else "queued",
            ),
        )


def send_one():
    if not enabled("SEND") or not cfg.get("outbound"):
        raise PermissionError
    with db() as c:
        r = c.execute(
            """select d.*,s.data from delivery d join snapshot s on s.id=d.snapshot and s.scope=d.scope where d.scope=%s and d.audience=%s and d.state='queued' for update of d skip locked limit 1""",
            (scope, cfg["audience"]),
        ).fetchone()
        if not r:
            return

        def record(status):
            c.execute(
                "update delivery set state=%s,updated=now() where snapshot=%s and audience=%s",
                (status, r["snapshot"], r["audience"]),
            )
            c.commit()

        target = cfg["groups"][r["audience"]]
        if (
            target["scope"] != scope
            or not target["addresses"]
            or not r["data"]["versions"]
        ):
            return record("hold")
        rep = draft(r["data"])
        msg = EmailMessage()
        msg["Subject"] = rep["subject"]
        msg["From"] = cfg["sender"]
        msg["To"] = ", ".join(target["addresses"])
        msg.set_content(render(rep))
        record("unknown")
        with smtplib.SMTP_SSL(
            cfg["smtp"], timeout=25, context=ssl.create_default_context()
        ) as server:
            server.login(cfg["sender"], os.environ["SMTP_PASSWORD"])
            failed = server.send_message(msg, to_addrs=target["addresses"])
        record("partial" if failed else "sent")


if __name__ == "__main__":
    send_one()


class Link(str):
    pass


def workbook(d, q, z, filters, all_rows, limit=1048570):
    dest = io.BytesIO()
    book = xlsxwriter.Workbook(
        dest,
        dict(strings_to_formulas=False, strings_to_urls=False, constant_memory=True),
    )

    def fmt(**kwargs):
        return book.add_format(
            dict(
                font_name="Calibri",
                font_size=11,
                valign="vcenter",
                text_wrap=True,
                **kwargs,
            )
        )

    head = fmt(bg_color="#234FBD", font_color="white", bold=True)
    title = fmt(bold=True, font_color="#234FBD")
    normal = fmt()
    date = fmt(num_format="dd.mm.yyyy hh:mm")
    tones = {
        v: fmt(bg_color=c)
        for v, c in zip(S, ["#FFF4E0", "#EEF1FF", "#FFF0ED", "#EDF1F6", "#E6F7EF"])
    }

    def sheet(index, rows):
        name = list(COLUMNS)[index]
        sub, cols = COLUMNS[name]
        pos = 0

        def start(part):
            tab = book.add_worksheet(
                name if part == 0 else name[:24] + " " + str(part + 1)
            )
            tab.hide_gridlines(2)
            tab.freeze_panes(6, 3)
            tab.set_column(0, 0, 3)
            tab.merge_range(1, 1, 1, min(6, len(cols)), sub, title)
            tab.write(2, 1, name, title)
            tab.write(3, 1, stamp(d["asof"]), normal)
            tab.write(3, 2, d["zone"])
            tab.set_row(5, 42)
            for i, col in enumerate(cols, 1):
                tab.set_column(
                    i,
                    i,
                    40
                    if any(
                        k in col.lower()
                        for k in (
                            "текст",
                            "запрос аудитора",
                            "пояснение",
                            "фрагмент",
                            "описание",
                            "значение",
                        )
                    )
                    else 23,
                )
                tab.write(5, i, col, head)
            return tab

        tab = start(0)
        for values in rows:
            if len(values) != len(cols):
                raise ValueError((name, len(values), len(cols)))
            for offset in range(
                0, max([1] + [len(v) for v in values if isinstance(v, str)]), 32000
            ):
                if pos and pos % limit == 0:
                    tab.autofilter(5, 1, 5 + limit, len(cols))
                    tab = start(pos // limit)
                row = 6 + pos % limit
                pos += 1
                tab.set_row(row, 45)
                for i, v in enumerate(values, 1):
                    if isinstance(v, Link):
                        tab.write_url(
                            row,
                            i,
                            base() + "/api/" + d["id"] + "/source/" + v,
                            string="Письмо " + v[:8],
                        )
                    elif isinstance(v, str):
                        tab.write_string(
                            row,
                            i,
                            v[offset : offset + 32000] if len(v) > 32000 else v,
                            tones.get(v, normal),
                        )
                    elif hasattr(v, "tzinfo"):
                        tab.write_datetime(row, i, v.replace(tzinfo=None), date)
                    else:
                        tab.write(row, i, v, normal)
        tab.autofilter(5, 1, 5 + ((pos - 1) % limit + 1 if pos else 1), len(cols))

    B = {b["z"]: b for b in z}
    m = stats(q, z)

    def dateval(t):
        return dt(t) if t else None

    def link(e):
        return Link(e["source"]) if e and e.get("source") else ""

    def decision(b):
        return link(next((e for e in b["history"] if e["id"] == b["decision"]), None))

    def types(b):
        return ", ".join(r["type"] for r in b["risks"])

    def yn(val):
        return "Да" if val else "Нет"

    def register():
        seen = set()
        for x in q:
            b = B.get(x["z"], obj(""))
            first = x["first"] or {}
            yield [
                x["z"],
                x["id"],
                x["title"],
                x["status"],
                dateval(x["due"]),
                yn(x["late"]),
                x["missing"],
                b["bank"],
                types(b),
                dateval(x["reply"]),
                x["author"],
                link(x["last"]),
                x["topic"],
                x["body"],
                dt(x["at"]),
                x["auditor"],
                link(x["history"][0]),
                dateval(first.get("at")),
                first.get("author"),
                link(first),
                dateval(x["follow"]),
                x["reaction"],
                x["age"],
                dateval(b["at"]),
                b["author"],
                b["condition"],
                b["risk_note"],
                dt(d["asof"]),
                yn(x["group"] == "check"),
                decision(b),
                x["answer"],
                link(x.get("follow_event")),
                ", ".join(
                    p["name"]
                    for p in d["parts"]
                    if p["reason"]
                    and p["version"] in {e["source"] for e in x["history"]}
                ),
                int(x["id"] not in seen),
            ]
            seen.add(x["id"])

    sheet(0, register())
    sheet(
        1,
        (
            [
                b["z"],
                b["overall"],
                sum(b["counts"]),
                *b["counts"],
                b["bank"],
                dateval(b["at"]),
                b["author"],
                decision(b),
                b["condition"],
                b["risk_note"],
                len(b["risks"]),
                types(b),
                dt(d["asof"]),
            ]
            for b in z
        ),
    )
    history = [(x["z"], x["id"], e) for x in q for e in x["history"]] + [
        (b["z"], "", e) for b in z for e in b["history"]
    ]
    sheet(
        2,
        (
            [
                e["id"],
                a,
                i,
                KIND[e["kind"]],
                dt(e["at"]),
                e["author"],
                e["quote"],
                e["before"],
                e["after"],
                i or a,
                dt(e["loaded"]),
                link(e),
            ]
            for a, i, e in sorted(history, key=lambda t: t[2]["at"])
        ),
    )
    sheet(
        3,
        (
            [
                b["z"],
                e["id"],
                dt(e["at"]),
                e["author"],
                e["after"],
                e["quote"],
                " · ".join(e.get("conditions", [])),
                b.get("fulfilled") if e["id"] == b["decision"] else "",
                e["summary"],
                e.get("version"),
                yn(e["id"] == b["decision"]),
                link(e),
            ]
            for b in z
            for e in b["history"]
            if e["kind"] == "bank"
        ),
    )
    sheet(
        4,
        (
            [
                r["id"],
                b["z"],
                r["type"],
                r["status"],
                r["text"],
                r["author"],
                dt(r["at"]),
                dateval(r.get("closed")),
                r.get("resolution", r["text"]),
                link(r),
                r.get("closure", r["id"]),
            ]
            for b in z
            for r in b["all_risks"]
        ),
    )
    sheet(
        5,
        [
            ["Режим", "Вся история" if all_rows else "По фильтрам", d["id"]],
            ["Срез", dt(d["asof"]), d["zone"]],
            ["Охват", coverage(d), ""],
            ["Отбор", json.dumps(filters, ensure_ascii=False), ""],
            ["Словарь", d["dictionary"], ""],
            ["Первая дата", dateval(min((x["at"] for x in q), default=None)), ""],
        ]
        + [
            [k, v, ""]
            for k, v in zip(
                [
                    "Строки",
                    "Запросы",
                    "ЗРДС",
                    "Требуют ответа",
                    "Проверка",
                    "Просрочено",
                    "Отвечены",
                    "Доля, %",
                    "ЗРДС с рисками",
                    "Риски",
                    "ЗРДС к ответу",
                    "Без решения",
                    "Медиана, ч",
                    "Без темы",
                ],
                m.values(),
            )
        ],
    )
    book.close()
    return dest.getvalue()

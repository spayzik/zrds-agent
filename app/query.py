from collections import defaultdict
from datetime import timedelta
from statistics import median

from .state import BANK, CHECK, NO, OPEN, S, dt, obj, priority

UNDECIDED = (BANK["review"], CHECK, NO)


def options(d):
    qs = d["q"]
    zs = d["z"]
    return dict(
        status=S,
        bank=list(dict.fromkeys([*BANK.values(), NO])),
        topic=sorted({x["topic"] for x in qs}),
        risk=sorted({r["type"] for b in zs for r in b["all_risks"]})
        + ["Не обнаружены"],
        auditor=sorted({x["auditor"] for x in qs}),
        author=sorted(
            {e["author"] for x in qs for e in x["history"] if e["kind"] == "answer"}
        ),
        term=["Просрочен", "Установлен", "Без срока"],
        bankopen=["Без решения"],
        riskstate=["Открыт", "Снят / устранён", "Не определён"],
        section=["Без номера", "Без вопросов", "Сомнительные связи", "Повторные"],
        grain=["День", "Неделя", "Месяц"],
    )


def select(d, f):
    qs = d["q"]
    zs = d["z"]
    B = {b["z"]: b for b in zs}
    needle = f.get("text", "").strip().casefold()

    def match(b, q=None):
        if (
            f.get("bank")
            and b["bank"] != f["bank"]
            or f.get("bankopen")
            and b["bank"] not in UNDECIDED
        ):
            return False
        risk = f.get("risk")
        rs = f.get("riskstate")
        if risk == "Не обнаружены":
            if b["risks"]:
                return False
        elif (risk or rs) and not any(
            (not risk or r["type"] == risk) and r["status"] == (rs or "Открыт")
            for r in b["all_risks"]
        ):
            return False
        if (
            needle
            and needle
            not in " ".join(
                [
                    b["z"],
                    b["bank"],
                    *(e["quote"] for e in b["history"]),
                    *(
                        [
                            q["id"],
                            q["title"],
                            q["topic"],
                            q["missing"],
                            q["auditor"],
                            q["author"],
                            *(e["quote"] for e in q["history"]),
                        ]
                        if q
                        else []
                    ),
                ]
            ).casefold()
        ):
            return False
        k = f.get("kpi")
        section = f.get("section")
        if k == "4" and not b["risks"]:
            return False
        if f.get("ids") and (not q or q["id"] not in f["ids"].split(",")):
            return False
        if not q:
            return (
                k in (None, "", "0", "4")
                and section in (None, "", "Без вопросов")
                and not any(
                    f.get(a)
                    for a in (
                        "topic",
                        "auditor",
                        "author",
                        "status",
                        "from",
                        "to",
                        "term",
                        "replyday",
                        "group",
                        "title",
                    )
                )
            )
        if (
            section == "Без вопросов"
            or section == "Без номера"
            and q["z"]
            or section == "Сомнительные связи"
            and q["status"] != S[3]
            and q["z"]
            or section == "Повторные"
            and not q["repeats"]
        ):
            return False
        if any(
            f.get(a) and q[a] != f[a]
            for a in ("status", "topic", "auditor", "group", "title")
        ):
            return False
        if (
            f.get("from")
            and q["at"][:10] < f["from"]
            or f.get("to")
            and q["at"][:10] > f["to"]
        ):
            return False
        if (f.get("author") or f.get("replyday")) and not any(
            e["kind"] == "answer"
            and (not f.get("author") or e["author"] == f["author"])
            and (not f.get("replyday") or e["at"][:10] == f["replyday"])
            for e in q["history"]
        ):
            return False
        if not {
            "Просрочен": q["late"],
            "Без срока": not q["due"],
            "Установлен": bool(q["due"]),
        }.get(f.get("term"), True):
            return False
        return {
            "2": q["status"] in OPEN,
            "3": q["late"],
            "5": q["group"] == "check",
        }.get(k, True)

    result = [q for q in qs if match(B.get(q["z"], obj("")), q)]
    present = {q["z"] for q in result}
    objects = [b for b in zs if b["z"] in present or not sum(b["counts"]) and match(b)]
    if f.get("sort") in ("1", "2"):
        result.sort(key=lambda q: (q["z"], q["id"]), reverse=f["sort"] == "2")
        objects.sort(key=lambda z: z["z"], reverse=f["sort"] == "2")
    else:
        result.sort(key=priority)
    return result, objects


def stats(q, z):
    unique = {x["id"]: x for x in q}
    n = len(unique)
    answered = sum(x["group"] == "answered" for x in unique.values())
    speed = {x["id"]: x["speed"] for x in q if x["speed"] is not None}
    return dict(
        rows=len(q),
        questions=n,
        z=len(z),
        open=sum(x["group"] == "open" for x in unique.values()),
        check=sum(x["group"] == "check" for x in unique.values()),
        late=len({x["id"] for x in q if x["late"]}),
        answered=answered,
        percent=round(100 * answered / n, 1) if n else None,
        risk_z=sum(bool(b["risks"]) for b in z),
        risks=sum(len(b["risks"]) for b in z),
        open_z=len({x["z"] for x in q if x["status"] in OPEN and x["z"]}),
        undecided=sum(b["bank"] in UNDECIDED for b in z),
        median=round(median(speed.values()), 1) if speed else None,
        unknown=len({x["id"] for x in q if x["topic"] == "Не установлена"}),
    )


def analytics(d, q, z, f):
    B = {b["z"]: b for b in z}
    panels = defaultdict(dict)

    def add(name, label, identity, filters):
        panels[name].setdefault(label, dict(label=label, filters=filters, ids=set()))[
            "ids"
        ].add(identity)

    for b in z:
        add("Позиция Сбера", b["bank"], b["z"], dict(bank=b["bank"]))
        for r in b["risks"]:
            add("Открытые риски", r["type"], b["z"], dict(risk=r["type"]))
            add(
                "Риск × Сбер",
                r["type"] + " · " + b["bank"],
                b["z"],
                dict(risk=r["type"], bank=b["bank"]),
            )
    for x in q:
        i = x["id"]
        t = x["topic"]
        s = x["status"]
        b = B.get(x["z"])
        add("Статусы ответов", s, i, dict(status=s))
        add("Темы вопросов", t, i, dict(topic=t))
        add("Типовые вопросы", x["title"], i, dict(title=x["title"]))
        add("Тема × ответ", t + " · " + s, i, dict(topic=t, status=s))
        if b:
            add(
                "Сбер × ответ", b["bank"] + " · " + s, i, dict(bank=b["bank"], status=s)
            )
            for r in b["risks"]:
                add(
                    "Риск × тема",
                    r["type"] + " · " + t,
                    i,
                    dict(risk=r["type"], topic=t),
                )
        for k, n in [("age", "Возраст ожидания"), ("speed", "Первый ответ")]:
            if x[k] is not None:
                add(
                    n,
                    "До суток"
                    if x[k] < 24
                    else "1–3 дня"
                    if x[k] < 72
                    else "От 3 дней",
                    i,
                    {},
                )
        if x["repeats"]:
            add("Повторы", "Повторные требования", i, dict(section="Повторные"))
    opened = {x["id"] for x in q if x["group"] == "open"}
    for name, rows in panels.items():
        for cell in rows.values():
            ids = cell.pop("ids")
            cell["count"] = len(ids)
            if not cell["filters"]:
                cell["filters"] = dict(ids=",".join(sorted(ids)))
            if name in ["Темы вопросов", "Типовые вопросы"]:
                cell["share"] = round(100 * len(ids & opened) / len(ids))
    grain = f.get("grain", "День")

    def period(t):
        date = dt(t).date()
        return str(
            date - timedelta(days=date.weekday())
            if grain == "Неделя"
            else date.replace(day=1)
            if grain == "Месяц"
            else date
        )

    history = defaultdict(dict)
    seen = {x["id"] for x in q}
    for x in d["q"]:
        if x["id"] not in seen:
            continue
        for e in x["history"]:
            history[period(e["at"])][e["id"], x["id"], x["z"]] = e
    current = {}
    series = []
    start = f.get("from") or min(history, default=d["asof"][:10])
    end = min(f.get("to") or d["asof"][:10], d["asof"][:10])
    date = dt(start)
    while date.date() <= dt(end).date() and len(history) < 5000:
        history[period(date.isoformat())]
        date += timedelta(days=1)
    for day, entries in sorted(history.items()):
        if day > period(end):
            continue
        sets = [set(), set(), set()]
        for (_, i, zid), e in sorted(entries.items(), key=lambda x: x[1]["at"]):
            if e["at"][:10] > end:
                continue
            current[i, zid] = e["after"]
            if e["at"][:10] < start:
                continue
            if e["kind"] == "request":
                sets[0].add(i)
            if e["kind"] == "answer" and e.get("coverage") in ("full", "partial"):
                sets[1].add(i)
            if e["kind"] == "repeat" or e.get("value") == "rework":
                sets[2].add(i)
        if day >= period(start):
            series.append(
                [
                    day,
                    *[sorted(x) for x in sets],
                    sorted({i for (i, _), v in current.items() if v in OPEN}),
                ]
            )
    order = [
        "Статусы ответов",
        "Позиция Сбера",
        "Темы вопросов",
        "Открытые риски",
        "Типовые вопросы",
        "Возраст ожидания",
        "Первый ответ",
        "Повторы",
        "Риск × Сбер",
        "Тема × ответ",
        "Сбер × ответ",
        "Риск × тема",
    ]
    return dict(panels=[[n, list(panels[n].values())] for n in order], series=series)

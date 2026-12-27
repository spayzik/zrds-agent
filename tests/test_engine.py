import json

import pytest

from app.query import select, stats
from app.qwen import Overflow, ask, payload, validate
from app.state import BANK, CHECK, S, dt, project

T = "2026-03-01T10:00:00+03:00"
AT = dt("2026-03-05T13:00:00+03:00")
A, B = "АК26-016992", "АК26-008675"


def ev(i, k, z=None, ref=None, **kw):
    return dict(
        id=str(i),
        kind=k,
        z=z if z is not None else [A],
        ref=ref,
        at=T,
        author="Участник",
        quote="основание " + str(i),
        summary="текст " + str(i),
        source="m",
        loaded=T,
        role="bank",
        **kw,
    )


def test_T01_T03_T04():
    events = [
        ev(1, "request"),
        ev(2, "request"),
        ev(3, "request", [A, B]),
        ev(4, "answer", ref="2", coverage="full"),
    ]
    q, z = project(events, AT)
    assert [x["status"] for x in sorted(q, key=lambda x: x["id"])] == [
        S[0],
        S[4],
        S[0],
        S[0],
    ]
    assert stats(q, z)["questions"] == 3 and len(q) == 4
    events.append(ev(5, "answer", ref="3", coverage="full"))
    q, z = project(events, AT)
    assert stats(*select(dict(q=q, z=z), dict(status=S[4])))["answered"] == 1
    events.append(
        ev(6, "answer", ref="1", coverage="partial", missing="Нужна ведомость")
    )
    events.append(ev(7, "clarification", ref="1", due_raw="2 марта, 09:00"))
    q, z = project(events, AT)
    assert q[0]["status"] == S[1] and q[0]["late"] and q[0]["missing"]
    events.append(ev(8, "answer", ref="1", coverage="full"))
    events.append(ev(9, "repeat", ref="1"))
    q, z = project(events, AT)
    a = next(x for x in q if x["id"] == "1")
    assert (
        a["status"] == S[2]
        and not a["due"]
        and a["first"]["id"] == "6"
        and a["last"]["id"] == "8"
    )


def test_T06_T07_T13():
    e = [
        ev(1, "bank", value="conditional", conditions=["после осмотра"]),
        ev(2, "risk", value="opened"),
        ev(3, "risk", value="opened"),
    ]
    b = project(e, AT)[1][0]
    assert b["condition"] == "после осмотра"
    e.extend([ev(4, "bank", value="refused"), ev(5, "risk", ref="2", value="resolved")])
    b = project(e, AT)[1][0]
    assert b["bank"] == CHECK and len(b["risks"]) == 1 and b["risks"][0]["id"] == "3"
    e.append(ev(6, "bank", ref="4", value="approved"))
    assert project(e, AT)[1][0]["bank"] == BANK["approved"]
    assert (
        project(e[:1] + [ev(7, "condition", ref="1", value="fulfilled")], AT)[1][0][
            "bank"
        ]
        == BANK["approved"]
    )
    assert project([ev(9, "request", [])], AT)[1] == []
    assert project([ev(10, "request")], AT, False)[0][0]["status"] == S[3]


def test_T02_T05_attribution_no_semantic_filter():
    text = "АК26-016992. Откройте разбивку начисления за ночную смену"
    p = dict(id="p", role="auditor", text=text)
    a = dict(
        kind="request",
        ref=None,
        proof=[["p", text]],
        z=[A],
        summary="Уточнить доплату",
        confidence=0.001,
        topic=15,
    )
    wrong = [
        dict(a, kind="bank", value="approved"),
        dict(a, z=[B]),
        dict(a, proof=[["evil", text]]),
        dict(a, ref="wrong"),
        None,
        dict(a, kind=[]),
    ]
    v, errors = validate(dict(events=[a, *wrong]), [p], [])
    assert len(v) == 2 and not v[1]["z"] and "topic" not in v[0] and len(errors) >= 6
    assert not validate(dict(events=[a]), [dict(p, context_only=True)], [])[0]
    assert "tools" not in json.loads(payload([p], []))
    assert not validate(
        dict(events=[dict(a, kind="bank", value="approved")]),
        [dict(p, role="unknown")],
        [],
    )[0]
    with pytest.raises(Overflow):
        ask(None, "f", b"{}", lambda _: json.loads("{"))


def test_id_is_not_joined_to_digits_in_neighboring_fields():
    event = dict(
        kind="request",
        ref=None,
        z=[A],
        summary="Проверить расчёт",
        proof=[["part", "123"]],
    )
    part = dict(id="part", role="auditor", text="123", subject=A, file="456.txt")
    result = dict(events=[event], issues=[])
    valid, issues = validate(result, [part], [])
    assert not issues and valid[0]["z"] == [A]
    for subject in [A + "9", "АК26-", "9" + A]:
        rejected, issues = validate(
            result, [dict(part, subject=subject, file="016992.pdf")], []
        )
        assert issues and rejected[0]["z"] == []

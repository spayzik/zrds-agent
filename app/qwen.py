"""Only the model interprets correspondence. Validation checks attribution and structure."""

import hashlib
import json
import re
import time
from pathlib import Path

import httpx

from . import llm
from .db import J, cfg, demo, key

SYSTEM = Path("app/system.txt").read_text()
MODEL = "fixture-replay" if demo else cfg["model"]
REPLAY = json.loads(Path("fixture/transport.json").read_text()) if demo else {}
KINDS = "request clarification repeat answer reaction bank condition risk".split()
FIELDS = {
    k: {"type": "string"}
    for k in "summary topic due_raw missing risk_type version".split()
}
FIELDS.update(
    kind={"enum": KINDS},
    ref={"type": ["string", "null"]},
    proof={
        "type": "array",
        "items": {
            "type": "array",
            "items": {"type": ["string", "null"]},
            "minItems": 2,
            "maxItems": 2,
        },
        "minItems": 1,
    },
    coverage={
        "enum": ["full", "partial", "unknown"],
        "description": "Совокупно по всем доказательствам данного вопроса и ЗРДС",
    },
    value={
        "enum": "accepted rework review approved conditional refused withdrawn opened resolved unknown absent fulfilled".split()
    },
)
for k in ["z", "conditions", "tags"]:
    FIELDS[k] = {"type": "array", "items": {"type": "string"}}
FIELDS["ref"]["description"] = (
    "Ключ конкретного требования. Для банка указывай предыдущее решение только при явной замене. Для снятия риска или исполнения условия укажи риск или решение."
)
FIELDS["value"]["description"] = (
    "bank: review, approved, conditional, refused, withdrawn. reaction: accepted, rework. risk: opened, resolved, absent, unknown. condition: fulfilled только при явном исполнении."
)
FIELDS["due_raw"]["description"] = (
    "Дословный срок аудитора с датой и временем, если названы"
)
FIELDS["proof"]["description"] = (
    "Пары [id, дословная цитата]. Если подтверждает изображение, вместо цитаты разрешён null."
)
SCHEMA = {
    "type": "object",
    "required": ["events", "issues"],
    "properties": {
        "events": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": FIELDS,
                "required": ["kind", "ref", "z", "summary", "proof"],
                "additionalProperties": False,
            },
        },
        "issues": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {"parts": FIELDS["z"], "reason": FIELDS["summary"]},
                "required": ["parts", "reason"],
            },
        },
    },
    "additionalProperties": False,
}


def encode(x):
    return json.dumps(x, ensure_ascii=False, separators=(",", ":")).encode()


def canonical_dashes(value):
    return value.upper().replace("–", "-").replace("‑", "-").replace("—", "-")


def norm(z):
    return re.sub(r"\s+", "", canonical_dashes(z))


def contains_id(text, z):
    # Avoid merging evidence from independent fields, rows or parts.
    token = r"[^\S\r\n]*".join(re.escape(ch) for ch in z)
    return bool(re.search(r"(?<!\d)" + token + r"(?!\d)", canonical_dashes(text)))


def valid_id(z):
    return bool(
        re.fullmatch(cfg.get("id_pattern", r"АК\d{2}-\d{6}"), z)
        or demo
        and re.fullmatch("A-00[1-6]", z)
    )


def validate(result, parts, candidates):
    issues = []
    events = []
    if not isinstance(result.get("issues"), list):
        issues.append(dict(reason="Отсутствует массив issues"))
    P = {p["id"]: p for p in parts}
    C = {x["ref"]: x for x in candidates}
    for issue in (
        result.get("issues", []) if isinstance(result.get("issues"), list) else []
    ):
        if isinstance(issue, dict) and isinstance(issue.get("reason"), str):
            issues.append(
                dict(
                    reason=issue["reason"],
                    parts=[
                        p
                        for p in issue.get("parts", [])
                        if isinstance(p, str) and p in P
                    ]
                    if isinstance(issue.get("parts"), list)
                    else [],
                )
            )
    for i, x in enumerate(result["events"]):
        bad = []

        def flag(reason):
            bad.append(reason)

        if not isinstance(x, dict):
            issues.append(dict(index=i, reason="Ожидался объект"))
            continue
        kind = x.get("kind")
        e = {}
        for k, v in x.items():
            if k not in FIELDS:
                continue
            if k == "proof":
                continue
            if (
                k == "ref"
                and v is None
                or k in ("tags", "conditions", "z")
                and isinstance(v, list)
                and all(isinstance(a, str) for a in v)
                or k not in ("tags", "conditions", "z")
                and isinstance(v, str)
                and v in FIELDS[k].get("enum", [v])
            ):
                e[k] = v
            else:
                issues.append(
                    dict(
                        index=i, reason="Поле " + k + " имеет неверный тип или значение"
                    )
                )
        proof = []
        for pair in x.get("proof", []) if isinstance(x.get("proof"), list) else []:
            if (
                not isinstance(pair, list)
                or len(pair) != 2
                or not isinstance(pair[0], str)
                or pair[0] not in P
            ):
                flag("Неизвестный фрагмент")
                continue
            p = P[pair[0]]
            quote = pair[1]
            if (
                quote is None
                and p.get("visual")
                or isinstance(quote, str)
                and quote.strip()
                and (
                    quote in p["text"]
                    or quote in p.get("subject", "")
                    or quote in p.get("file", "")
                )
            ):
                proof.append(pair)
            else:
                flag("Цитата не найдена")
        fresh = [P[p] for p, q in proof if not P[p].get("context_only")]
        if not fresh:
            flag("Нет нового основания")
        role = fresh[0]["role"] if fresh else "unknown"
        if kind not in KINDS or not e.get("summary") or "ref" not in e or "z" not in e:
            flag("Не заполнены обязательные поля")
        if (
            role == "unknown"
            or any(a["role"] != role for a in fresh)
            or (
                kind in ["request", "reaction", "repeat", "clarification"]
                and role != "auditor"
            )
            or (kind == "bank" and role != "bank")
            or (kind == "answer" and role != "employee")
        ):
            flag("Не подтверждены полномочия автора")
        ref = e.get("ref")
        candidate = C.get(ref)
        if ref is not None and not candidate:
            flag("Неизвестная ссылка")
        if (
            kind in ["answer", "reaction", "repeat", "clarification"]
            and (candidate or {}).get("kind") != "request"
        ):
            flag("Не определена связь с вопросом")
        if (
            kind == "risk"
            and e.get("value") == "resolved"
            and (candidate or {}).get("kind") != "risk"
        ):
            flag("Не установлен риск")
        if kind == "condition" and (candidate or {}).get("kind") != "bank":
            flag("Не определено решение")
        if candidate and kind in ["risk", "bank"] and candidate["kind"] != kind:
            flag("Тип ссылки")
        basis = "\n".join(
            p["text"] + "\n" + p.get("subject", "") + "\n" + p.get("file", "")
            for p in fresh
        )
        ids = list(dict.fromkeys(map(norm, e.get("z", []))))
        allowed = (candidate or {}).get("z", [])
        if candidate and not ids and len(allowed) == 1:
            ids = allowed
        for z in ids:
            if not valid_id(z) or (z not in allowed and not contains_id(basis, z)):
                flag("Нет основания для ID " + z)
            if allowed and z not in allowed:
                flag("Конфликт номеров")
        if not ids and (allowed or kind in ["risk", "bank", "condition"]):
            flag("Не установлена ЗРДС")
        if "due_raw" in e and e["due_raw"] not in basis:
            e.pop("due_raw")
            issues.append(dict(index=i, reason="Срок не найден в источнике"))
        if (
            kind == "request"
            and bad
            and all(reason.startswith("Нет основания для ID") for reason in bad)
        ):
            issues.append(dict(index=i, reason=" · ".join(bad), candidate=x))
            ids = []
            bad = []
        if bad:
            issues.append(
                dict(index=i, reason=" · ".join(dict.fromkeys(bad)), candidate=x)
            )
            continue
        proof.sort(key=lambda pair: P[pair[0]].get("context_only", False))
        events.append(dict(e, z=ids, original_z=e.get("z", []), proof=proof))
    return events, issues


def payload(parts, candidates, stage="extract", image=None):
    data = dict(stage=stage, parts=parts, candidates=candidates)
    content = encode(data).decode()
    if image:
        content = [
            dict(type="text", text=content),
            dict(
                type="image_url", image_url=dict(url="data:image/png;base64," + image)
            ),
        ]
    return encode(
        dict(
            model=MODEL,
            **(
                {"chat_template_kwargs": {"enable_thinking": False}}
                if not demo and cfg.get("non_thinking", True)
                else {}
            ),
            temperature=0,
            max_tokens=cfg.get("reserve", 4096),
            messages=[
                dict(role="system", content=SYSTEM),
                dict(role="user", content=content),
            ],
            response_format=dict(
                type="json_schema", json_schema=dict(name="events", schema=SCHEMA)
            ),
        )
    )


class Overflow(Exception):
    pass


def transport(raw):
    if demo:
        task = json.loads(json.loads(raw)["messages"][1]["content"])
        p = task["parts"][0]
        res = REPLAY.get(hashlib.sha256(p["text"].strip().encode()).hexdigest())
        if not res:
            return {
                "events": [],
                "issues": [
                    dict(parts=[p["id"]], reason="Нет записи тестового транспорта")
                ],
            }, {}
        res = json.loads(json.dumps(res))
        for e in res["events"]:
            e["proof"][0][0] = p["id"]
            if e["ref"]:
                e["ref"] = next(
                    (a["ref"] for a in task["candidates"] if a["quote"] == e["ref"]),
                    "?",
                )
        return res, {}
    r = httpx.post(
        llm.endpoint() + "/chat/completions",
        content=raw,
        headers=llm.headers(),
        timeout=cfg.get("timeout", 120),
        trust_env=False,
    )
    if r.status_code == 400 and "context" in r.text.lower():
        raise Overflow()
    response = r.raise_for_status().json()
    if response.get("model") != MODEL:
        raise PermissionError("vLLM вернул другую модель")
    item = response["choices"][0]
    if item["finish_reason"] == "length":
        raise Overflow()
    return json.loads(item["message"]["content"]), response.get("usage", {})


def budget():
    return min(
        cfg.get("max_bytes", 60000),
        cfg.get("context", 65536) - cfg.get("reserve", 4096) - 512,
    )


def ask(c, fid, raw, send=transport):
    if len(raw) > budget():
        raise Overflow()
    for attempt in range(3):
        start = time.monotonic()
        usage = {}
        status = "ok"
        try:
            result, usage = send(raw)
            if not isinstance(result, dict) or not isinstance(
                result.get("events"), list
            ):
                raise ValueError()
            return result
        except (Overflow, json.JSONDecodeError):
            status = "truncated"
            raise Overflow()
        except Exception as e:
            status = type(e).__name__
            if attempt == 2 or isinstance(e, PermissionError):
                raise
            time.sleep(0.2 * 2**attempt)
        finally:
            if c:
                c.execute(
                    "insert into model_call(fragment,request_hash,model,bytes,ms,usage,result) values(%s,%s,%s,%s,%s,%s,%s)",
                    (
                        fid,
                        key(raw),
                        MODEL,
                        len(raw),
                        int(1000 * (time.monotonic() - start)),
                        J(usage),
                        status,
                    ),
                )

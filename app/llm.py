"""Local vLLM transport. No model selection or fallback in the worker."""

import ipaddress
import os
from urllib.parse import urlsplit

import httpx

from .db import cfg, demo, enabled


def endpoint():
    if not enabled("QWEN") or demo:
        raise PermissionError("Qwen выключена")
    return checked_url(cfg["endpoint"], cfg.get("allow_local_http") is True)


def checked_url(value, allow_local_http=False):
    base = value.strip().rstrip("/")
    url = urlsplit(base)
    if (
        not url.hostname
        or url.username is not None
        or url.password is not None
        or url.query
        or url.fragment
        or not url.path.endswith("/v1")
    ):
        raise ValueError("Нужен адрес vLLM до /v1 без логина, ключа и параметров")
    if url.scheme == "https":
        return base
    try:
        ip = ipaddress.ip_address(url.hostname)
        local = ip.is_loopback or any(
            ip in ipaddress.ip_network(n)
            for n in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "fc00::/7")
        )
    except ValueError:
        local = url.hostname == "localhost"
    if not (url.scheme == "http" and local and allow_local_http):
        raise ValueError(
            "HTTP разрешён только для явно настроенного локального vLLM. Для остальных адресов используйте HTTPS."
        )
    return base


def headers():
    token = os.getenv("LLM_API_KEY") or os.getenv("QWEN_TOKEN")
    result = {"Content-Type": "application/json"}
    if token:
        result["Authorization"] = "Bearer " + token
    return result


def models():
    response = httpx.get(
        endpoint() + "/models", headers=headers(), timeout=12, trust_env=False
    )
    return [item["id"] for item in response.raise_for_status().json()["data"]]


def preflight():
    from . import qwen

    ids = models()
    if qwen.MODEL not in ids:
        raise ValueError(
            "LLM_MODEL не совпадает с /v1/models. Доступны " + ", ".join(ids)
        )
    sample = dict(
        id="probe",
        role="unknown",
        text="Техническая проверка соединения.",
        context_only=False,
    )
    raw = qwen.payload([sample], [])
    if len(raw) > qwen.budget():
        raise ValueError("Увеличьте context или уменьшите reserve")
    result, _ = qwen.transport(raw)
    if not isinstance(result, dict) or not all(
        isinstance(result.get(k), list) for k in ("events", "issues")
    ):
        raise ValueError("Нет ожидаемых массивов events и issues")
    print("vLLM OK ·", qwen.MODEL, "· JSON events + issues")


if __name__ == "__main__":
    import sys

    try:
        if sys.argv[1] == "models":
            print("\n".join(models()))
        else:
            preflight()
    except httpx.HTTPStatusError as err:
        code = err.response.status_code
        raise SystemExit(
            f"vLLM HTTP {code}. "
            + (
                {
                    401: "Проверьте LLM_API_KEY",
                    403: "Проверьте права ключа",
                    404: "Проверьте путь /v1 и LLM_MODEL",
                    400: "Проверьте JSON Schema, chat template и размер контекста",
                }
            ).get(code, "Проверьте журнал vLLM")
        )
    except httpx.HTTPError as err:
        raise SystemExit(
            "Соединение с vLLM: "
            + type(err).__name__
            + ". Проверьте адрес, порт, TLS и тайм-аут."
        )
    except (PermissionError, ValueError) as err:
        raise SystemExit(str(err))
    except Exception as err:
        raise SystemExit("Ошибка ответа vLLM: " + type(err).__name__)

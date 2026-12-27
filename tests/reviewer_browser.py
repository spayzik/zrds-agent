"""Private, temporary loopback API with one reviewer and one empty area."""

import hashlib
import json
import os
import secrets
import socket
import threading
import time
import uuid
from pathlib import Path

import uvicorn
from playwright.sync_api import expect, sync_playwright

from app import ingest, worker
from app.api import app
from app.db import cutoff

s = uuid.uuid4().hex
ingest.directory("fixture", s)
sid = worker.drain(s, cutoff())
tokens = [secrets.token_urlsafe(36), secrets.token_urlsafe(36)]
os.environ["ZRDS_USERS"] = json.dumps(
    {
        hashlib.sha256(token.encode()).hexdigest(): dict(
            name="Контроль",
            scope=s if i == 0 else s + "other",
            rights=["review", "export", "view"],
        )
        for i, token in enumerate(tokens)
    }
)
sock = socket.socket()
sock.bind(("127.0.0.1", 0))
base = "http://127.0.0.1:" + str(sock.getsockname()[1])
server = uvicorn.Server(uvicorn.Config(app, access_log=False, log_level="error"))
thread = threading.Thread(target=server.run, kwargs=dict(sockets=[sock]), daemon=True)
thread.start()
for _ in range(100):
    if server.started:
        break
    time.sleep(0.05)
out = Path("artifacts")
out.mkdir(exist_ok=True)
try:
    with sync_playwright() as pw:
        b = pw.chromium.launch(
            executable_path="/usr/bin/chromium", args=["--no-sandbox"]
        )
        page = b.new_page(
            viewport=dict(width=1440, height=1000),
            extra_http_headers={"Authorization": "Bearer " + tokens[0]},
        )
        page.set_default_timeout(6000)
        page.goto(base + "/review")
        expect(page.locator("tbody tr")).to_have_count(10)
        page.locator("tbody [data-q].name").first.click()
        page.locator(".review input[name=value]").fill("Проверено в браузере")
        page.locator(".review input[name=reason]").fill("Сверено по исходному письму")
        page.locator(".drawer").evaluate("(el)=>el.scrollTo(0,el.scrollHeight)")
        page.screenshot(path=out / "review.png")
        page.locator(".review button").click()
        page.wait_for_url("**/review?snapshot=*")
        expect(page.locator("tbody tr")).to_have_count(10)
        page.locator("tbody [data-q].name").first.click()
        expect(page.locator(".drawer")).to_contain_text("Проверено в браузере")
        page.keyboard.press("Escape")
        page.locator("#snapshot").select_option(value=sid)
        page.locator('nav [data-v="4"]').click()
        expect(page.locator(".list")).not_to_contain_text("Сверено по исходному письму")
        other = b.new_page(extra_http_headers={"Authorization": "Bearer " + tokens[1]})
        resp = other.goto(base + "/api/" + sid + "/registry")
        assert resp.status == 404
        b.close()
    print("FR-20 UI, correction, historical snapshot, direct URL: PASS")
finally:
    server.should_exit = True
    thread.join(5)

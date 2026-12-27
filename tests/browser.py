import os
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

base = os.getenv("BASE", "http://127.0.0.1:7310")
out = Path("artifacts")
out.mkdir(exist_ok=True)
with sync_playwright() as pw:
    b = pw.chromium.launch(executable_path="/usr/bin/chromium", args=["--no-sandbox"])
    errors = []
    for width, zoom in [(1440, 1), (1366, 1), (1024, 1), (390, 1), (1440, 1.25)]:
        p = b.new_page(
            viewport=dict(
                width=int(width / zoom),
                height=int((1100 if width > 800 else 844) / zoom),
            ),
            device_scale_factor=zoom,
        )
        p.on("pageerror", lambda e: errors.append(str(e)))
        p.set_default_timeout(5000)
        p.goto(base)
        p.wait_for_timeout(450)
        print(width, zoom, errors, p.locator("body").inner_text()[:100], flush=True)

        def shot(name):
            p.screenshot(path=out / (name + ".png"))

        shot("registry-" + str(width) + "-" + str(zoom))
        expect(p.locator("tbody tr")).to_have_count(10)
        assert p.evaluate("document.documentElement.scrollWidth<=innerWidth")
        assert p.locator(".metric strong").all_text_contents() == [
            "6",
            "10",
            "4",
            "1",
            "3",
            "1",
        ]
        p.locator("tbody tr").nth(1).locator("button.name[data-q]").press("Enter")
        expect(p.locator(".drawer")).to_contain_text("Нет расчёта по позициям")
        if width == 1440:
            shot("request")
        p.locator(".drawer summary").first.click()
        p.locator(".drawer [data-source]").first.click()
        expect(p.locator(".dhead")).to_contain_text("Первоисточник")
        expect(p.locator(".drawer")).to_contain_text("Поясните стоимость")
        p.keyboard.press("Escape")
        if width != 1440 or zoom != 1:
            p.close()
            continue
        p.locator("tbody [data-z]").first.click()
        expect(p.locator(".drawer")).to_contain_text("Всего запросов · 2")
        p.keyboard.press("Escape")
        p.locator("#input").fill("остатк")
        expect(p.locator("tbody tr")).to_have_count(1)
        p.locator("#input").fill("xyz987")
        expect(p.locator(".empty")).to_be_visible()
        p.locator("[data-a=reset]").first.click()
        expect(p.locator("tbody tr")).to_have_count(10)
        p.locator("[data-f=status]").select_option(label="Ожидает ответа")
        expect(p.locator("tbody tr")).to_have_count(2)
        for mode in ["some", "all"]:
            p.locator("[data-a=" + mode + "]").click()
            with p.expect_download() as file:
                p.locator(".drawer a").click()
            file.value.save_as(out / file.value.suggested_filename)
            p.keyboard.press("Escape")
        p.locator("[data-a=reset]").first.click()
        expect(p.locator("tbody tr")).to_have_count(10)
        p.locator('nav [data-v="2"]').click()
        expect(p.locator(".series")).to_be_visible()
        shot("analytics")
        p.locator(".bar").first.click()
        expect(p.locator("tbody tr")).to_have_count(2)
        p.locator('nav [data-v="3"]').click()
        expect(p.locator(".sheet")).to_contain_text("Требуют ответа · 4")
        shot("report")
        p.locator('nav [data-v="4"]').click()
        expect(p.locator(".list")).to_contain_text("Защищён паролем")
        shot("journal")
        p.close()
    assert not errors, errors

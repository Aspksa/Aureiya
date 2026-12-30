"""Optional actual Chromium UI test (no real network or credentials)."""
import os
from pathlib import Path
import tempfile
import threading
from playwright.sync_api import sync_playwright, expect
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from server import create_server

def main():
    calls=[]
    def mock(key,model,messages):
        calls.append(messages)
        return "Проверка: ответ от выбранной личности."
    with tempfile.TemporaryDirectory() as tmp:
        server=create_server(Path(tmp)/"demo.sqlite3",provider=mock)
        thread=threading.Thread(target=server.serve_forever)
        thread.start()
        try:
            url=f"http://127.0.0.1:{server.server_port}/"
            with sync_playwright() as pw:
                options={"headless":True,"args":["--no-sandbox","--disable-dev-shm-usage"]}
                if os.environ.get("CHROMIUM_EXECUTABLE"): options["executable_path"]=os.environ["CHROMIUM_EXECUTABLE"]
                browser=pw.chromium.launch(**options)
                page=browser.new_page(viewport={"width":1440,"height":920})
                errors=[]
                page.on("pageerror",lambda exc:errors.append(str(exc)))
                page.goto(url)
                expect(page.locator("#footer-status")).to_have_text("Хранение на этом компьютере")
                expect(page.locator("#role-name")).to_have_text("Аурэйя")
                if os.environ.get("AUREIYA_SCREENSHOT"):page.screenshot(path=os.environ["AUREIYA_SCREENSHOT"])
                page.locator("#settings").click()
                page.locator("#modal input[type=text]").fill("demo/free")
                page.locator("#modal input[type=password]").fill("synthetic-key")
                page.locator("#modal button[type=submit]").click()
                expect(page.locator("#model-indicator")).to_have_text("demo/free")
                page.locator(".core[data-agent=elder]").click()
                expect(page.locator("#role-name")).to_have_text("Сэйра")
                page.locator("#message").fill("Проверь документ")
                page.locator("#send").click()
                expect(page.locator("#modal-title")).to_have_text("Подтверждение отправки")
                assert not calls
                page.get_by_role("button",name="Подтвердить",exact=True).click()
                expect(page.locator("#messages")).to_contain_text("Проверка: ответ от выбранной личности.")
                assert len(calls)==1
                page.locator("[data-tab=memory]").click()
                expect(page.locator("#memory-panel")).to_contain_text("Проверь документ")
                page.get_by_role("button",name="Извлечь урок",exact=True).click()
                page.locator("#modal textarea").fill("Сверять исходные данные")
                page.locator("#modal button[type=submit]").click()
                expect(page.locator("#modal")).not_to_be_visible()
                page.locator("[data-tab=growth]").click()
                expect(page.locator("#growth-panel")).to_contain_text("Сверять исходные данные")
                page.get_by_role("button",name="Поделиться",exact=True).click()
                page.get_by_text("Мию",exact=True).last.click()
                page.locator("#modal button[type=submit]").click()
                expect(page.locator("#modal")).not_to_be_visible()
                page.locator(".core[data-agent=younger]").click()
                expect(page.locator("#role-name")).to_have_text("Мию")
                page.locator("[data-tab=memory]").click()
                expect(page.locator("#memory-panel")).to_contain_text("Сверять исходные данные")
                expect(page.locator("#memory-panel")).not_to_contain_text("Проверь документ")
                page.locator("[data-tab=tools]").click()
                page.get_by_role("button",name="+ Новое",exact=True).click()
                page.locator("#modal input[type=text]").fill("Изучить источники")
                page.locator("#modal button[type=submit]").click()
                expect(page.locator("#tools-panel")).to_contain_text("Изучить источники")
                page.get_by_role("button",name="Выполнено",exact=True).click()
                expect(page.locator("#tools-panel")).to_contain_text("Выполнено")
                page.locator(".core[data-agent=empress]").click()
                expect(page.locator("#role-name")).to_have_text("Аурэйя")
                page.locator("#message").fill("Сравните решения")
                page.locator("#council").check()
                page.locator("#send").click()
                expect(page.locator("#modal-title")).to_have_text("Состав совета")
                page.locator("#modal button[type=submit]").click()
                expect(page.locator("#modal-title")).to_have_text("Подтверждение отправки")
                assert len(calls)==1
                page.get_by_role("button",name="Подтвердить",exact=True).click()
                expect(page.locator("#messages")).to_contain_text("Доклады сестёр")
                assert len(calls)==4
                page.locator("#messages summary").click()
                expect(page.locator("#messages")).to_contain_text("Сэйра · доклад")
                expect(page.locator("#messages")).to_contain_text("Мию · доклад")
                for width in (1024,1440,1920):
                    page.set_viewport_size({"width":width,"height":900})
                    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth"),width
                page.reload()
                expect(page.locator("#messages")).to_contain_text("Сравните решения")
                assert not errors,errors
                browser.close()
        finally:
            server.shutdown()
            server.server_close()
            thread.join()
    print("Chromium: role switch, config, exact preview, real local chat, learning/share, tasks, council, reload and three widths passed")

if __name__=="__main__":
    main()

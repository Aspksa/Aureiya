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
    calls=[];models=[];catalog_fail=[False]
    def mock(key,model,messages):
        calls.append(messages);models.append(model)
        return "Проверка: ответ от выбранной личности."
    with tempfile.TemporaryDirectory() as tmp:
        def catalog(key):
            if catalog_fail[0]:raise ValueError("HTTP 503")
            return {"data":[
                {"id":"demo/free","metadata":{"type":"LLM","prompt_tokens_cost":0,"generated_tokens_cost":0,"is_billable":False}},
                {"id":"demo/paid","metadata":{"type":"LLM","prompt_tokens_cost":1,"generated_tokens_cost":2,"is_billable":True}},
                {"id":"demo/embedding","metadata":{"type":"Embedding","prompt_tokens_cost":0,"generated_tokens_cost":0,"is_billable":False}},
            ]}
        server=create_server(Path(tmp)/"demo.sqlite3",provider=mock,catalog_provider=catalog)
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
                expect(page.locator(".catalog-list option[value='demo/free']")).to_have_count(1)
                expect(page.locator(".catalog-list option[value='demo/paid']")).to_have_count(0)
                page.get_by_text("Только бесплатные и Preview по тарифу",exact=True).click()
                expect(page.locator(".catalog-list option[value='demo/paid']")).to_have_count(1)
                expect(page.locator(".catalog-list option[value='demo/embedding']")).to_be_disabled()
                page.locator(".catalog-list").select_option("demo/paid")
                page.locator("#modal button[type=submit]").click()
                expect(page.locator("#modal")).to_be_visible()
                expect(page.locator("#modal")).to_contain_text("явно разреши")
                page.get_by_text("Только бесплатные и Preview по тарифу",exact=True).click()
                page.locator(".catalog-list").select_option("demo/free")
                page.locator("#modal input[type=password]").fill("synthetic-key")
                page.get_by_role("button",name="Загрузить модели",exact=True).click()
                expect(page.locator(".catalog-list option[value='demo/free']")).to_have_count(1)
                expect(page.locator("#modal input[type=password]")).to_have_value("")
                page.locator("#modal button[type=submit]").click()
                expect(page.locator("#model-indicator")).to_have_text("demo/free · Бесплатно")
                assert not calls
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
                # Regression: public Preview is selectable even if API catalog fails.
                catalog_fail[0]=True
                page.locator("#settings").click()
                expect(page.locator("#modal")).to_contain_text("Preview по тарифу: 1")
                page.locator(".catalog-list").select_option("GigaChat/GigaChat-4-708B-A41")
                expect(page.locator("#modal")).to_contain_text("Текущий доступ и цена по API не подтверждены")
                page.locator("#modal button[type=submit]").click()
                expect(page.locator("#modal")).to_contain_text("Подтверди актуальный тариф 0 ₽")
                page.get_by_text("Проверил в Cloud.ru: входные и выходные токены GigaChat Preview стоят 0 ₽",exact=True).click()
                page.locator("#modal button[type=submit]").click()
                expect(page.locator("#model-indicator")).to_have_text("GigaChat/GigaChat-4-708B-A41 · Preview")
                page.locator("#council").uncheck()
                page.locator("#message").fill("Проверь Preview")
                page.locator("#send").click()
                expect(page.locator("#modal-title")).to_have_text("Подтверждение отправки")
                expect(page.locator("#modal")).to_contain_text("подтверждение владельца")
                assert len(calls)==4
                page.get_by_role("button",name="Подтвердить",exact=True).click()
                expect(page.locator("#status")).to_contain_text("Ответ сохранён локально")
                assert len(calls)==5 and models[-1]=="GigaChat/GigaChat-4-708B-A41"
                assert not errors,errors
                browser.close()
        finally:
            server.shutdown()
            server.server_close()
            thread.join()
    print("Chromium: role switch, config, exact preview, real local chat, learning/share, tasks, council, reload and three widths passed")

if __name__=="__main__":
    main()

"""Optional actual Chromium UI test (no real network or credentials)."""
import os
from pathlib import Path
import tempfile
import threading
import time
import re
from datetime import datetime,timezone,timedelta
from playwright.sync_api import sync_playwright, expect
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from server import create_server

def main():
    calls=[];models=[];catalog_fail=[False]
    def mock(key,model,messages,on_text):
        calls.append(messages);models.append(model)
        on_text("Проверка:")
        time.sleep(2.6 if len(calls)==6 else 1.2 if len(calls)==1 else .25)
        on_text(" ответ от выбранной личности.")
        return "Проверка: ответ от выбранной личности."
    with tempfile.TemporaryDirectory() as tmp:
        def catalog(key):
            if catalog_fail[0]:raise ValueError("HTTP 503")
            return {"data":[
                {"id":"demo/free","metadata":{"type":"LLM","prompt_tokens_cost":0,"generated_tokens_cost":0,"is_billable":False}},
                {"id":"demo/paid","metadata":{"type":"LLM","prompt_tokens_cost":1,"generated_tokens_cost":2,"is_billable":True}},
                {"id":"demo/embedding","metadata":{"type":"Embedding","prompt_tokens_cost":0,"generated_tokens_cost":0,"is_billable":False}},
            ]}
        server=create_server(Path(tmp)/"demo.sqlite3",stream_provider=mock,catalog_provider=catalog)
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
                expect(page.locator("[data-model-id='demo/free']")).to_have_count(1)
                expect(page.locator("[data-model-id='demo/paid']")).to_have_count(1)
                expect(page.locator("#modal")).to_contain_text("API вернул: 3")
                page.locator("[data-catalog-filter='free']").click()
                expect(page.locator("[data-model-id='demo/paid']")).to_have_count(0)
                page.locator("[data-catalog-filter='all']").click()
                expect(page.locator("[data-model-id='demo/paid']")).to_have_count(1)
                expect(page.locator("[data-model-id='demo/embedding']")).to_be_disabled()
                page.locator("[data-model-id='demo/paid']").click()
                page.locator("#modal button[type=submit]").click()
                expect(page.locator("#modal")).to_be_visible()
                expect(page.locator("#modal")).to_contain_text("явно разреши")
                page.locator("[data-model-id='demo/free']").click()
                page.locator("#modal input[type=password]").fill("synthetic-key")
                page.get_by_role("button",name="Загрузить модели",exact=True).click()
                expect(page.locator("[data-model-id='demo/free']")).to_have_count(1)
                expect(page.locator("#modal input[type=password]")).to_have_value("")
                page.locator("#modal button[type=submit]").click()
                expect(page.locator("#model-indicator")).to_have_text("demo/free · Бесплатно")
                assert not calls
                page.locator(".core[data-agent=elder]").click()
                expect(page.locator("#role-name")).to_have_text("Сэйра")
                page.locator("#message").fill("Проверь документ")
                assert not calls
                expect(page.locator("#send-note")).to_contain_text("Бесплатно по API")
                page.locator("#send").click()
                expect(page.locator("#modal")).not_to_be_visible()
                expect(page.locator(".live-content")).to_have_text("Проверка:")
                expect(page.locator(".tabs button[data-tab='memory']")).to_be_enabled()
                page.locator("[data-tab=memory]").click()
                page.locator("[data-tab=chat]").click()
                expect(page.locator("#status")).to_contain_text("Ответ сохранён локально")
                expect(page.locator("#messages")).to_contain_text("Проверка: ответ от выбранной личности.")
                assert len(calls)==1
                page.locator("[data-tab=memory]").click()
                expect(page.locator("#memory-panel")).to_contain_text("Проверь документ")
                page.locator(".memory-row").filter(has_text="Проверь документ").click()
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
                expect(page.locator("#council-options")).to_be_visible()
                page.locator("#council-elder").uncheck();page.locator("#council-younger").uncheck()
                expect(page.locator("#send")).to_be_disabled()
                page.locator("#council-elder").check();page.locator("#council-younger").check()
                expect(page.locator("#send-note")).to_contain_text("3 вызова")
                assert len(calls)==1
                page.locator("#send").click()
                expect(page.locator("#modal")).not_to_be_visible()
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
                page.locator("[data-model-id='GigaChat/GigaChat-4-708B-A41']").click()
                expect(page.locator("#modal")).to_contain_text("Текущие цена и доступ по ключу не подтверждены")
                page.locator("#modal button[type=submit]").click()
                expect(page.locator("#modal")).to_contain_text("Подтверди актуальный тариф 0 ₽")
                page.get_by_text("Проверил в Cloud.ru: входные и выходные токены GigaChat Preview стоят 0 ₽",exact=True).click()
                page.locator("#modal button[type=submit]").click()
                expect(page.locator("#model-indicator")).to_have_text("GigaChat/GigaChat-4-708B-A41 · Preview")
                page.locator("#council").uncheck()
                page.locator("#message").fill("Проверь Preview")
                expect(page.locator("#send-note")).to_contain_text("Preview по тарифу")
                assert len(calls)==4
                page.locator("#send").click()
                expect(page.locator("#modal")).not_to_be_visible()
                expect(page.locator("#status")).to_contain_text("Ответ сохранён локально")
                assert len(calls)==5 and models[-1]=="GigaChat/GigaChat-4-708B-A41"
                page.locator("#message").fill("Проверь восстановление потока")
                page.locator("#send").click()
                expect(page.locator("#modal")).not_to_be_visible()
                expect(page.locator(".live-content")).to_have_text("Проверка:")
                page.reload()
                expect(page.locator("#messages")).to_contain_text("Проверь восстановление потока")
                expect(page.locator("#status")).to_contain_text("Ответ сохранён локально")
                assert len(calls)==6
                # Paid selection intentionally authorized once in settings.
                catalog_fail[0]=False
                page.locator("#settings").click()
                expect(page.locator("#modal")).to_contain_text("API вернул: 3")
                expect(page.locator("[data-model-id='demo/paid']")).to_be_visible()
                page.locator("[data-model-id='demo/paid']").click()
                page.get_by_text("Разрешаю выбор платной или непроверенной модели",exact=True).click()
                page.locator("#modal button[type=submit]").click()
                expect(page.locator("#modal")).not_to_be_visible()
                expect(page.locator("#send-note")).to_contain_text("Платная модель")
                page.locator("#message").fill("Одна платная отправка (тестовый провайдер)")
                assert len(calls)==6
                page.locator("#send").click()
                expect(page.locator("#modal")).not_to_be_visible()
                expect(page.locator("#status")).to_contain_text("Ответ сохранён локально")
                assert len(calls)==7 and models[-1]=="demo/paid"
                # Deliberately selected memory is inspected before it is added;
                # the following send remains one-click even on a paid model.
                page.locator("#include-memory").check()
                expect(page.locator("#modal-title")).to_have_text("Контекст беседы")
                source=page.locator("#modal .card.check").filter(has_text="Проверь Preview").first
                expect(source).to_be_visible()
                source.locator("input").check()
                page.get_by_role("button",name="Применить",exact=True).click()
                expect(page.locator("#modal .context-exact")).to_contain_text("Проверь Preview")
                page.get_by_role("button",name="Добавить в контекст",exact=True).click()
                expect(page.locator("#modal")).not_to_be_visible()
                expect(page.locator("#send-note")).to_contain_text("Память: 1")
                page.locator("#message").fill("Проверь выбранную память")
                page.locator("#send").click()
                expect(page.locator("#modal")).not_to_be_visible()
                expect(page.locator("#status")).to_contain_text("Ответ сохранён локально")
                assert len(calls)==8
                assert any("Проверь Preview" in m.get("content","") for m in calls[-1])
                # The owner's personal maid is a fourth isolated personality.
                page.locator("[data-tab=tools]").click()
                expect(page.get_by_role("button",name="+ Поручить Аяри",exact=True)).to_be_visible()
                page.get_by_role("button",name="+ Поручить Аяри",exact=True).click()
                page.get_by_role("textbox",name="Название поручения",exact=True).fill("Подготовить ежедневный план")
                page.get_by_role("textbox",name="Описание задачи",exact=True).fill("Только для Аяри")
                today=datetime.now(timezone(timedelta(hours=10))).date().isoformat()
                page.locator("#modal input[type=datetime-local]").fill(today+"T23:59")
                page.locator("#modal button[type=submit]").click()
                expect(page.locator("#modal")).not_to_be_visible()
                expect(page.locator("#tools-panel")).to_contain_text("Подготовить ежедневный план")
                expect(page.locator("#tools-panel")).not_to_contain_text("Только для Аяри")
                page.locator(".personal-role[data-agent=attendant]").click()
                expect(page.locator("#role-name")).to_have_text("Аяри")
                expect(page.locator("#tools-panel")).to_contain_text("Календарь Аяри")
                expect(page.locator("#chat-panel")).not_to_be_visible()
                expect(page.locator(".tabs")).not_to_be_visible()
                expect(page.locator("#attendant-desk")).to_have_count(0)
                expect(page.locator(".attendant-day-cell")).not_to_have_count(7)
                day=page.locator(".attendant-day-cell[data-date='"+today+"']")
                day.click()
                task=page.locator(".attendant-agenda .attendant-task-row").filter(has_text="Подготовить ежедневный план")
                expect(task).to_contain_text("От Аурэйи")
                task.click()
                expect(page.locator("#modal")).to_contain_text("Только для Аяри")
                page.get_by_role("button",name="Выполнено",exact=True).click()
                expect(page.locator("#modal")).not_to_be_visible()
                expect(task).to_contain_text("Выполнено")
                # Private day task must not be visible to the other supervisors.
                page.get_by_role("button",name="+ Поручение",exact=True).click()
                page.get_by_role("textbox",name="Название поручения",exact=True).fill("Личное дело Аяри")
                page.get_by_role("textbox",name="Описание задачи",exact=True).fill("Личная заметка")
                page.locator("#modal button[type=submit]").click()
                expect(page.locator("#modal")).not_to_be_visible()
                page.get_by_role("button",name="Все",exact=True).click()
                expect(page.locator(".attendant-agenda")).to_contain_text("Личное дело Аяри")
                page.locator(".role-row[data-agent=elder]").click()
                expect(page.locator("#role-name")).to_have_text("Сэйра")
                page.locator("[data-tab=tools]").click()
                expect(page.locator("#tools-panel")).to_contain_text("Поручения Аяри")
                expect(page.locator("#tools-panel")).not_to_contain_text("Подготовить ежедневный план")
                expect(page.locator("#tools-panel")).not_to_contain_text("Личное дело Аяри")
                page.locator(".core[data-agent=empress]").click()
                expect(page.locator("#role-name")).to_have_text("Аурэйя")
                page.locator("[data-tab=tools]").click()
                expect(page.locator(".attendant-delegation .attendant-task-row")).to_contain_text("Выполнено")
                page.locator(".personal-role[data-agent=attendant]").click()
                expect(page.locator("#role-name")).to_have_text("Аяри")
                expect(page.locator(".tabs")).not_to_be_visible()
                expect(page.locator("#chat-panel")).not_to_be_visible()
                expect(page.locator("#memory-panel")).not_to_be_visible()
                # Official five-day production calendar (2027) and local date navigation.
                page.get_by_role("button",name="2027",exact=True).click()
                expect(page.locator(".attendant-year-card")).to_have_count(12)
                expect(page.locator(".attendant-production-stats")).to_contain_text("247")
                expect(page.locator(".attendant-production-stats")).to_contain_text("118")
                expect(page.locator(".attendant-production-stats")).to_contain_text("1972")
                page.locator(".attendant-year-card[data-month='2']").click()
                expect(page.locator(".attendant-day-cell[data-date='2027-02-20']")).to_have_class(re.compile("production-short"))
                page.locator(".attendant-day-cell[data-date='2027-02-20']").click()
                expect(page.locator(".attendant-agenda")).to_contain_text("Сокращённый рабочий день")
                expect(page.locator(".attendant-day-cell[data-date='2027-02-22']")).to_have_class(re.compile("production-transfer"))
                for width in (1024,1440,1920):
                    page.set_viewport_size({"width":width,"height":920})
                    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth"),width
                page.get_by_role("button",name="Неделя",exact=True).click()
                expect(page.locator(".attendant-day-cell")).to_have_count(7)
                assert len(calls)==8
                # Returning to the empress restores the standard chat workspace.
                page.locator(".role-row[data-agent=empress]").click()
                expect(page.locator(".tabs")).to_be_visible()
                expect(page.locator("#chat-panel")).to_be_visible()
                assert not errors,errors
                browser.close()
        finally:
            server.shutdown()
            server.server_close()
            thread.join()
    print("Chromium: role switch, config, exact preview, real local chat, learning/share, tasks, council, reload and three widths passed")

if __name__=="__main__":
    main()

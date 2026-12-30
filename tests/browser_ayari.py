"""Aureiya 0.8 calendar workflow: actual local HTTP + Chromium, no model calls."""
import os
import sys
import tempfile
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path
from playwright.sync_api import sync_playwright, expect
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from server import create_server


def main():
    called=[]
    def mock(*args):
        called.append(args)
        raise AssertionError("Calendar must not invoke a model")
    with tempfile.TemporaryDirectory() as tmp:
        server=create_server(Path(tmp)/"ayari.sqlite3",stream_provider=mock)
        thread=threading.Thread(target=server.serve_forever)
        thread.start()
        try:
            with sync_playwright() as pw:
                options={"headless":True,"args":["--no-sandbox","--disable-dev-shm-usage"]}
                if os.environ.get("CHROMIUM_EXECUTABLE"): options["executable_path"]=os.environ["CHROMIUM_EXECUTABLE"]
                browser=pw.chromium.launch(**options)
                page=browser.new_page(viewport={"width":1440,"height":920})
                errors=[]
                page.on("pageerror",lambda exc:errors.append(str(exc)))
                page.goto(f"http://127.0.0.1:{server.server_port}/")
                expect(page.locator("#footer-status")).to_have_text("Хранение на этом компьютере")
                page.locator(".personal-role[data-agent=attendant]").click()
                expect(page.locator(".attendant-month-grid")).to_be_visible()
                expect(page.get_by_role("tablist",name="Кабинет Аяри")).to_be_visible()
                expect(page.get_by_role("tab",name="Календарь",exact=True)).to_have_attribute("aria-selected","true")
                expect(page.locator(".attendant-planner")).to_have_count(0)
                expect(page.locator("#chat-panel")).not_to_be_visible()
                # Explicit all-day selection and checklist; no guessed time.
                page.get_by_role("button",name="+ На этот день",exact=True).click()
                page.locator("#modal input[type=text]").first.fill("Дело на весь день")
                page.locator("#modal").get_by_text("На весь день (без точного времени)",exact=True).click()
                page.locator(".attendant-task-options summary").click()
                page.locator("#modal").get_by_label("Категория",exact=True).select_option("work")
                page.get_by_role("button",name="+ Подзадача",exact=True).click()
                page.get_by_placeholder("Подзадача").fill("Проверить описание")
                page.locator("#modal").get_by_label("Ссылки",exact=False).fill("Справка | https://example.com/")
                page.locator("#modal button[type=submit]").click()
                expect(page.locator("#modal")).not_to_be_visible()
                task=page.locator(".attendant-agenda .attendant-task-row").filter(has_text="Дело на весь день")
                expect(task).to_contain_text("весь день")
                task.click()
                expect(page.locator("#modal")).to_contain_text("Проверить описание")
                page.locator(".attendant-check-item input[type=checkbox]").check()
                expect(page.locator(".attendant-check-item input[type=checkbox]")).to_be_checked()
                expect(page.locator("#modal a")).to_have_attribute("href","https://example.com/")
                page.locator("#modal-close").click()
                page.locator(".attendant-view-mode").filter(has_text="День").click()
                expect(page.locator(".attendant-hour-slot")).to_have_count(24)
                expect(page.locator(".attendant-all-day")).to_contain_text("Дело на весь день")
                # Timed task, duration, and real drag to another hour.
                tomorrow=(datetime.now(timezone(timedelta(hours=10))).date()+timedelta(days=1)).isoformat()
                page.get_by_role("button",name="+ Поручение",exact=True).click()
                page.locator("#modal input[type=text]").first.fill("Встреча в расписании")
                page.locator("#modal input[type=datetime-local]").fill(tomorrow+"T10:00")
                page.locator(".attendant-task-options summary").click()
                page.locator("#modal").get_by_label("Длительность, мин",exact=False).fill("30")
                page.locator("#modal button[type=submit]").click()
                expect(page.locator("#modal")).not_to_be_visible()
                source=page.locator(".attendant-hour-slot[data-hour='10:00'] .attendant-time-task").filter(has_text="Встреча")
                target=page.locator(".attendant-hour-slot[data-hour='11:00']")
                expect(source).to_be_visible()
                source.drag_to(target)
                expect(page.locator(".attendant-hour-slot[data-hour='11:00']")).to_contain_text("Встреча")
                if os.environ.get("AUREIYA_AYARI_SCREENSHOTS"):
                    page.evaluate("window.scrollTo(0,0)")
                    page.screenshot(path=os.environ["AUREIYA_AYARI_SCREENSHOTS"]+"-day.png")
                    page.locator(".attendant-view-mode").filter(has_text="Месяц").click()
                    expect(page.locator(".attendant-month-grid")).to_be_visible()
                    page.evaluate("window.scrollTo(0,0)")
                    page.screenshot(path=os.environ["AUREIYA_AYARI_SCREENSHOTS"]+"-month.png")
                    page.locator(".attendant-view-mode").filter(has_text="День").click()
                    expect(page.locator(".attendant-hours")).to_be_visible()
                # Explicit, source-verified correction from actual changed start time.
                page.locator(".attendant-agenda .attendant-task-row").filter(has_text="Встреча").click()
                page.locator(".attendant-task-more summary").click()
                page.get_by_role("button",name="Перенести",exact=True).click()
                page.locator("#modal input[type=time]").fill("12:00")
                page.locator("#modal").get_by_text("Учесть эту поправку в будущих предложениях времени",exact=True).click()
                page.locator("#modal button[type=submit]").click()
                expect(page.locator("#modal")).not_to_be_visible()
                expect(page.locator("#status")).to_contain_text("Поправка учтена")
                expect(page.locator(".attendant-hour-slot[data-hour='12:00']")).to_contain_text("Встреча")
                # Deterministic local planning is calculated automatically when expanded.
                page.get_by_role("tab",name="Планирование",exact=True).click()
                expect(page.get_by_role("tab",name="Планирование",exact=True)).to_have_attribute("aria-selected","true")
                expect(page.locator(".attendant-calendar")).to_have_count(0)
                expect(page.get_by_label("Дата планирования",exact=True)).to_have_value(tomorrow)
                expect(page.locator(".attendant-planner-result")).to_contain_text("Встреча")
                page.get_by_role("button",name="Поправки",exact=True).click()
                expect(page.locator(".attendant-planner-result")).to_contain_text("11:00 → 12:00")
                page.get_by_role("button",name="Неделя",exact=True).last.click()
                expect(page.locator(".attendant-workload-row")).to_have_count(7)
                # History after completion in a dedicated full-width workspace.
                page.get_by_role("tab",name="Дела",exact=True).click()
                expect(page.locator(".ayari-task-workspace")).to_be_visible()
                expect(page.locator(".attendant-month-grid")).to_have_count(0)
                page.locator(".attendant-agenda .attendant-task-row").filter(has_text="Встреча").click()
                page.get_by_role("button",name="Выполнено",exact=True).click()
                expect(page.locator("#modal")).not_to_be_visible()
                page.get_by_role("button",name="История",exact=True).click()
                expect(page.locator(".attendant-agenda")).to_contain_text("Встреча в расписании")
                # Reminder due on a previous timestamp, explicit acknowledgement.
                yesterday=(datetime.now(timezone(timedelta(hours=10))).date()-timedelta(days=1)).isoformat()
                page.get_by_role("button",name="+ Поручение",exact=True).click()
                page.locator("#modal input[type=text]").first.fill("Проверка напоминания")
                page.locator("#modal input[type=datetime-local]").fill(yesterday+"T23:00")
                page.locator(".attendant-task-options summary").click()
                page.locator("#modal").get_by_label("Напоминания за N минут",exact=False).fill("0")
                page.locator("#modal button[type=submit]").click()
                expect(page.locator("#modal")).not_to_be_visible()
                expect(page.locator("#attendant-reminders")).to_contain_text("Проверка напоминания")
                page.get_by_role("button",name="Прочитано",exact=True).click()
                expect(page.locator("#attendant-reminders")).not_to_be_visible()
                # Backup remains local.
                page.get_by_role("tab",name="Документы",exact=True).click()
                expect(page.locator(".attendant-documents")).to_be_visible()
                expect(page.locator(".attendant-agenda")).to_have_count(0)
                page.get_by_role("button",name="Резервная копия",exact=True).click()
                page.get_by_role("button",name="Подтвердить",exact=True).click()
                expect(page.locator("#status")).to_contain_text("Копия создана")
                # Keyboard navigation to the first workspace tab; calendar mode/date preserved.
                page.get_by_role("tab",name="Документы",exact=True).focus()
                page.keyboard.press("Home")
                expect(page.get_by_role("tab",name="Календарь",exact=True)).to_have_attribute("aria-selected","true")
                expect(page.locator(".attendant-hours")).to_be_visible()
                page.get_by_role("button",name="+ На этот день",exact=True).click()
                page.locator("#modal input[type=text]").first.fill("Повторяющееся поручение")
                page.locator("#modal").get_by_text("На весь день (без точного времени)",exact=True).click()
                page.locator(".attendant-task-options summary").click()
                page.locator("#modal").get_by_label("Повторение",exact=True).select_option("daily")
                # The selected date is yesterday after reminder creation; retain today in series.
                page.locator("#modal").get_by_label("Повторять до (включительно)",exact=False).fill(datetime.now(timezone(timedelta(hours=10))).date().isoformat())
                page.locator("#modal button[type=submit]").click()
                expect(page.locator("#modal")).not_to_be_visible()
                expect(page.locator(".attendant-agenda")).to_contain_text("Повторяющееся поручение")
                page.get_by_role("button",name="Следующий день",exact=True).click()
                expect(page.locator(".attendant-agenda")).to_contain_text("Повторяющееся поручение")
                assert not errors,errors
                assert not called,"unexpected model call"
                for width in (390,1024,1440,1920):
                    page.set_viewport_size({"width":width,"height":920})
                    for tab in ("Календарь","Дела","Планирование","Документы"):
                        locator=page.get_by_role("tab",name=tab,exact=True)
                        locator.click()
                        expect(locator).to_have_attribute("aria-selected","true")
                        expect(page.get_by_role("tabpanel")).to_be_visible()
                        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth"),(width,tab)
                page.locator(".role-row[data-agent=empress]").click()
                expect(page.locator("#role-name")).to_have_text("Аурэйя")
                expect(page.locator(".tabs")).to_be_visible()
                assert not page.locator("body").evaluate("el=>el.classList.contains('attendant-mode')")
                assert not errors,errors
                assert not called
                browser.close()
        finally:
            server.shutdown();thread.join();server.server_close()
    print("Ayari 0.9 UI: tabs, keyboard, all-day, checklist, links, timed drag, planner, history, reminders, local backup passed")

if __name__=="__main__":
    main()

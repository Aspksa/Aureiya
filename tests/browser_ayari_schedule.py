"""Browser integration for the local personal schedule; no model/network calls."""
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
        raise AssertionError("Personal schedule must not call a model")
    with tempfile.TemporaryDirectory() as tmp:
        server=create_server(Path(tmp)/"schedule.sqlite3",stream_provider=mock)
        thread=threading.Thread(target=server.serve_forever)
        thread.start()
        try:
            with sync_playwright() as pw:
                options={"headless":True,"args":["--no-sandbox","--disable-dev-shm-usage"]}
                if os.environ.get("CHROMIUM_EXECUTABLE"): options["executable_path"]=os.environ["CHROMIUM_EXECUTABLE"]
                browser=pw.chromium.launch(**options)
                page=browser.new_page(viewport={"width":1440,"height":920},reduced_motion="reduce")
                errors=[]
                page.on("pageerror",lambda exc:errors.append(str(exc)))
                page.goto(f"http://127.0.0.1:{server.server_port}/")
                expect(page.locator("#footer-status")).to_have_text("Хранение на этом компьютере")
                page.locator(".personal-role[data-agent=attendant]").click()
                expect(page.locator(".attendant-month-grid")).to_be_visible()
                page.get_by_role("button",name="График и нагрузка",exact=True).click()
                expect(page.locator(".ayari-schedule-weekly")).to_contain_text("пока не задан")
                page.locator(".ayari-schedule-editor summary").click()
                monday=page.locator(".ayari-week-edit-row").filter(has_text="Понедельник")
                monday.get_by_role("button",name="+ Интервал",exact=True).click()
                monday.get_by_label("Понедельник · Начало",exact=True).fill("09:00")
                monday.get_by_label("Понедельник · Конец",exact=True).fill("17:00")
                tuesday=page.locator(".ayari-week-edit-row").filter(has_text="Вторник")
                tuesday.get_by_role("button",name="+ Интервал",exact=True).click()
                tuesday.get_by_label("Вторник · Начало",exact=True).fill("22:00")
                tuesday.get_by_label("Вторник · Конец",exact=True).fill("06:00")
                page.get_by_role("button",name="Сохранить неделю",exact=True).click()
                expect(page.locator(".ayari-week-overview")).to_contain_text("22:00–24:00")
                expect(page.locator(".ayari-week-overview")).to_contain_text("00:00–06:00")
                # One-off night shift is atomic and visibly previews next day.
                page.get_by_label("Дата исключения",exact=True).fill("2027-01-07")
                expect(page.locator(".ayari-schedule-effective")).to_contain_text("Выходной")
                date_card=page.locator(".ayari-schedule-card").filter(has=page.get_by_role("heading",name="Конкретная дата",exact=True))
                date_card.get_by_role("button",name="+ Интервал",exact=True).click()
                date_card.get_by_label("Исключение · Начало",exact=True).fill("22:00")
                date_card.get_by_label("Исключение · Конец",exact=True).fill("06:00")
                expect(page.locator(".ayari-schedule-night-preview")).to_contain_text("00:00–06:00")
                page.get_by_text("При ночной смене явно изменить и",exact=False).click()
                page.get_by_role("button",name="Сохранить исключение",exact=True).click()
                expect(page.locator(".ayari-schedule-notice")).to_contain_text("Ночная смена сохранена")
                page.get_by_label("Дата исключения",exact=True).fill("2027-01-08")
                expect(page.locator(".ayari-schedule-effective")).to_contain_text("00:00–06:00")
                # Explicit absence overrides work capacity.
                page.get_by_label("Первый день отсутствия",exact=True).fill("2027-01-09")
                page.get_by_label("Последний день отсутствия",exact=True).fill("2027-01-10")
                page.get_by_label("Вид отсутствия",exact=True).select_option("vacation")
                page.get_by_role("button",name="Добавить отсутствие",exact=True).click()
                expect(page.locator(".ayari-schedule-leave")).to_contain_text("Отпуск")
                page.get_by_role("tab",name="Нагрузка",exact=True).click()
                expect(page.locator(".ayari-heat-cell")).to_have_count(365)
                page.locator("[data-heat-date='2027-01-09']").click()
                expect(page.locator(".ayari-heat-detail")).to_contain_text("Отпуск")
                expect(page.locator(".ayari-heat-detail")).to_contain_text("0 ч")
                # Add a real interval outside the defined night shift.
                page.locator("[data-heat-date='2027-01-07']").click()
                page.get_by_role("button",name="Открыть дату",exact=True).click()
                expect(page.locator("#modal")).not_to_be_visible()
                page.get_by_role("button",name="+ Поручение",exact=True).click()
                page.locator("#modal input[type=text]").first.fill("Дело вне рабочего графика")
                page.locator("#modal input[type=datetime-local]").fill("2027-01-07T12:00")
                page.locator(".attendant-task-options summary").click()
                page.locator("#modal").get_by_label("Длительность, мин",exact=False).fill("60")
                page.locator("#modal button[type=submit]").click()
                expect(page.locator("#modal")).not_to_be_visible()
                page.get_by_role("button",name="График и нагрузка",exact=True).click()
                page.get_by_role("tab",name="Нагрузка",exact=True).click()
                expect(page.locator("[data-heat-date='2027-01-07']")).to_have_class("ayari-heat-cell overload selected")
                page.locator("[data-heat-date='2027-01-07']").click()
                expect(page.locator(".ayari-heat-detail")).to_contain_text("Вне графика")
                expect(page.locator(".ayari-heat-detail")).to_contain_text("1 ч")
                if os.environ.get("AUREIYA_SCHEDULE_SCREENSHOT"):page.screenshot(path=os.environ["AUREIYA_SCHEDULE_SCREENSHOT"])
                # Upcoming list reads actual saved tasks and explicit range.
                page.get_by_role("tab",name="Ближайшие дела",exact=True).click()
                page.get_by_label("Начало списка ближайших дел",exact=True).fill("2027-01-06")
                expect(page.locator(".ayari-upcoming-row")).to_contain_text("Дело вне рабочего графика")
                page.get_by_role("button",name="14 дней",exact=True).click()
                expect(page.locator(".ayari-upcoming-row")).to_contain_text("Дело вне рабочего графика")
                page.get_by_label("Календарь ближайших дел",exact=True).select_option("family")
                expect(page.locator(".ayari-schedule-main")).to_contain_text("Нет поручений")
                page.get_by_label("Календарь ближайших дел",exact=True).select_option("all")
                expect(page.locator(".ayari-upcoming-row")).to_contain_text("Дело вне рабочего графика")
                page.locator("#modal-close").click()
                page.get_by_role("button",name="Светлая тема",exact=True).click()
                expect(page.locator("body")).to_have_attribute("data-ayari-theme","light")
                page.get_by_role("button",name="График и нагрузка",exact=True).click()
                page.get_by_role("tab",name="Нагрузка",exact=True).click()
                expect(page.locator(".ayari-heat-cell")).to_have_count(365)
                for width in (1024,1440,390):
                    page.set_viewport_size({"width":width,"height":920})
                    assert page.locator("#modal").evaluate("e => e.scrollWidth <= e.clientWidth+1"),width
                page.locator("#modal-close").click()
                assert not errors,errors
                assert not called,called
                for width in (1024,1440,1920,390):
                    page.set_viewport_size({"width":width,"height":920})
                    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth"),width
                browser.close()
        finally:
            server.shutdown();thread.join();server.server_close()
    print("Ayari personal schedule UI: weekly, overnight override, leave, heatmap overload, upcoming and group filters passed")

if __name__=="__main__":
    main()

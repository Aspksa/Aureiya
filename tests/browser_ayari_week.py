"""Actual local Chromium week grid/time-line tests with synthetic saved tasks."""
import os
import sys
import tempfile
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path

from playwright.sync_api import sync_playwright, expect
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from server import create_server
from worktools import WorkTools

LOCAL=timezone(timedelta(hours=10))


def main():
    called=[]
    def mock(*args):
        called.append(args)
        raise AssertionError("Calendar must not invoke a model")
    now=datetime.now(LOCAL)
    today=now.date()
    monday=today-timedelta(days=today.weekday())
    tuesday=monday+timedelta(days=1)
    sunday=monday-timedelta(days=1)
    def stamp(day,hour,minute=0):
        return datetime(day.year,day.month,day.day,hour,minute,tzinfo=LOCAL).isoformat()

    with tempfile.TemporaryDirectory() as tmp:
        path=Path(tmp)/"ayari.sqlite3"
        store=WorkTools(path)
        def add(title,**fields):
            return store.action("attendant","task_add",{"action":"task_add","title":title,**fields})
        first=add("Совещание",start_at=stamp(monday,9),duration_minutes=60,category="work")
        second=add("Пересекающееся дело",start_at=stamp(monday,9,30),duration_minutes=60,category="personal")
        point=add("Точный срок",due_at=stamp(monday,9,45),category="home")
        whole=add("На весь день",all_day_date=monday.isoformat(),category="study")
        before=add("С предыдущей недели",start_at=stamp(sunday,23,30),duration_minutes=60)
        overnight=add("Через полночь",start_at=stamp(monday,23,30),duration_minutes=60)
        server=create_server(path,stream_provider=mock)
        thread=threading.Thread(target=server.serve_forever)
        thread.start()
        try:
            with sync_playwright() as pw:
                options={"headless":True,"args":["--no-sandbox","--disable-dev-shm-usage"]}
                if os.environ.get("CHROMIUM_EXECUTABLE"):
                    options["executable_path"]=os.environ["CHROMIUM_EXECUTABLE"]
                browser=pw.chromium.launch(**options)
                try:
                    page=browser.new_page(viewport={"width":1440,"height":920},timezone_id="America/New_York")
                    errors=[];page.on("pageerror",lambda exc:errors.append(str(exc)))
                    page.goto(f"http://127.0.0.1:{server.server_port}/")
                    expect(page.locator("#footer-status")).to_have_text("Хранение на этом компьютере")
                    page.locator(".personal-role[data-agent=attendant]").click()
                    expect(page.locator(".attendant-month-grid")).to_be_visible()
                    page.locator(".attendant-view-mode").filter(has_text="Неделя").click()
                    week=page.locator(".ayari-week")
                    expect(week).to_be_visible()
                    expect(week.locator(".attendant-day-cell")).to_have_count(7)
                    expect(week.locator(".ayari-week-hour")).to_have_count(168)
                    expect(week.locator(".ayari-week-hour-label")).to_have_count(24)
                    expect(week.locator(".ayari-week-day").first).to_have_attribute("data-date",monday.isoformat())
                    def event(item,day=monday):
                        return week.locator(f".ayari-week-event-position[data-task-id='{item['id']}'][data-date='{day.isoformat()}']")
                    a,b,deadline=event(first),event(second),event(point)
                    expect(a).to_have_attribute("data-start-minute","540")
                    expect(a).to_have_attribute("data-end-minute","600")
                    expect(b).to_have_attribute("data-start-minute","570")
                    expect(b).to_have_attribute("data-end-minute","630")
                    assert a.get_attribute("data-lane")!=b.get_attribute("data-lane")
                    assert a.get_attribute("data-lanes")==b.get_attribute("data-lanes")
                    expect(deadline).to_have_class("ayari-week-event-position cat-home deadline group-personal")
                    expect(deadline).to_have_attribute("data-start-minute","585")
                    expect(deadline).to_have_attribute("data-end-minute","585")
                    expect(deadline.locator(".ayari-week-deadline-marker")).to_have_count(1)
                    expect(deadline.locator(".ayari-week-extent")).to_have_count(0)
                    assert abs(a.bounding_box()["height"]-54)<2
                    expect(week.locator(f".ayari-week-all-day-cell[data-date='{monday.isoformat()}']")).to_contain_text(whole["title"])
                    expect(event(before)).to_have_attribute("data-start-minute","0")
                    expect(event(before)).to_have_attribute("data-end-minute","30")
                    expect(event(overnight)).to_have_attribute("data-start-minute","1410")
                    expect(event(overnight)).to_have_attribute("data-end-minute","1440")
                    expect(event(overnight,tuesday)).to_have_attribute("data-start-minute","0")
                    expect(event(overnight,tuesday)).to_have_attribute("data-end-minute","30")
                    expect(week.locator(f".ayari-week-column[data-date='{today.isoformat()}'] .ayari-now-line")).to_have_count(1)
                    marker=week.locator(".ayari-now-clock").first.inner_text()
                    current=datetime.now(LOCAL)
                    previous=current-timedelta(minutes=1)
                    assert marker in {current.strftime("%H:%M"),previous.strftime("%H:%M")},marker
                    # Clicking an actual interval opens its corresponding task.
                    a.locator("button").click()
                    expect(page.locator("#modal-title")).to_have_text("Совещание")
                    page.locator("#modal-close").click()
                    # Roving keyboard focus reaches the next day/hour, no hidden guessed task.
                    current_hour=week.locator(f".ayari-week-hour-add[data-date='{monday.isoformat()}'][data-hour='8']")
                    current_hour.focus()
                    page.keyboard.press("ArrowRight")
                    page.keyboard.press("ArrowDown")
                    target=week.locator(f".ayari-week-hour-add[data-date='{tuesday.isoformat()}'][data-hour='9']")
                    expect(target).to_be_focused()
                    page.keyboard.press("Enter")
                    expect(page.locator("#modal input[type=date]").first).to_have_value(tuesday.isoformat())
                    expect(page.locator("#modal input[type=time]").first).to_have_value("09:00")
                    page.locator("#modal-close").click()
                    # Real drag target retains duration and changes the saved date/time.
                    source=event(first).locator("button")
                    drop=week.locator(f".ayari-week-hour[data-date='{tuesday.isoformat()}'][data-hour='10:00']")
                    source.drag_to(drop)
                    expect(event(first,tuesday)).to_have_attribute("data-start-minute","600")
                    expect(event(first,tuesday)).to_have_attribute("data-end-minute","660")
                    moved=next(x for x in WorkTools(path).state("attendant")["tasks"] if x["id"]==first["id"])
                    assert moved["duration_minutes"]==60
                    assert datetime.fromisoformat(moved["start_at"]).astimezone(LOCAL)==datetime.combine(tuesday,datetime.min.time(),LOCAL)+timedelta(hours=10)
                    # Current-time line follows actual UTC+10 only in the selected current day.
                    page.get_by_role("button",name="Сегодня",exact=True).click()
                    page.locator(".attendant-view-mode").filter(has_text="День").click()
                    expect(page.locator(".attendant-hour-slot")).to_have_count(24)
                    expect(page.locator(".attendant-hours .ayari-now-line")).to_have_count(1)
                    label=page.locator(".attendant-hours .ayari-now-clock").inner_text()
                    actual=datetime.now(LOCAL)
                    assert label in {actual.strftime("%H:%M"),(actual-timedelta(minutes=1)).strftime("%H:%M")}
                    page.get_by_role("button",name="Следующий день",exact=True).click()
                    expect(page.locator(".attendant-hours .ayari-now-line")).to_have_count(0)
                    assert not errors,errors
                    assert len(called)==0,called
                    if os.environ.get("AUREIYA_WEEK_SCREENSHOT"):
                        page.get_by_role("button",name="Сегодня",exact=True).click()
                        page.locator(".attendant-view-mode").filter(has_text="Неделя").click()
                        expect(page.locator(".ayari-week")).to_be_visible()
                        page.evaluate("window.scrollTo(0,0)")
                        page.locator(".ayari-week-scroll").evaluate("(el)=>{el.scrollTop=8*54;el.scrollLeft=0;}")
                        page.screenshot(path=os.environ["AUREIYA_WEEK_SCREENSHOT"])
                    print("Chromium: week 7x24, actual extents and collision lanes, all-day and deadline markers, midnight overlap, keyboard/drag, UTC+10 current-time lines; zero model calls")
                finally:
                    browser.close()
        finally:
            server.shutdown();thread.join();server.server_close()


if __name__=="__main__":
    main()

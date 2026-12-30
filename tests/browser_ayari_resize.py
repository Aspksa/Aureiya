"""Actual Chromium duration resize in week/day, local saved data only."""
import os
import re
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
    today=datetime.now(LOCAL).date()
    monday=today-timedelta(days=today.weekday())
    tuesday=monday+timedelta(days=1)
    def stamp(day,hour,minute=0):
        return datetime(day.year,day.month,day.day,hour,minute,tzinfo=LOCAL).isoformat()

    with tempfile.TemporaryDirectory() as tmp:
        path=Path(tmp)/"resize.sqlite3"
        store=WorkTools(path)
        def add(title,**fields):
            return store.action("attendant","task_add",{"action":"task_add","title":title,**fields})
        task=add("Изменяемая встреча",start_at=stamp(monday,10),duration_minutes=60,category="work")
        point=add("Только срок",due_at=stamp(monday,12))
        all_day=add("На весь день",all_day_date=monday.isoformat())
        done=add("Готовое поручение",start_at=stamp(monday,14),duration_minutes=30)
        store.action("attendant","task_update",{"action":"task_update","id":done["id"],"status":"done"})
        crossing=add("Переход через полночь",start_at=stamp(monday,23,30),duration_minutes=60)
        def saved():
            return next(t for t in WorkTools(path).state("attendant")["tasks"] if t["id"]==task["id"])
        def verify_duration(minutes):
            actual=saved()
            assert actual["duration_minutes"]==minutes,actual
            assert datetime.fromisoformat(actual["start_at"])==datetime.fromisoformat(stamp(monday,10)),actual
            assert datetime.fromisoformat(actual["due_at"])-datetime.fromisoformat(actual["start_at"])==timedelta(minutes=minutes),actual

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
                    def event(item,day=monday):
                        return week.locator(f".ayari-week-event-position[data-task-id='{item['id']}'][data-date='{day.isoformat()}']")
                    def grip():
                        return event(task).locator(".ayari-duration-handle")
                    expect(grip()).to_have_attribute("aria-valuenow","60")
                    expect(event(point).locator(".ayari-duration-handle")).to_have_count(0)
                    expect(event(done).locator(".ayari-duration-handle")).to_have_count(0)
                    expect(week.locator(f".ayari-week-all-day-cell [data-task-id='{all_day['id']}'] .ayari-duration-handle")).to_have_count(0)
                    expect(event(crossing).locator(".ayari-duration-handle")).to_have_count(0)
                    expect(event(crossing,tuesday).locator(".ayari-duration-handle")).to_have_attribute("aria-valuenow","60")
                    # Drag downward 27 pixels = 30 real minutes. Before mouseup,
                    # geometry changes only as an explicitly provisional preview.
                    def mouse_start(handle):
                        # The weekly header is sticky. Scroll the handle to an actual
                        # visible point, not just into the container's geometric viewport.
                        handle.evaluate("el=>el.scrollIntoView({block:'center',inline:'nearest'})")
                        expect(handle).to_be_visible()
                        page.wait_for_function("""el=>{const r=el.getBoundingClientRect(),hit=document.elementFromPoint(r.x+r.width/2,r.y+r.height/2);return hit===el||el.contains(hit)}""",arg=handle.element_handle())
                        box=handle.bounding_box();assert box
                        x=box["x"]+box["width"]/2;y=box["y"]+box["height"]/2
                        page.mouse.move(x,y);page.mouse.down()
                        return x,y
                    x,y=mouse_start(grip())
                    page.mouse.move(x,y+27,steps=6)
                    expect(event(task)).to_have_attribute("data-preview-duration","90")
                    expect(event(task).locator(".ayari-duration-preview")).to_contain_text("не сохранено")
                    verify_duration(60)
                    page.mouse.up()
                    expect(event(task)).to_have_attribute("data-end-minute","690")
                    expect(grip()).to_have_attribute("aria-valuenow","90")
                    verify_duration(90)
                    # Escape cancels an active pointer gesture and leaves DB unchanged.
                    x,y=mouse_start(grip())
                    page.mouse.move(x,y-27,steps=6)
                    expect(event(task)).to_have_attribute("data-preview-duration","60")
                    verify_duration(90)
                    page.keyboard.press("Escape")
                    page.mouse.up()
                    expect(grip()).to_have_attribute("aria-valuenow","90")
                    expect(event(task).locator(".ayari-duration-preview")).not_to_be_visible()
                    verify_duration(90)
                    # Keyboard arrows and bounds are editable drafts until Enter.
                    grip().focus()
                    page.keyboard.press("Home")
                    expect(grip()).to_have_attribute("aria-valuenow","1")
                    verify_duration(90)
                    page.keyboard.press("End")
                    expect(grip()).to_have_attribute("aria-valuenow","10080")
                    verify_duration(90)
                    page.keyboard.press("Escape")
                    expect(grip()).to_have_attribute("aria-valuenow","90")
                    page.keyboard.press("ArrowDown")
                    expect(grip()).to_have_attribute("aria-valuenow","105")
                    verify_duration(90)
                    page.keyboard.press("Enter")
                    expect(event(task)).to_have_attribute("data-end-minute","705")
                    verify_duration(105)
                    # Day view has an independent sibling grip and retains the
                    # original draggable task card. Same gesture persists time.
                    week.locator(f".attendant-day-cell[data-date='{monday.isoformat()}']").click()
                    page.locator(".attendant-view-mode").filter(has_text="День").click()
                    day=page.locator(".attendant-hours")
                    expect(day).to_be_visible()
                    row=day.locator(f".ayari-day-duration-row[data-task-id='{task['id']}']")
                    daygrip=row.locator(".ayari-duration-handle")
                    expect(daygrip).to_have_attribute("aria-valuenow","105")
                    expect(row.locator(".attendant-time-task")).to_have_attribute("draggable","true")
                    expect(day.locator(f".ayari-day-duration-row[data-task-id='{crossing['id']}']")).to_have_count(0)
                    expect(day.locator(f".attendant-time-task[data-task-id='{crossing['id']}']")).to_contain_text("↦")
                    x,y=mouse_start(daygrip)
                    page.mouse.move(x,y+27,steps=6)
                    expect(row).to_have_attribute("data-preview-duration","135")
                    verify_duration(105)
                    page.mouse.up()
                    expect(daygrip).to_have_attribute("aria-valuenow","135")
                    # The preview already exposes the candidate value. Wait for
                    # the server acknowledgement and refreshed, enabled slider
                    # before starting another independent keyboard gesture.
                    expect(daygrip).not_to_have_attribute("aria-disabled","true")
                    expect(row.locator(".ayari-duration-preview")).not_to_be_visible()
                    expect(daygrip).not_to_have_attribute("aria-valuetext",re.compile("не сохранено"))
                    verify_duration(135)
                    # A second local session modifies duration while the UI is
                    # previewing. The stale edit must not overwrite that result.
                    daygrip.focus()
                    page.keyboard.press("ArrowDown")
                    expect(daygrip).to_have_attribute("aria-valuenow","150")
                    WorkTools(path).action("attendant","task_update",{
                        "action":"task_update","id":task["id"],"duration_minutes":180,"due_at":None})
                    page.keyboard.press("Enter")
                    expect(page.locator("#status")).to_contain_text("Задача изменилась")
                    expect(daygrip).to_have_attribute("aria-valuenow","180")
                    verify_duration(180)
                    assert not errors,errors
                    assert len(called)==0,called
                    print("Chromium: week/day pointer and keyboard duration resize, real snap/bounds, preview not persisted, Escape cancellation, end segment only, stale update rejected, zero model calls")
                finally:
                    browser.close()
        finally:
            server.shutdown();thread.join();server.server_close()


if __name__=="__main__":
    main()

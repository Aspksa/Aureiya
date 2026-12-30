"""Actual Chromium check for local composer delegation without model calls."""
import os
import sys
import tempfile
import threading
from pathlib import Path
from unittest.mock import patch

from playwright.sync_api import sync_playwright, expect

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from server import create_server
from worktools import WorkTools


def main():
    calls=[]
    def mock(*args):
        calls.append(args)
        return "Неожиданный вызов модели"

    with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ,{
        "AUREIYA_CLOUD_KEY":"synthetic-key",
        "AUREIYA_CLOUD_MODEL":"demo/test",
    }):
        path=Path(tmp)/"delegation.sqlite3"
        server=create_server(path,provider=mock,catalog_provider=lambda *_:{})
        thread=threading.Thread(target=server.serve_forever)
        thread.start()
        try:
            with sync_playwright() as pw:
                options={"headless":True,"args":["--no-sandbox","--disable-dev-shm-usage"]}
                if os.environ.get("CHROMIUM_EXECUTABLE"):
                    options["executable_path"]=os.environ["CHROMIUM_EXECUTABLE"]
                browser=pw.chromium.launch(**options)
                try:
                    page=browser.new_page(viewport={"width":1440,"height":920})
                    errors=[]
                    page.on("pageerror",lambda exc:errors.append(str(exc)))
                    page.goto(f"http://127.0.0.1:{server.server_port}/")
                    expect(page.locator("#footer-status")).to_have_text("Хранение на этом компьютере")
                    expect(page.locator("#model-indicator")).to_have_text("demo/test")
                    message=page.locator("#message")
                    send=page.locator("#send")
                    dialog=page.locator("#modal")
                    message.fill("Поручи Аяри подготовить отчёт завтра в 17:00")
                    expect(page.locator("#send-note")).to_have_text("Локальное поручение · без Cloud.ru")
                    expect(send).to_have_text("Поручение Аяри")
                    expect(send).to_be_enabled()
                    send.click()
                    expect(dialog).to_be_visible()
                    expect(dialog.locator("input[type=text]")).to_have_value("подготовить отчёт")
                    expect(dialog.locator("input[type=time]")).to_have_value("17:00")
                    # The preview must not create a task or call any model.
                    assert WorkTools(path).state("attendant")["tasks"]==[]
                    assert len(calls)==0
                    dialog.locator("input[type=text]").fill("Проверить итоговый отчёт")
                    dialog.locator("button[type=submit]").click()
                    expect(dialog).not_to_be_visible()
                    expect(page.locator("#status")).to_contain_text("Поручение передано Аяри")
                    expect(message).to_have_value("")
                    tasks=WorkTools(path).state("attendant")["tasks"]
                    assert len(tasks)==1
                    assert tasks[0]["assigned_by"]=="empress"
                    assert tasks[0]["title"]=="Проверить итоговый отчёт"
                    # Quoted text remains ordinary chat. We do not click Send:
                    # the ordinary chat would make a model request.
                    message.fill("«Поручи Аяри проверить документ»")
                    expect(send).to_contain_text("Отправить")
                    expect(send).to_be_enabled()
                    expect(page.locator("#send-note")).to_contain_text("Cloud.ru")
                    expect(dialog).not_to_be_visible()
                    assert len(WorkTools(path).state("attendant")["tasks"])==1
                    assert len(calls)==0, calls
                    assert not errors, errors
                    print("Chromium: local preview, editable task, supervisor provenance, ordinary quoted text, zero model calls")
                finally:
                    browser.close()
        finally:
            server.shutdown()
            thread.join()
            server.server_close()


if __name__=="__main__":
    main()

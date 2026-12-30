"""Aureiya 1.1: actual calendar filtering, progress and verified work reports."""
import os,re,sys,tempfile,threading
from datetime import datetime,timezone,timedelta
from pathlib import Path
from playwright.sync_api import sync_playwright,expect
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from worktools import WorkTools
from server import create_server


def main():
    zone=timezone(timedelta(hours=10));today=datetime.now(zone).date().isoformat();calls=[]
    def mock(*args):calls.append(args);raise AssertionError('No model expected')
    with tempfile.TemporaryDirectory() as tmp:
        path=Path(tmp)/'ayari.sqlite3';w=WorkTools(path)
        work=w.action('attendant','task_add',{'title':'Рабочий отчёт','calendar_group':'work','category':'work','start_at':today+'T22:59:00+10:00','duration_minutes':60,'checklist':[{'text':'Собрать данные','done':True},{'text':'Проверить итог','done':False}]})
        w.action('attendant','task_add',{'title':'Семейное дело','calendar_group':'family','category':'home','all_day_date':today})
        w.action('attendant','task_add',{'title':'Личное дело','calendar_group':'personal','category':'personal','all_day_date':today})
        server=create_server(path,stream_provider=mock);thread=threading.Thread(target=server.serve_forever);thread.start()
        try:
            with sync_playwright() as pw:
                options={'headless':True,'args':['--no-sandbox','--disable-dev-shm-usage']}
                if os.environ.get('CHROMIUM_EXECUTABLE'):options['executable_path']=os.environ['CHROMIUM_EXECUTABLE']
                b=pw.chromium.launch(**options);p=b.new_page(viewport={'width':1440,'height':920});errors=[];p.on('pageerror',lambda e:errors.append(str(e)));p.goto(f'http://127.0.0.1:{server.server_port}/');expect(p.locator('#footer-status')).to_have_text('Хранение на этом компьютере');p.locator('.personal-role[data-agent=attendant]').click()
                agenda=p.locator('.attendant-agenda');expect(agenda).to_contain_text('Рабочий отчёт');expect(agenda).to_contain_text('Семейное дело');expect(agenda).to_contain_text('Личное дело');groups=p.locator('.ayari-calendar-groups');expect(groups).to_be_visible()
                groups.get_by_role('button',name='Работа',exact=True).click();expect(groups.get_by_role('button',name='Работа',exact=True)).to_have_attribute('aria-pressed','true');expect(agenda).to_contain_text('Рабочий отчёт');expect(agenda).not_to_contain_text('Семейное дело');expect(agenda).not_to_contain_text('Личное дело');expect(p.locator('.attendant-stat.open strong')).to_have_text('1')
                row=agenda.locator('.attendant-task-row').filter(has_text='Рабочий отчёт');expect(row.locator('progress')).to_have_attribute('value','1');expect(row.locator('progress')).to_have_attribute('max','2');expect(row).to_contain_text('50%')
                row.click();p.locator('.attendant-check-item').filter(has_text='Проверить итог').locator('input[type=checkbox]').check();expect(p.locator('#modal')).to_contain_text('100%')
                p.get_by_role('spinbutton',name='Фактическое время, мин',exact=True).fill('45');p.get_by_role('button',name='Выполнено',exact=True).click();expect(p.locator('#modal')).not_to_be_visible();expect(row).to_contain_text('Выполнено')
                persisted=next(t for t in w.state('attendant')['tasks'] if t['id']==work['id']);assert persisted['actual_minutes']==45;assert persisted['completion_verified'];assert persisted['completed_planned_minutes']==60;assert persisted['completed_calendar_group']=='work'
                # Separate group views use actual server-filtered counts, not client-only hiding.
                groups.get_by_role('button',name='Семья',exact=True).click();expect(agenda).to_contain_text('Семейное дело');expect(agenda).not_to_contain_text('Рабочий отчёт');expect(p.locator('.attendant-stat.open strong')).to_have_text('1');groups.get_by_role('button',name='Все календари',exact=True).click();expect(agenda).to_contain_text('Личное дело')
                # Existing stats tab supports new report periods without creating a fifth tab.
                p.get_by_role('tab',name='Планирование',exact=True).click();p.get_by_role('button',name='Статистика',exact=True).click();p.get_by_role('combobox',name='Период статистики').select_option('month');expect(p.locator('.ayari-insight-heading')).to_contain_text('Отчёт за месяц');expect(p.locator('.ayari-analytics-metrics .emerald strong')).to_have_text('1');expect(p.locator('.ayari-analytics-metrics .violet strong')).to_have_text('45 мин');expect(p.locator('.ayari-paired-compare')).to_contain_text('Сопоставимых дел: 1');expect(p.locator('.ayari-paired-compare')).to_contain_text('1 ч');expect(p.locator('.ayari-chart-card').filter(has_text='Динамика просроченных дел')).to_contain_text('Наблюдений: 1')
                p.get_by_role('combobox',name='Календарь отчёта').select_option('family');expect(p.locator('.ayari-analytics-metrics .emerald strong')).to_have_text('0');expect(p.locator('.ayari-analytics-metrics .violet strong')).to_have_text('Нет данных');p.get_by_role('combobox',name='Календарь отчёта').select_option('work');expect(p.locator('.ayari-analytics-metrics .emerald strong')).to_have_text('1')
                p.get_by_role('combobox',name='Период статистики').select_option('year');expect(p.locator('.ayari-insight-heading')).to_contain_text('Годовой отчёт');expect(p.locator('.ayari-chart-card').filter(has_text='Месяцы года').locator('tbody tr')).to_have_count(12)
                if os.environ.get('AUREIYA11_SCREENSHOTS'):p.screenshot(animations='disabled',path=os.environ['AUREIYA11_SCREENSHOTS']+'-report.png')
                p.get_by_role('tab',name='Календарь',exact=True).click();expect(p.get_by_role('button',name='График и нагрузка',exact=True)).to_be_visible()
                for width in (390,1024,1440,1920):
                    p.set_viewport_size({'width':width,'height':920});assert p.evaluate('document.documentElement.scrollWidth <= innerWidth'),width
                assert not calls,calls;assert not errors,errors;b.close()
        finally:server.shutdown();thread.join();server.server_close()
    print('Ayari 1.1 browser: calendar groups, verified progress/completion, manual actual time, month/year reports and observed trend passed')

if __name__=='__main__':main()

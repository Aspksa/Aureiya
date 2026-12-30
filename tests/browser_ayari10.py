"""Aureiya 1.0 browser proof: real local data and no model calls."""
import os,re,sys,tempfile,threading
from datetime import datetime,timezone,timedelta
from pathlib import Path
from playwright.sync_api import sync_playwright,expect
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from worktools import WorkTools
from server import create_server


def main():
    zone=timezone(timedelta(hours=10));today=datetime.now(zone).date();key=today.isoformat();calls=[]
    def mock(*args):
        calls.append(args);raise AssertionError('No model expected')
    with tempfile.TemporaryDirectory() as tmp:
        path=Path(tmp)/'ayari.sqlite3';w=WorkTools(path)
        t=w.action('attendant','task_add',{'title':'Рабочее совещание','category':'work','start_at':key+'T09:00:00+10:00','duration_minutes':90})
        w.action('attendant','task_add',{'title':'Личная встреча','category':'personal','start_at':key+'T09:30:00+10:00','duration_minutes':45})
        w.action('attendant','task_add',{'title':'Закрытая задача','category':'study','due_at':key+'T18:00:00+10:00'})
        completed=w.action('attendant','task_add',{'title':'Готовое поручение','category':'home','all_day_date':key});w.action('attendant','task_update',{'id':completed['id'],'status':'done'})
        late=w.action('attendant','task_add',{'title':'Просроченная задача','priority':'high','due_at':(today-timedelta(days=1)).isoformat()+'T08:00:00+10:00'})
        w.action('attendant','task_add',{'title':'Весь день — список покупок','category':'shopping','all_day_date':key})
        # Seed the week-boundary case: actually begins before this week and extends into Monday.
        monday=today-timedelta(days=today.weekday());prior=monday-timedelta(days=1)
        w.action('attendant','task_add',{'title':'Переход из воскресенья','start_at':prior.isoformat()+'T23:00:00+10:00','duration_minutes':180})
        server=create_server(path,stream_provider=mock,automatic_backups=True)
        thread=threading.Thread(target=server.serve_forever);thread.start()
        try:
            with sync_playwright() as pw:
                options={'headless':True,'args':['--no-sandbox','--disable-dev-shm-usage']}
                if os.environ.get('CHROMIUM_EXECUTABLE'):options['executable_path']=os.environ['CHROMIUM_EXECUTABLE']
                b=pw.chromium.launch(**options);p=b.new_page(viewport={'width':1440,'height':920});errors=[];p.on('pageerror',lambda e:errors.append(str(e)))
                p.goto(f'http://127.0.0.1:{server.server_port}/');expect(p.locator('#footer-status')).to_have_text('Хранение на этом компьютере');p.locator('.personal-role[data-agent=attendant]').click()
                expect(p.locator('body')).to_have_attribute('data-ayari-theme','dark')
                toggle=p.get_by_role('button',name='Светлая тема',exact=True);toggle.click();expect(p.locator('body')).to_have_attribute('data-ayari-theme','light');expect(toggle).to_have_attribute('aria-pressed','true')
                if os.environ.get('AUREIYA10_SCREENSHOTS'):p.screenshot(animations='disabled',path=os.environ['AUREIYA10_SCREENSHOTS']+'-light.png')
                p.reload();expect(p.locator('#footer-status')).to_have_text('Хранение на этом компьютере');p.locator('.personal-role[data-agent=attendant]').click();expect(p.locator('body')).to_have_attribute('data-ayari-theme','light');p.get_by_role('button',name='Светлая тема',exact=True).click();expect(p.locator('body')).to_have_attribute('data-ayari-theme','dark')
                # Separator must perform actual geometry change by mouse and keyboard.
                grip=p.get_by_role('separator',name='Ширина панели поручений');expect(grip).to_be_visible();agenda=p.locator('.attendant-agenda');before=agenda.bounding_box()['width'];box=grip.bounding_box();p.mouse.move(box['x']+box['width']/2,box['y']+min(50,box['height']/2));p.mouse.down();p.mouse.move(box['x']-48,box['y']+min(50,box['height']/2),steps=8);p.mouse.up();assert agenda.bounding_box()['width']>before+10,(before,agenda.bounding_box())
                after=agenda.bounding_box()['width'];grip.focus();p.keyboard.press('ArrowRight');assert agenda.bounding_box()['width']<after
                # The actual selected day and week; interval extent, overlaps, all day and live clock.
                p.locator('.attendant-view-mode').filter(has_text='День').click();expect(p.locator('.attendant-hours')).to_be_visible();expect(p.locator('.attendant-hours .ayari-now-line')).to_have_count(1)
                p.get_by_role('button',name='Неделя',exact=True).click();expect(p.locator('.ayari-week-column')).to_have_count(7);expect(p.locator('.ayari-week-hour')).to_have_count(168);expect(p.locator('.ayari-week-all-day-cell')).to_have_count(7);expect(p.locator('.ayari-week-board .ayari-now-line')).to_have_count(1)
                expect(p.locator('.ayari-week-event-button').filter(has_text='Переход из воскресенья')).to_have_count(1)
                pos=p.locator('.ayari-week-event-position[data-task-id="'+str(t['id'])+'"]');expect(pos).to_have_attribute('data-start-minute','540');expect(pos).to_have_attribute('data-end-minute','630');expect(pos).to_have_attribute('data-lanes','2');expect(p.locator('.ayari-week-all-day-task').filter(has_text='Весь день — список покупок')).to_have_count(1)
                if os.environ.get('AUREIYA10_SCREENSHOTS'):p.screenshot(animations='disabled',path=os.environ['AUREIYA10_SCREENSHOTS']+'-week.png')
                # Trash: only explicit delete, original identity restored, then explicit purge.
                p.get_by_role('tab',name='Дела',exact=True).click();row=p.locator('.attendant-task-row[data-task-id="'+str(t['id'])+'"]');expect(row).to_be_visible();row.click();p.locator('.attendant-task-more summary').click();p.get_by_role('button',name='В корзину',exact=True).click();p.get_by_role('button',name='Подтвердить',exact=True).click();expect(row).to_have_count(0)
                p.get_by_role('button',name=re.compile('^Корзина')).click();expect(p.locator('.ayari-trash-row')).to_contain_text('Рабочее совещание');p.get_by_role('button',name='Восстановить',exact=True).click();expect(p.locator('.ayari-trash-list')).to_contain_text('Корзина пуста');p.get_by_role('button',name='Все',exact=True).click();expect(row).to_be_visible()
                # Queue, analytics, actual 14/30 observed rows.
                p.get_by_role('tab',name='Планирование',exact=True).click();p.get_by_role('button',name='Очередь',exact=True).click();expect(p.locator('.ayari-queue-group.ruby')).to_contain_text('Просроченная задача')
                p.get_by_role('button',name='Статистика',exact=True).click();expect(p.locator('.ayari-chart-card')).to_have_count(2);expect(p.locator('.ayari-chart-day')).to_have_count(28);expect(p.locator('.ayari-analytics-metrics .emerald strong')).to_have_text('1')
                p.get_by_role('combobox',name='Период статистики').select_option('30');expect(p.locator('.ayari-chart-day')).to_have_count(60)
                if os.environ.get('AUREIYA10_SCREENSHOTS'):p.screenshot(animations='disabled',path=os.environ['AUREIYA10_SCREENSHOTS']+'-analytics.png')
                p.get_by_role('tab',name='Документы',exact=True).click();expect(p.locator('.ayari-backup-status')).to_contain_text('Копия за сегодня создана',timeout=15000);assert list((path.parent/'backups').glob('*.sqlite3'))
                # Task-motion classes are emitted after successful persisted actions, not a fake timer.
                p.get_by_role('tab',name='Календарь',exact=True).click()
                p.get_by_role('button',name='Сегодня',exact=True).click()
                p.locator('.attendant-view-mode').filter(has_text='День').click()
                p.evaluate("""()=>{window.__ayariMotion=[];new MutationObserver(rs=>{for(const r of rs){if(r.target.dataset.taskId&&r.target.classList.contains('ayari-task-added'))window.__ayariMotion.push('new:'+r.target.dataset.taskId);if(r.target.dataset.taskId&&r.target.classList.contains('ayari-task-completed'))window.__ayariMotion.push('done:'+r.target.dataset.taskId)}}).observe(document.body,{subtree:true,attributes:true,attributeFilter:['class']})}""")
                p.get_by_role('button',name='+ На этот день',exact=True).click();p.get_by_role('textbox',name='Название поручения',exact=True).fill('Анимация сохранённого дела');p.locator('#modal').get_by_text('На весь день (без точного времени)',exact=True).click();p.locator('#modal button[type=submit]').click();expect(p.locator('#modal')).not_to_be_visible()
                motion=p.locator('.attendant-agenda .attendant-task-row').filter(has_text='Анимация сохранённого дела');expect(motion).to_be_visible();motion_id=motion.get_attribute('data-task-id');p.wait_for_function("id=>window.__ayariMotion.includes('new:'+id)",arg=motion_id)
                motion.click();p.get_by_role('button',name='Выполнено',exact=True).click();expect(p.locator('#modal')).not_to_be_visible();p.wait_for_function("id=>window.__ayariMotion.includes('done:'+id)",arg=motion_id);expect(motion).to_contain_text('Выполнено')
                p.emulate_media(reduced_motion='reduce');assert p.locator('body').evaluate("el=>matchMedia('(prefers-reduced-motion: reduce)').matches")
                # When switching away, the Ayari theme must not leak into queen chat.
                p.locator('.role-row[data-agent=empress]').click();expect(p.locator('.tabs')).to_be_visible();assert p.locator('body').get_attribute('data-ayari-theme') is None
                assert not calls,calls;assert not errors,errors;b.close()
        finally:
            server.shutdown();thread.join();server.server_close()
    print('Ayari 1.0 browser: themes, actual splitter geometry, week/time/overlap, trash, queue, stats and daily local backup passed')

if __name__=='__main__':main()

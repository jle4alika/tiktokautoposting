"""TikTok Studio's current scheduling form; fail closed on unexpected UI."""
from datetime import datetime
import calendar
import re
import os
from .core import MOSCOW


class StudioFormError(ValueError):
    """A safe, non-secret diagnostic from the form adapter."""


def _text(value):
    return '\n'.join(line.strip() for line in value.replace('\r\n','\n').replace('\xa0',' ').strip().split('\n'))


def _fields(page):
    date=page.get_by_role('combobox',name='Select date',exact=True)
    clock=page.get_by_role('combobox',name='Select time',exact=True)
    zone=page.locator('.timezone-select input')
    return date,clock,zone


def _verify_schedule(page,slot):
    target=slot.astimezone(MOSCOW)
    radio=page.locator('input[type="radio"][name="postSchedule"][value="schedule"]').first
    date,clock,zone=_fields(page)
    expected_date=f'{calendar.month_abbr[target.month]} {target.day}, {target.year}'
    if not radio.is_checked() or date.inner_text().strip()!=expected_date or clock.inner_text().strip()!=target.strftime('%H:%M'):
        raise StudioFormError('Дата, время или режим планирования в TikTok не совпадают')
    if zone.input_value().strip()!='(GMT+3) Local Time':
        raise StudioFormError('Не подтверждён московский часовой пояс TikTok')


def set_schedule(page,slot):
    if slot.tzinfo is None: raise StudioFormError('Время публикации должно включать часовой пояс')
    target=slot.astimezone(MOSCOW)
    if target.second or target.microsecond or target.minute%5: raise StudioFormError('Время должно быть кратно пяти минутам')
    page.locator('label:has(input[type="radio"][name="postSchedule"][value="schedule"])').first.click(timeout=10000)
    radio=page.locator('input[type="radio"][name="postSchedule"][value="schedule"]').first
    if not radio.is_checked(): raise StudioFormError('Режим планирования не включён')
    date,clock,_=_fields(page)
    expected=f'{calendar.month_abbr[target.month]} {target.day}, {target.year}'
    date.wait_for(state='visible',timeout=10000)
    if date.inner_text().strip()!=expected:
        date.click()
        panel=page.locator('.DatePicker__panel:visible').first
        panel.wait_for(state='visible',timeout=10000)
        for _ in range(13):
            month=panel.locator('.DatePicker__titleMonth').inner_text().strip().casefold()
            year=int(panel.locator('.DatePicker__titleYear').inner_text().strip())
            months={calendar.month_name[i].casefold():i for i in range(1,13)}
            if month not in months: raise StudioFormError('Неизвестный месяц календаря TikTok')
            offset=(target.year-year)*12+target.month-months[month]
            if not offset: break
            panel.get_by_role('button',name='Next month' if offset>0 else 'Previous month',exact=True).click()
        else: raise StudioFormError('Не удалось выбрать месяц')
        days=panel.locator('button.DatePicker__day[data-outside="false"]:not([disabled])').filter(has_text=re.compile(r'^'+str(target.day)+r'$'))
        if days.count()!=1: raise StudioFormError('Дата в календаре недоступна или неоднозначна')
        days.first.click()
    if date.inner_text().strip()!=expected: raise StudioFormError('Дата в TikTok не совпала')
    if clock.inner_text().strip()!=target.strftime('%H:%M'):
        clock.click()
        for label,value in (('Hours',target.strftime('%H')),('Minutes',target.strftime('%M'))):
            option=page.get_by_role('listbox',name=label,exact=True).get_by_role('option',name=f'{label} {value}',exact=True)
            if option.count()!=1: raise StudioFormError('Время в TikTok недоступно или неоднозначно')
            option.scroll_into_view_if_needed(); option.click()
        page.keyboard.press('Escape')
    _verify_schedule(page,slot)


def wait_for_checks(page,timeout_ms=180000):
    """Never skip TikTok checks or proceed if an issue is reported."""
    try:
        page.wait_for_function("""() => {
            const text=(document.body.innerText || '').toLowerCase();
            if ((!text.includes('copyright check') && !text.includes('content check')) || /checking in progress/.test(text)) return false;
            if (!text.includes('no issues found')) return false;
            return !/issues found/.test(text.replace(/no issues found/g,''));
        }""",timeout=timeout_ms)
    except Exception as exc:
        try:
            flags=page.evaluate("""() => {
              const t=(document.body.innerText||'').toLowerCase();
              return {copyright:t.includes('copyright check'),content:t.includes('content check'),
                pending:/checking in progress/.test(t),clear:t.includes('no issues found'),
                issues:/issues found/.test(t.replace(/no issues found/g,''))};
            }""")
            detail=f" (copyright={flags['copyright']}, content={flags['content']}, pending={flags['pending']}, clear={flags['clear']}, issues={flags['issues']})"
        except Exception: detail=''
        raise StudioFormError('TikTok не подтвердил завершение проверок без замечаний'+detail) from exc


def prepare_form(page,path,caption,slot):
    page.locator('input[type=file]').first.set_input_files(str(path))
    editor=page.locator('div[contenteditable="true"][role="combobox"]').first
    editor.wait_for(state='visible',timeout=120000)
    dismiss=page.get_by_role('button',name='Got it',exact=True)
    if dismiss.count() and dismiss.first.is_visible(): dismiss.first.click()
    editor.click(); page.keyboard.press('Control+A'); page.keyboard.insert_text(caption)
    if _text(editor.inner_text())!=_text(caption): raise StudioFormError('Описание не совпадает')
    page.get_by_text(re.compile(r'^Uploaded[（(]')).first.wait_for(state='visible',timeout=120000)
    set_schedule(page,slot)
    wait_for_checks(page)
    _verify_schedule(page,slot)
    if _text(editor.inner_text())!=_text(caption): raise StudioFormError('Описание изменилось')


def submit(page,caption,slot,confirmation_timeout_ms=60000,on_submit=None):
    _verify_schedule(page,slot)
    editor=page.locator('div[contenteditable="true"][role="combobox"]').first
    if _text(editor.inner_text())!=_text(caption): raise StudioFormError('Описание изменилось')
    button=page.locator('button[data-e2e="post_video_button"]')
    if button.count()!=1 or _text(button.inner_text()).casefold() not in ('schedule','запланировать') or not button.is_enabled():
        raise StudioFormError('Нет однозначной активной кнопки планирования')
    if on_submit is not None: on_submit()
    button.click(timeout=10000)
    # Any unexpected dialog or timeout remains uncertain; a narrowly identified
    # privacy notice may be accepted only with the account owner's permission.
    consent_clicked=False
    def wait_result():
        page.wait_for_function("""() => {
            if (location.pathname.startsWith('/tiktokstudio/content')) return true;
            const alerts = document.querySelectorAll('[role="status"], [role="alert"]');
            if ([...alerts].some(e => /your video (has been|is being) scheduled|video scheduled/i.test(e.innerText || ''))) return true;
            return [...document.querySelectorAll('[role="dialog"]')].some(e => {
                const style=getComputedStyle(e); return style.display!=='none' && style.visibility!=='hidden' && e.getClientRects().length>0;
            });
        }""",timeout=confirmation_timeout_ms)
    while True:
        try: wait_result()
        except Exception as exc:
            raise StudioFormError('TikTok не подтвердил планирование; проверьте Studio вручную') from exc
        dialogs=page.locator('[role=dialog]:visible')
        if dialogs.count():
            if dialogs.count()!=1:
                raise StudioFormError('TikTok открыл несколько диалогов; результат требует проверки')
            dialog=dialogs.first
            text=dialog.inner_text().casefold()
            consent=('ready to post' in text and 'faces' in text and 'voices' in text and 'agree' in text)
            if not consent:
                raise StudioFormError('TikTok открыл диалог после нажатия; результат требует проверки')
            if os.environ.get('TIKTOK_FACE_VOICE_CONSENT')!='1':
                raise StudioFormError('TikTok запросил согласие на обработку информации о лицах и голосах; решение принимает владелец аккаунта')
            label=re.compile(r'^(?:i\s+)?agree\s+(?:and|&)\s+continue$',re.I)
            agree=dialog.get_by_role('button',name=label)
            if agree.count()!=1:
                agree=dialog.get_by_text(label,exact=True)
            if agree.count()!=1:
                agree=dialog.get_by_role('button',name='Continue',exact=True)
            if consent_clicked or agree.count()!=1 or not agree.is_visible() or not agree.is_enabled():
                counts=dialog.evaluate(r'''d => {
                    const nodes=[...d.querySelectorAll('*')];
                    return {buttons:nodes.filter(e=>e.tagName==='BUTTON'||e.getAttribute('role')==='button').length,
                            agree:nodes.filter(e=>/\bagree\b/i.test(e.innerText||'') && (e.innerText||'').length<100).length,
                            continuations:nodes.filter(e=>/\bcontinue\b/i.test(e.innerText||'') && (e.innerText||'').length<100).length};
                }''')
                raise StudioFormError(f'Не удалось однозначно подтвердить окно TikTok (кнопок: {counts["buttons"]}, меток agree: {counts["agree"]}, continue: {counts["continuations"]}); результат требует проверки')
            agree.click(timeout=10000)
            consent_clicked=True
            dialog.wait_for(state='hidden',timeout=15000)
            continue
        break
    return True  # still uncertain until independently reconciled

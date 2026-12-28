from datetime import datetime
import pytest
from tiktok_auto.studio import set_schedule,submit,prepare_form,wait_for_checks

HTML='''<div>Copyright check</div><div>No issues found</div><label><input type="radio" name="postSchedule" value="schedule">Schedule</label>
<div id="date" role="combobox" aria-label="Select date" onclick="document.querySelector('.DatePicker__panel').style.display='block'">Dec 31, 2026</div>
<div id="clock" role="combobox" aria-label="Select time" onclick="document.querySelector('.timepanel').style.display='block'">08:00</div>
<div class="timezone-select"><input value="(GMT+3) Local Time"></div>
<div class="DatePicker__panel" style="display:none"><span class="DatePicker__titleMonth">December</span><span class="DatePicker__titleYear">2026</span>
<button aria-label="Next month" onclick="document.querySelector('.DatePicker__titleMonth').textContent='January';document.querySelector('.DatePicker__titleYear').textContent='2027'">next</button>
<button class="DatePicker__day" data-outside="false" onclick="document.getElementById('date').textContent='Jan 2, 2027';document.querySelector('.DatePicker__panel').style.display='none'">2</button></div>
<div class="timepanel" style="display:none"><div role="listbox" aria-label="Hours"><button role="option" aria-label="Hours 12" onclick="document.getElementById('clock').textContent='12:00'">12</button></div>
<div role="listbox" aria-label="Minutes"><button role="option" aria-label="Minutes 00">00</button></div></div>
<div contenteditable="true" role="combobox"><div>Текст</div><div>#тег</div></div>
<button data-e2e="post_video_button" onclick="window.clicked=(window.clicked||0)+1;document.getElementById('result').textContent='Your video has been scheduled'">Schedule</button><div id="result" role="status"></div>'''

@pytest.fixture
def page():
    from playwright.sync_api import sync_playwright
    with sync_playwright() as pw:
        browser=pw.chromium.launch(headless=True); context=browser.new_context(timezone_id='Europe/Moscow')
        page=context.new_page();page.set_content(HTML)
        yield page
        context.close();browser.close()


def test_calendar_and_time_cross_year_and_single_click(page):
    slot=datetime.fromisoformat('2027-01-02T09:00:00+00:00')
    set_schedule(page,slot); assert submit(page,'Текст\n#тег',slot)
    assert page.evaluate('window.clicked')==1


def test_guard_refuses_wrong_caption_time_zone_and_post_now(page):
    slot=datetime.fromisoformat('2027-01-02T09:00:00+00:00');set_schedule(page,slot)
    with pytest.raises(ValueError): submit(page,'другое',slot)
    page.locator('[data-e2e=post_video_button]').evaluate("el=>el.textContent='Post'")
    with pytest.raises(ValueError): submit(page,'Текст\n#тег',slot)
    page.locator('[data-e2e=post_video_button]').evaluate("el=>el.textContent='Schedule'")
    page.locator('.timezone-select input').fill('(GMT+7) Local Time')
    with pytest.raises(ValueError): submit(page,'Текст\n#тег',slot)
    assert page.evaluate('window.clicked||0')==0


def test_prepare_populates_caption_without_submitting(page,tmp_path):
    page.set_content('<input type="file"><span>Uploaded（1MB）</span>'+HTML)
    video=tmp_path/'clip.mp4';video.write_bytes(b'local test')
    prepare_form(page,video,'Текст\n#тег',datetime.fromisoformat('2027-01-02T09:00:00+00:00'))
    assert page.locator('input[value="schedule"]').is_checked()
    assert page.evaluate('window.clicked||0')==0


def test_unconfirmed_click_raises_without_retry(page):
    slot=datetime.fromisoformat('2027-01-02T09:00:00+00:00');set_schedule(page,slot)
    page.locator('[data-e2e=post_video_button]').evaluate("el=>el.onclick=()=>window.clicked=(window.clicked||0)+1")
    with pytest.raises(ValueError,match='не подтвердил'): submit(page,'Текст\n#тег',slot,confirmation_timeout_ms=200)
    assert page.evaluate('window.clicked')==1


def test_unconfirmed_dialog_is_reported_without_second_click(page):
    slot=datetime.fromisoformat('2027-01-02T09:00:00+00:00');set_schedule(page,slot)
    page.locator('[data-e2e=post_video_button]').evaluate("el=>el.onclick=()=>{window.clicked=(window.clicked||0)+1;let d=document.createElement('div');d.setAttribute('role','dialog');d.innerText='Confirmation required';document.body.appendChild(d)}")
    with pytest.raises(ValueError,match='открыл диалог'): submit(page,'Текст\n#тег',slot,confirmation_timeout_ms=200)
    assert page.evaluate('window.clicked')==1


def test_privacy_consent_is_reported_without_clicking_agree(page):
    slot=datetime.fromisoformat('2027-01-02T09:00:00+00:00'); set_schedule(page,slot)
    page.locator('[data-e2e=post_video_button]').evaluate("""el => el.onclick = () => {
      window.clicked=(window.clicked||0)+1;
      let d=document.createElement('div'); d.setAttribute('role','dialog');
      d.innerHTML='<p>Ready to post. Information about faces and voices</p><button onclick="window.agreed=true">Agree and continue</button>';
      document.body.appendChild(d);
    }""")
    with pytest.raises(ValueError,match='согласие на обработку'):
        submit(page,'Текст\n#тег',slot,confirmation_timeout_ms=200)
    assert page.evaluate('window.clicked')==1
    assert page.evaluate('window.agreed||false') is False


def test_explicit_consent_only_for_matching_dialog(page,monkeypatch):
    monkeypatch.setenv('TIKTOK_FACE_VOICE_CONSENT','1')
    slot=datetime.fromisoformat('2027-01-02T09:00:00+00:00'); set_schedule(page,slot)
    page.locator('[data-e2e=post_video_button]').evaluate("""el => el.onclick = () => {
      window.clicked=(window.clicked||0)+1;
      let d=document.createElement('div'); d.setAttribute('role','dialog');
      d.innerHTML='<p>Ready to post. Information about faces and voices</p><button>Agree and continue</button>';
      d.querySelector('button').onclick=()=>{window.agreed=true;d.remove();document.getElementById('result').textContent='Your video has been scheduled'};
      document.body.appendChild(d);
    }""")
    assert submit(page,'Текст\n#тег',slot,confirmation_timeout_ms=1000)
    assert page.evaluate('window.clicked')==1 and page.evaluate('window.agreed') is True

def test_explicit_consent_does_not_accept_other_dialog(page,monkeypatch):
    monkeypatch.setenv('TIKTOK_FACE_VOICE_CONSENT','1')
    slot=datetime.fromisoformat('2027-01-02T09:00:00+00:00'); set_schedule(page,slot)
    page.locator('[data-e2e=post_video_button]').evaluate("""el => el.onclick = () => {
      let d=document.createElement('div'); d.setAttribute('role','dialog');
      d.innerHTML='<p>Another agreement</p><button onclick="window.agreed=true">Agree and continue</button>';
      document.body.appendChild(d);
    }""")
    with pytest.raises(ValueError,match='открыл диалог'):
        submit(page,'Текст\n#тег',slot,confirmation_timeout_ms=1000)
    assert page.evaluate('window.agreed||false') is False


def test_explicit_consent_accepts_unambiguous_nonbutton_label(page,monkeypatch):
    monkeypatch.setenv('TIKTOK_FACE_VOICE_CONSENT','1')
    slot=datetime.fromisoformat('2027-01-02T09:00:00+00:00'); set_schedule(page,slot)
    page.locator('[data-e2e=post_video_button]').evaluate("""el => el.onclick = () => {
      let d=document.createElement('div'); d.setAttribute('role','dialog');
      d.innerHTML='<p>Ready to post. Information about faces and voices</p><span>I agree and continue</span>';
      d.querySelector('span').onclick=()=>{window.agreed=true;d.remove();document.getElementById('result').textContent='Your video has been scheduled'};
      document.body.appendChild(d);
    }""")
    assert submit(page,'Текст\n#тег',slot,confirmation_timeout_ms=1000)
    assert page.evaluate('window.agreed') is True


def test_explicit_consent_accepts_continue_button_on_identified_notice(page,monkeypatch):
    monkeypatch.setenv('TIKTOK_FACE_VOICE_CONSENT','1')
    slot=datetime.fromisoformat('2027-01-02T09:00:00+00:00'); set_schedule(page,slot)
    page.locator('[data-e2e=post_video_button]').evaluate("""el => el.onclick = () => {
      let d=document.createElement('div'); d.setAttribute('role','dialog');
      d.innerHTML='<p>Ready to post. I agree to information about faces and voices</p><button>Back</button><button>Continue</button>';
      d.querySelectorAll('button')[1].onclick=()=>{window.agreed=true;d.remove();document.getElementById('result').textContent='Your video has been scheduled'};
      document.body.appendChild(d);
    }""")
    assert submit(page,'Текст\n#тег',slot,confirmation_timeout_ms=1000)
    assert page.evaluate('window.agreed') is True


def test_wait_for_checks_requires_completed_checks_and_rejects_issues(page):
    page.set_content('<div>Copyright check</div><div id="status">Checking in progress</div>')
    page.evaluate("setTimeout(()=>document.getElementById('status').textContent='No issues found',150)")
    wait_for_checks(page,timeout_ms=2000)
    page.locator('#status').inner_text()
    page.locator('#status').evaluate("el=>el.textContent='Issues found'")
    with pytest.raises(ValueError,match='проверок без замечаний'):
        wait_for_checks(page,timeout_ms=200)

def test_wait_for_checks_rejects_one_incomplete_or_failed_check(page):
    page.set_content('<div>Copyright check</div><div>No issues found</div><div>Checking in progress</div>')
    with pytest.raises(ValueError): wait_for_checks(page,timeout_ms=200)
    page.set_content('<div>Copyright check</div><div>No issues found</div><div>Issues found</div>')
    with pytest.raises(ValueError): wait_for_checks(page,timeout_ms=200)


def test_wait_for_checks_accepts_content_check_variant(page):
    page.set_content('<div>Checks</div><div>Content check</div><div>No issues found</div>')
    wait_for_checks(page,timeout_ms=1000)
    page.set_content('<div>Checks</div><div>Content check</div><div>Checking in progress</div>')
    with pytest.raises(ValueError): wait_for_checks(page,timeout_ms=200)

def test_submit_marks_boundary_immediately_before_single_click(page):
    slot=datetime.fromisoformat('2027-01-02T09:00:00+00:00');set_schedule(page,slot)
    calls=[]
    assert submit(page,'Текст\n#тег',slot,on_submit=lambda:calls.append('about-to-submit'))
    assert calls==['about-to-submit'] and page.evaluate('window.clicked')==1

def test_submit_does_not_mark_boundary_when_guard_fails(page):
    slot=datetime.fromisoformat('2027-01-02T09:00:00+00:00');set_schedule(page,slot)
    calls=[]
    with pytest.raises(ValueError):submit(page,'wrong',slot,on_submit=lambda:calls.append('submitted'))
    assert not calls and page.evaluate('window.clicked||0')==0

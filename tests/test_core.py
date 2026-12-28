from datetime import datetime, timedelta, timezone
import pytest
from tiktok_auto.core import AmbiguousVideo, Store, latest_video, next_slot, MOSCOW
from tiktok_auto.weeek import Weeek
import httpx


def test_latest_video_and_ambiguity():
    comments=[{'id':1,'createdAt':'2026-01-01T10:00:00Z','attachments':[{'name':'one.mp4'}]},
              {'id':2,'createdAt':'2026-01-02T10:00:00Z','attachments':[]},
              {'id':3,'createdAt':'2026-01-03T10:00:00Z','attachments':[{'mimeType':'video/mp4','id':'v'}]}]
    assert latest_video(comments)[0]['id']==3
    comments[-1]['attachments'].append({'name':'other.mov'})
    with pytest.raises(AmbiguousVideo): latest_video(comments)
    assert latest_video([]) is None

def test_slot_moscow_occupied_and_tomorrow():
    now=datetime.fromisoformat('2026-01-01T16:00:00+00:00')
    occupied=[datetime.fromisoformat('2026-01-01T20:00:00+03:00')]
    slot=next_slot(now,occupied)
    assert slot.isoformat()=='2026-01-02T08:00:00+03:00'
    assert slot.astimezone(timezone.utc).isoformat()=='2026-01-02T05:00:00+00:00'
    with pytest.raises(ValueError): next_slot(datetime(2026,1,1),[])

def test_state_prevents_duplicate_and_requires_two_confirmations(tmp_path):
    db=Store(tmp_path/'db')
    now=datetime.fromisoformat('2026-01-01T00:00:00+00:00')
    slot=db.enqueue('1','2','3','/a',now)
    assert db.enqueue('1','different','different','/b',now)==slot
    db.begin_upload('1','account1')
    db.recover()
    with pytest.raises(ValueError): db.begin_upload('1','account1')
    db.confirm('1','account1','published','post1')
    assert not db.ready_to_move('1')
    db.begin_upload('1','account2'); db.mark_uncertain('1','account2','verify')
    assert not db.ready_to_move('1')
    db.confirm('1','account2','scheduled','post2')
    assert db.ready_to_move('1')
    db.mark_moved('1')
    db.confirm('1','account2','published','post2')
    assert db.ready_to_move('1')
    db.close()

def test_scheduled_in_both_accounts_is_ready_to_move(tmp_path):
    db=Store(tmp_path/'db')
    db.enqueue('1','2','3','/a',datetime.fromisoformat('2026-01-01T00:00:00+00:00'))
    for account in ('account1','account2'):
        db.begin_upload('1',account)
        db.mark_uncertain('1',account,'verify')
        db.confirm('1',account,'scheduled',account)
    assert db.ready_to_move('1')
    db.mark_moved('1')
    assert all(r['moved'] for r in db.list())
    db.close()

def test_weeek_comment_pagination():
    def respond(request):
        n=int(request.url.params['offset'])
        return httpx.Response(200,json={'comments':[{'id':n+1}], 'hasMore':n==0})
    api=Weeek('token',transport=httpx.MockTransport(respond))
    assert [c['id'] for c in api.comments(5)]==[1,2]
    api.close()

def test_looping_pagination_stops():
    api=Weeek('token',transport=httpx.MockTransport(lambda req:httpx.Response(200,json={'comments':[{'id':1}],'hasMore':True})))
    with pytest.raises(ValueError): api.comments(5)
    api.close()

def test_cookie_export_separates_domains_and_requires_session(tmp_path):
    from tiktok_auto.login import export_cookies
    import http.cookiejar
    path=tmp_path/'cookies.txt'
    with pytest.raises(ValueError): export_cookies([],path)
    export_cookies([{'name':'sessionid','value':'session-value','domain':'.tiktok.com','path':'/','secure':True}, {'name':'sessionid','value':'foreign','domain':'example.com'}],path)
    jar=http.cookiejar.MozillaCookieJar(str(path)); jar.load(ignore_discard=True,ignore_expires=True)
    assert [(c.domain,c.value) for c in jar]==[('.tiktok.com','session-value')]
    assert path.stat().st_mode & 0o077 == 0

def test_library_uses_host_local_time(monkeypatch):
    import os, time
    from tiktok_auto.core import uploader_local_time
    if not hasattr(time,'tzset'): pytest.skip('tzset unavailable')
    old=os.environ.get('TZ')
    try:
        monkeypatch.setenv('TZ','Asia/Barnaul'); time.tzset()
        slot=datetime.fromisoformat('2026-01-01T05:00:00+00:00')
        assert uploader_local_time(slot)==datetime(2026,1,1,12,0)
        import pytz
        assert uploader_local_time(slot).astimezone(pytz.UTC)==slot
    finally:
        if old is None: os.environ.pop('TZ',None)
        else: os.environ['TZ']=old
        time.tzset()

def test_resolve_ui_video_against_real_weeek_structure():
    from tiktok_auto.weeek_browser import resolve_video
    comments=[{'id':65,'createdAt':'2026-12-15T20:03:23Z'}, {'id':81,'createdAt':'2026-12-16T19:34:00Z'}, {'id':90,'createdAt':'2026-12-17T19:34:00Z'}]
    attachments=[{'id':'a3782a2b-0000-0000-0000-000000000000'},{'id':'a37a22ab-0000-0000-0000-000000000000'}]
    prefix='https://api.weeek.net/ws/1017941/files/'
    observed={'65':[prefix+attachments[0]['id']],'81':[prefix+attachments[1]['id']],'90':[]}
    assert resolve_video(comments,attachments,observed,1017941)==(81,attachments[1])
    with pytest.raises(ValueError): resolve_video(comments,attachments,{'65':[]},1017941)
    with pytest.raises(ValueError): resolve_video(comments,attachments,{**observed,'999':[]},1017941)
    observed['81'].append(prefix+attachments[0]['id'])
    with pytest.raises(AmbiguousVideo): resolve_video(comments,attachments,observed,1017941)

def test_read_session_cookie_has_no_expiry_zero(tmp_path):
    from tiktok_auto.login import export_cookies, read_cookies
    path=tmp_path/'cookies.txt'
    export_cookies([{'name':'sessionid','value':'session-value','domain':'.tiktok.com','path':'/','secure':True}],path)
    assert read_cookies(path)==[{'name':'sessionid','value':'session-value','domain':'.tiktok.com','path':'/','secure':True}]

def test_latest_attachment_uses_file_timestamp_not_comments_or_order():
    from tiktok_auto.attachment_match import latest_attachment
    def video(id, ts): return {'id':id,'createdAt':ts,'url':'https://api.weeek.net/file','size':20,'name':'file.mp4'}
    old=video('old','2026-12-15T20:03:22+00:00'); new=video('new','2026-12-16T19:33:55+00:00')
    assert latest_attachment([new, {'name':'image.png'}, old]) == new
    assert latest_attachment([]) is None
    with pytest.raises(AmbiguousVideo): latest_attachment([old,new,video('other',new['createdAt'])])
    with pytest.raises(ValueError): latest_attachment([video('bad','2026-12-16T19:33:55')])


def test_refresh_video_only_before_either_account_attempted(tmp_path):
    db=Store(tmp_path/'db')
    db.enqueue('1','old-comment','old','old.mp4',datetime.now(timezone.utc))
    db.refresh_video('1','new','new.mp4')
    assert {row['video_id'] for row in db.list()} == {'new'}
    db.begin_upload('1','account1')
    with pytest.raises(ValueError,match='после начала'): db.refresh_video('1','later','later.mp4')
    assert {row['video_id'] for row in db.list()} == {'new'}
    db.close()


def test_headless_browser_options(monkeypatch):
    from tiktok_auto.uploader import browser_options
    monkeypatch.setenv('TIKTOK_BROWSER','chromium'); monkeypatch.setenv('TIKTOK_HEADLESS','1')
    assert browser_options()=={'browser':'chromium','headless':True}
    monkeypatch.setenv('TIKTOK_HEADLESS','maybe')
    with pytest.raises(ValueError): browser_options()

def test_move_only_from_ready_and_verify():
    cfg={'project_id':4,'ready_board_id':12,'ready_column_id':48,'published_column_id':36}
    loc={'projectId':4,'boardId':12,'boardColumnId':48}
    calls=[]
    def respond(req):
        calls.append(req.method)
        if req.method=='POST':
            assert req.url.path.endswith('/locations')
            loc['boardColumnId']=36
            return httpx.Response(204)
        return httpx.Response(200,json={'task':{'locations':[dict(loc)]}})
    api=Weeek('token',transport=httpx.MockTransport(respond))
    api.move_published(100,cfg)
    assert calls==['GET','POST','GET']
    api.move_published(100,cfg)
    assert calls[-1]=='GET'
    loc['boardColumnId']=47
    with pytest.raises(ValueError): api.move_published(100,cfg)
    api.close()

def test_replan_expired_only_before_either_attempt(tmp_path):
    db=Store(tmp_path/'db')
    now=datetime.fromisoformat('2026-01-01T00:00:00+00:00')
    original=datetime.fromisoformat(db.enqueue('1','2','3','/a',now))
    later=original+timedelta(hours=1)
    changed=db.replan_if_expired('1',later)
    assert changed>later and changed!=original
    db.begin_upload('1','account1')
    with pytest.raises(ValueError): db.replan_if_expired('1',changed+timedelta(hours=1))
    db.close()

def test_preflight_rejects_moved_or_changed_video(tmp_path, monkeypatch):
    from tiktok_auto.preflight import verify_job
    import tiktok_auto.preflight as preflight
    monkeypatch.setattr(preflight,'select_comment_video',lambda api,cfg,task_id,task:(81,task['attachments'][0]))
    cfg={'project_id':4,'ready_board_id':12,'ready_column_id':48}
    loc={'projectId':4,'boardId':12,'boardColumnId':48}
    attachment={'id':'abc','creatorId':'a','createdAt':'2026-01-01T10:00:00Z','url':'https://api.weeek.net/file','size':4,'name':'video.mp4'}
    comment={'id':81,'authorId':'a','createdAt':'2026-01-01T10:00:05Z'}
    def respond(req):
        if req.url.path.endswith('/comments'): return httpx.Response(200,json={'comments':[comment],'hasMore':False})
        return httpx.Response(200,json={'task':{'locations':[dict(loc)],'attachments':[dict(attachment)]}})
    api=Weeek('token',transport=httpx.MockTransport(respond))
    video=tmp_path/'video.mp4'; video.write_bytes(b'1234')
    row={'task_id':'100','comment_id':'81','video_id':'abc','video_path':str(video)}
    verify_job(api,cfg,row)
    loc['boardColumnId']=36
    with pytest.raises(ValueError): verify_job(api,cfg,row)
    loc['boardColumnId']=48
    attachment['id']='other'
    with pytest.raises(ValueError): verify_job(api,cfg,row)
    api.close()

def test_download_rejects_bad_file_identifier():
    from tiktok_auto.weeek_browser import download_video
    with pytest.raises(ValueError,match='ID вложения'):
        download_video(None,{'id':'../../evil','url':'https://api.weeek.net/ws/1/files/../../evil','size':1},1,'/tmp/evil')

def test_uploader_closes_and_suppresses_cookie_logging(capsys):
    from tiktok_auto.uploader import submit_video
    seen={}
    class FakeUploader:
        def __init__(self, cookies_list):
            print('secret',cookies_list[0]['value'])
        def upload_video(self, path, description, schedule):
            seen['caption']=description; return False
        def close(self): seen['closed']=True
    result=submit_video([{'value':'secret-value'}],'video.mp4','текст',datetime.fromisoformat('2026-01-01T10:00:00+00:00'),factory=FakeUploader)
    assert result is False and seen=={'caption':'текст','closed':True}
    assert 'secret' not in capsys.readouterr().out

def test_worker_blocks_repeat_after_uncertain_result(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from tiktok_auto.worker import run
    from tiktok_auto.login import export_cookies
    import tiktok_auto.worker as worker
    root=tmp_path/'state'
    for i in (1,2):
        export_cookies([{'name':'sessionid','value':f'session{i}','domain':'.tiktok.com'}],root/'cookies'/f'account{i}.txt')
    db=Store(root/'queue.sqlite3')
    db.enqueue('1','2','3','/video',datetime.now(timezone.utc))
    db.close()
    commands=[]
    def fake_run(args,check):
        command=args[args.index('--config')+2]
        commands.append(command)
        if command=='upload':
            task,account=args[-2:]
            current=Store(root/'queue.sqlite3')
            current.begin_upload(task,account); current.mark_uncertain(task,account,'verify'); current.close()
        return SimpleNamespace(returncode=0)
    monkeypatch.setattr(worker.subprocess,'run',fake_run)
    import tiktok_auto.cli as cli_module
    monkeypatch.setattr(cli_module,'client',lambda cfg:SimpleNamespace(close=lambda:None))
    monkeypatch.setattr(worker,'select_ready_task',lambda api,cfg,rows:next((r['task_id'] for r in rows if r['status']=='pending'),None))
    monkeypatch.setattr(worker,'read_inventory',lambda path:None)
    monkeypatch.setattr(worker,'reconcile_account',lambda *args:None)
    monkeypatch.setattr(worker,'choose_safe_slot',lambda db,cfg,task,invs,now:now+timedelta(days=1))
    cfg={'state_dir':str(root),'times':['08:00','12:00','20:00'],'caption':'test'}
    run(cfg,tmp_path/'config.json')
    assert commands.count('upload')==1
    run(cfg,tmp_path/'config.json')
    assert commands.count('upload')==1

def test_upload_guard_rejects_bad_caption_or_publish_button():
    from types import SimpleNamespace
    from tiktok_auto.upload_guard import guard_post
    events=[]
    class Element:
        def __init__(self, kind): self.kind=kind
        def wait_for(self,**kwargs): events.append(('wait',self.kind))
        def inner_text(self): return 'Неверное описание' if self.kind=='caption' else 'Запланировать'
        def is_enabled(self): return True
        def get_attribute(self,name): return 'false'
        def click(self): events.append(('click',self.kind))
    class Page:
        def locator(self,sel): return Element(sel.removeprefix('xpath='))
    config=SimpleNamespace(selectors=SimpleNamespace(upload=SimpleNamespace(process_confirmation='video',description='caption',post='post',post_confirmation='done')),explicit_wait=10)
    with pytest.raises(ValueError,match='Описание'): guard_post(Page(),'Ожидаемое описание',config)
    assert ('click','post') not in events
    class WrongButton(Element):
        def inner_text(self): return 'Ожидаемое описание' if self.kind=='caption' else 'Опубликовать'
    class WrongPage:
        def locator(self,sel): return WrongButton(sel.removeprefix('xpath='))
    with pytest.raises(ValueError,match='планирование'): guard_post(WrongPage(),'Ожидаемое описание',config)
    assert ('click','post') not in events

def test_upload_guard_submits_only_once():
    from types import SimpleNamespace
    from tiktok_auto.upload_guard import guard_post
    events=[]
    class Element:
        def __init__(self,kind): self.kind=kind
        def wait_for(self,**kwargs): pass
        def inner_text(self): return 'Текст\n#тег' if self.kind=='caption' else 'Запланировать'
        def is_enabled(self): return True
        def get_attribute(self,name): return 'false'
        def click(self): events.append(self.kind)
    class Page:
        def locator(self,sel): return Element(sel.removeprefix('xpath='))
    config=SimpleNamespace(selectors=SimpleNamespace(upload=SimpleNamespace(process_confirmation='video',description='caption',post='post',post_confirmation='done')),explicit_wait=10)
    guard_post(Page(),'Текст\n#тег',config)
    assert events==['post']

def test_studio_session_redirect_does_not_count_as_login():
    from tiktok_auto.uploader import require_studio, StudioUnavailable
    class Page:
        url='https://www.tiktok.com/login'
        def goto(self,*args,**kwargs): pass
        def locator(self,*args): raise AssertionError('login page should be rejected first')
    with pytest.raises(StudioUnavailable,match='перенаправил на вход'): require_studio(Page())

def test_upload_only_marks_started_after_preflight():
    from tiktok_auto.uploader import submit_video
    seen=[]
    class FakeUploader:
        def __init__(self, cookies_list): pass
        def upload_video(self,*args,**kwargs): seen.append('upload'); return True
        def close(self): seen.append('close')
    assert submit_video([], 'x', 'caption', datetime.now(timezone.utc), factory=FakeUploader,on_ready=lambda:seen.append('ready'))
    assert seen==['ready','upload','close']

def test_worker_stops_before_upload_if_second_account_unavailable(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from tiktok_auto.worker import run
    from tiktok_auto.login import export_cookies
    import tiktok_auto.worker as worker
    root=tmp_path/'state'
    for i in (1,2):
        export_cookies([{'name':'sessionid','value':f'session{i}','domain':'.tiktok.com'}],root/'cookies'/f'account{i}.txt')
    db=Store(root/'queue.sqlite3'); db.enqueue('1','2','3','/video',datetime.now(timezone.utc)); db.close()
    commands=[]
    def fake_run(args,check):
        command=args[args.index('--config')+2]; commands.append(command)
        return SimpleNamespace(returncode=1 if command=='check-tiktok' and args[-1]=='account2' else 0)
    monkeypatch.setattr(worker.subprocess,'run',fake_run)
    import tiktok_auto.cli as cli_module
    monkeypatch.setattr(cli_module,'client',lambda cfg:SimpleNamespace(close=lambda:None))
    monkeypatch.setattr(worker,'select_ready_task',lambda api,cfg,rows:'1')
    monkeypatch.setattr(worker,'read_inventory',lambda path:None)
    monkeypatch.setattr(worker,'reconcile_account',lambda *args:None)
    with pytest.raises(ValueError,match='account2'): run({'state_dir':str(root),'times':['08:00','12:00','20:00'],'caption':'test'},tmp_path/'config.json')
    assert 'upload' not in commands
    db=Store(root/'queue.sqlite3'); assert {r['status'] for r in db.list()}=={'pending'}; db.close()


def test_daily_limit_three_even_if_config_has_extra_times():
    now=datetime.fromisoformat('2026-12-27T00:00:00+00:00')
    busy=[datetime.fromisoformat(s) for s in ('2026-12-27T08:00:00+03:00','2026-12-27T12:00:00+03:00','2026-12-27T20:00:00+03:00')]
    result=next_slot(now,busy,['08:00','12:00','16:00','20:00'])
    assert result.isoformat()=='2026-12-28T08:00:00+03:00'


def test_daily_limit_counts_utc_instants_in_moscow_day():
    now=datetime.fromisoformat('2026-12-27T00:00:00+00:00')
    busy=[datetime.fromisoformat(s) for s in ('2026-12-26T22:00:00+00:00','2026-12-27T05:00:00+00:00','2026-12-27T09:00:00+00:00')]
    result=next_slot(now,busy)
    assert result.isoformat()=='2026-12-28T08:00:00+03:00'


def test_worker_skips_stale_queued_tasks_but_keeps_later_valid_task(monkeypatch):
    from tiktok_auto.worker import select_ready_task
    import tiktok_auto.preflight as preflight
    calls=[]
    def verify(api,cfg,row):
        calls.append(row['task_id'])
        if row['task_id'] in ('removed','ambiguous'):
            raise ValueError('not eligible')
    monkeypatch.setattr(preflight,'verify_job',verify)
    rows=[{'task_id':'removed','status':'pending'}, {'task_id':'removed','status':'pending'},
          {'task_id':'ambiguous','status':'pending'}, {'task_id':'good','status':'pending'}]
    assert select_ready_task(None,{},rows)=='good'
    assert calls==['removed','ambiguous','good']

def test_worker_does_not_hide_connectivity_failures(monkeypatch):
    from tiktok_auto.worker import select_ready_task
    import tiktok_auto.preflight as preflight
    import httpx
    def fail(api,cfg,row): raise httpx.ConnectError('offline')
    monkeypatch.setattr(preflight,'verify_job',fail)
    with pytest.raises(httpx.ConnectError):
        select_ready_task(None,{},[{'task_id':'1','status':'pending'}])


def test_retry_requires_audited_absence_and_never_resets_confirmed_post(tmp_path):
    db=Store(tmp_path/'queue.sqlite3'); now=datetime.fromisoformat('2026-12-27T00:00:00+00:00')
    db.enqueue('1','2','3','/video',now); db.begin_upload('1','account1'); db.mark_uncertain('1','account1','unknown')
    with pytest.raises(ValueError): db.retry_after_verified_absence('1','account1','',now)
    assert db.list()[0]['status']=='uncertain'
    db.retry_after_verified_absence('1','account1','Проверен список Studio',now)
    assert db.list()[0]['status']=='pending'
    audit=db.db.execute('SELECT event,evidence FROM post_audit').fetchall()
    assert len(audit)==1 and audit[0]['event']=='verified_absent_retry'
    db.begin_upload('1','account1'); db.mark_uncertain('1','account1','unknown'); db.confirm('1','account1','scheduled','post1')
    with pytest.raises(ValueError): db.retry_after_verified_absence('1','account1','проверено',now)
    assert len(db.db.execute('SELECT id FROM post_audit').fetchall())==1
    db.close()

def test_retry_rejects_unresolved_other_account_and_expired_confirmed_slot(tmp_path):
    db=Store(tmp_path/'queue.sqlite3'); now=datetime.fromisoformat('2026-12-27T00:00:00+00:00')
    slot=datetime.fromisoformat(db.enqueue('1','2','3','/video',now))
    for account in ('account1','account2'):
        db.begin_upload('1',account); db.mark_uncertain('1',account,'unknown')
    with pytest.raises(ValueError,match='второго аккаунта'):
        db.retry_after_verified_absence('1','account1','проверено',now)
    db.confirm('1','account2','scheduled','post2')
    with pytest.raises(ValueError,match='время второго аккаунта|Время второго аккаунта'):
        db.retry_after_verified_absence('1','account1','проверено',slot)
    assert db.list()[0]['status']=='uncertain'
    assert not db.db.execute('SELECT id FROM post_audit').fetchall()
    db.close()


def test_worker_rejects_same_account_even_with_different_session_cookies():
    from tiktok_auto.worker import ensure_distinct_cookie_accounts
    def cookies(sid,uid):
        return [{'name':'sessionid','value':sid},{'name':'uid_tt','value':uid}]
    with pytest.raises(ValueError,match='одному аккаунту'):
        ensure_distinct_cookie_accounts([cookies('session-a','same-user'),cookies('session-b','same-user')])
    ensure_distinct_cookie_accounts([cookies('session-a','user-a'),cookies('session-b','user-b')])
    # Absence of optional identifiers must not be interpreted as proof of identity.
    ensure_distinct_cookie_accounts([[{'name':'sessionid','value':'session-a'}],[{'name':'sessionid','value':'session-b'}]])

def test_worker_rejects_ambiguous_session_cookies():
    from tiktok_auto.worker import ensure_distinct_cookie_accounts
    with pytest.raises(ValueError,match='Неоднозначные'):
        ensure_distinct_cookie_accounts([[{'name':'sessionid','value':'a'},{'name':'sessionid','value':'b'}], [{'name':'sessionid','value':'c'}]])


def test_preflight_rejects_changed_comment_even_when_video_id_matches(tmp_path,monkeypatch):
    import tiktok_auto.preflight as preflight
    video=tmp_path/'v.mp4';video.write_bytes(b'1234')
    class Response:
        def raise_for_status(self): pass
        def json(self): return {'task':{'locations':[{'projectId':4,'boardId':12,'boardColumnId':48}]}}
    from types import SimpleNamespace
    api=SimpleNamespace(client=SimpleNamespace(get=lambda url:Response()))
    monkeypatch.setattr(preflight,'select_comment_video',lambda *args:(82,{'id':'same','size':4}))
    row={'task_id':'1','comment_id':'81','video_id':'same','video_path':str(video)}
    with pytest.raises(ValueError,match='изменилось'):preflight.verify_job(api,{'project_id':4,'ready_board_id':12,'ready_column_id':48},row)


def test_comment_selection_rejects_tied_video_timestamps():
    from tiktok_auto.weeek_browser import resolve_video
    comments=[{'id':1,'createdAt':'2026-12-28T12:00:00Z'},
              {'id':2,'createdAt':'2026-12-28T15:00:00+03:00'}]
    files=[{'id':'aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa'},
           {'id':'bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb'}]
    prefix='https://api.weeek.net/ws/123/files/'
    sources={'1':[prefix+files[0]['id']],'2':[prefix+files[1]['id']]}
    with pytest.raises(AmbiguousVideo,match='одинаковое время'):
        resolve_video(comments,files,sources,123)
    sources['2']=[]
    assert resolve_video(comments,files,sources,123)==(1,files[0])

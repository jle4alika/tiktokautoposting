"""Read attachment identities from the WEEEK task UI, without guessing by date."""
from pathlib import Path
from urllib.parse import urlparse
import os
import re
import httpx
from .core import AmbiguousVideo

ALLOWED_STORAGE = {'prod-private.s3.ru-1.storage.selcloud.ru'}


def resolve_video(comments, attachments, observed, workspace_id):
    """Associate UI video elements with API attachments and comments by stable IDs."""
    from datetime import datetime
    files = {str(f.get('id')): f for f in attachments if f.get('id')}
    dated = []
    for c in comments:
        cid=str(c.get('id',''))
        if not cid.isdecimal() or cid not in observed: raise ValueError('Не все комментарии отображены в WEEEK; автоматический выбор невозможен')
        stamp=datetime.fromisoformat(c['createdAt'].replace('Z','+00:00'))
        if stamp.tzinfo is None: raise ValueError('У комментария нет часового пояса')
        dated.append((stamp,int(cid),observed[cid]))
    if set(observed)!={str(c.get('id','')) for c in comments}:
        raise ValueError('Список комментариев WEEEK не совпадает с API')
    with_video=[item for item in dated if item[2]]
    if not with_video: return None
    newest=max(item[0] for item in with_video)
    selected=[item for item in with_video if item[0]==newest]
    if len(selected)!=1:
        raise AmbiguousVideo('Несколько комментариев с видео имеют одинаковое время')
    for _, cid, sources in selected:
        if len(sources)>1: raise AmbiguousVideo(f'В комментарии {cid} несколько видео')
        u=urlparse(sources[0])
        match=re.fullmatch(r'/ws/(\d+)/files/([a-fA-F0-9-]+)',u.path)
        if u.scheme!='https' or u.hostname!='api.weeek.net' or not match or match[1]!=str(workspace_id):
            raise ValueError('Неизвестный адрес видео в WEEEK')
        fid=match[2]
        if fid not in files: raise ValueError('Видео комментария отсутствует в данных вложений задачи')
        return cid, files[fid]
    return None



def select_comment_video(api,cfg,task_id,task):
    """Use comment UI identity and API metadata; never guess associations from timestamps."""
    comments=api.comments(task_id)
    if not comments: return None
    observed=read_comments_from_ui(Path(cfg.get('state_dir','state')),cfg['workspace_id'],task_id)
    return resolve_video(comments,task.get('attachments',[]),observed,cfg['workspace_id'])

def browser_login(root):
    from playwright.sync_api import sync_playwright
    profile=Path(root)/'profiles'/'weeek'
    profile.mkdir(parents=True,exist_ok=True,mode=0o700)
    with sync_playwright() as pw:
        ctx=pw.chromium.launch_persistent_context(str(profile),headless=False)
        try:
            page=ctx.pages[0] if ctx.pages else ctx.new_page()
            page.goto('https://app.weeek.net/',wait_until='domcontentloaded',timeout=60000)
            print('Войдите в WEEEK в браузере, затем вернитесь в терминал.')
            input('После входа нажмите Enter: ')
            if page.is_closed() or '/welcome' in page.url or '/login' in page.url:
                raise ValueError('Вход WEEEK не подтверждён')
            print('Профиль браузера сохранён.')
        finally: ctx.close()


def read_comments_from_ui(root, workspace_id, task_id):
    from playwright.sync_api import sync_playwright
    profile=Path(root)/'profiles'/'weeek'
    if not profile.exists(): raise ValueError('Сначала выполните weeek-tiktok login-weeek')
    if not str(workspace_id).isdecimal() or not str(task_id).isdecimal(): raise ValueError('Некорректный ID')
    with sync_playwright() as pw:
        ctx=pw.chromium.launch_persistent_context(str(profile),headless=True)
        try:
            page=ctx.pages[0] if ctx.pages else ctx.new_page()
            page.goto(f'https://app.weeek.net/ws/{workspace_id}/task/{task_id}',wait_until='domcontentloaded',timeout=60000)
            page.wait_for_selector('[id^="task-comment-"]',timeout=30000)
            return page.locator('[id^="task-comment-"]').evaluate_all('nodes => Object.fromEntries(nodes.map(n => [n.id.replace("task-comment-", ""), Array.from(n.querySelectorAll("video")).map(v => v.getAttribute("src") || v.currentSrc)]))')
        finally: ctx.close()


def download_video(api, attachment, workspace_id, path):
    """Authenticate only to WEEEK and follow only its expected storage redirect."""
    fid=str(attachment['id'])
    if not re.fullmatch(r'[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}',fid): raise ValueError('Некорректный ID вложения')
    u=urlparse(attachment['url'])
    if u.scheme!='https' or u.hostname!='api.weeek.net' or u.username or u.password or u.port not in (None,443) or u.path!=f'/ws/{workspace_id}/files/{fid}': raise ValueError('Неожиданный адрес вложения')
    expected=int(attachment['size'])
    if expected<=0 or expected>1024*1024*1024: raise ValueError('Некорректный размер вложения')
    resp=api.client.get(attachment['url'],follow_redirects=False)
    if resp.status_code!=303: raise ValueError(f'WEEEK вернул HTTP {resp.status_code} вместо ссылки на файл')
    target=resp.headers.get('location','')
    storage=urlparse(target)
    if storage.scheme!='https' or storage.hostname not in ALLOWED_STORAGE or storage.username or storage.password or storage.port not in (None,443): raise ValueError('Неизвестное хранилище WEEEK')
    dest=Path(path); dest.parent.mkdir(parents=True,exist_ok=True,mode=0o700)
    tmp=dest.with_suffix(dest.suffix+'.part')
    try:
        with httpx.stream('GET',target,timeout=60,follow_redirects=False) as response:
            response.raise_for_status()
            if response.status_code!=200: raise ValueError('Неожиданное перенаправление хранилища')
            count=0
            with open(tmp,'wb') as out:
                os.chmod(tmp,0o600)
                for chunk in response.iter_bytes():
                    count+=len(chunk)
                    if count>expected: raise ValueError('Размер видео превышает ожидаемый')
                    out.write(chunk)
        if count!=expected: raise ValueError('Видео скачано не полностью')
        tmp.replace(dest)
    finally: tmp.unlink(missing_ok=True)
    return dest

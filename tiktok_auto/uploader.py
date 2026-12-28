"""TikTok session checks and guarded third-party uploader integration."""
from contextlib import redirect_stdout, redirect_stderr
from urllib.parse import urlsplit
import os
from pathlib import Path
from datetime import datetime, timezone
from .core import uploader_local_time

STUDIO_UPLOAD='https://www.tiktok.com/tiktokstudio/upload'

class StudioUnavailable(ValueError):
    pass

def require_studio(page):
    """Check real Studio access, not merely the presence of a session cookie."""
    page.goto(STUDIO_UPLOAD,wait_until='domcontentloaded',timeout=45000)
    location=urlsplit(page.url)
    if location.hostname not in ('www.tiktok.com','tiktok.com') or location.path.startswith('/login'):
        raise StudioUnavailable('TikTok перенаправил на вход: сессия не открывает Studio')
    try:
        page.locator('input[type=file]').first.wait_for(state='attached',timeout=20000)
    except Exception:
        if urlsplit(page.url).path.startswith('/login'):
            raise StudioUnavailable('TikTok перенаправил на вход: сессия не открывает Studio') from None
        raise StudioUnavailable('Страница загрузки TikTok Studio не готова; проверьте сессию и интерфейс') from None
    if urlsplit(page.url).path.startswith('/login'):
        raise StudioUnavailable('TikTok перенаправил на вход: сессия не открывает Studio')


def browser_options():
    browser = os.environ.get('TIKTOK_BROWSER', 'chrome')
    headless = os.environ.get('TIKTOK_HEADLESS', '0')
    if browser not in ('chrome', 'chromium') or headless not in ('0', '1'):
        raise ValueError('Укажите TIKTOK_BROWSER=chrome или chromium и TIKTOK_HEADLESS=0 или 1')
    return {'browser': browser, 'headless': headless == '1'}


def check_session(cookies, factory=None):
    factory_is_default = factory is None
    if factory is None:
        from tiktok_uploader.upload import TikTokUploader
        factory=TikTokUploader
    with open(os.devnull,'w') as silent, redirect_stdout(silent), redirect_stderr(silent):
        uploader=factory(cookies_list=cookies, **(browser_options() if factory_is_default else {}))
        try: require_studio(uploader.page)
        finally: uploader.close()


def submit_video(cookies, path, caption, slot, factory=None, on_ready=None, on_submit=None):
    if factory is None:
        from playwright.sync_api import sync_playwright
        from .studio import prepare_form, submit
        options=browser_options()
        launch={'headless':options['headless']}
        if options['browser']=='chrome': launch['channel']='chrome'
        with sync_playwright() as pw:
            browser=pw.chromium.launch(**launch)
            ctx=browser.new_context(locale='en-US',timezone_id='Europe/Moscow')
            try:
                adapted=[]
                for cookie in cookies:
                    item=dict(cookie)
                    if 'expiry' in item: item['expires']=item.pop('expiry')
                    adapted.append(item)
                ctx.add_cookies(adapted)
                page=ctx.new_page()
                require_studio(page)
                if on_ready is not None: on_ready()
                try:
                    prepare_form(page,path,caption,slot)
                    return submit(page,caption,slot,on_submit=on_submit)
                except Exception:
                    # Keep diagnostics private and never replace the original error.
                    try:
                        directory=Path('state/diagnostics')
                        directory.mkdir(parents=True,exist_ok=True,mode=0o700)
                        stamp=datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%f')
                        image=page.screenshot(full_page=True,timeout=10000)
                        fd=os.open(directory/f'studio-{stamp}.png',os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
                        with os.fdopen(fd,'wb') as out: out.write(image)
                    except Exception:
                        pass
                    raise
            finally:
                ctx.close(); browser.close()
    module=None
    factory_is_default = False
    if factory is None:
        import tiktok_uploader.upload as module
        factory=module.TikTokUploader
    with open(os.devnull,'w') as silent, redirect_stdout(silent), redirect_stderr(silent):
        uploader=factory(cookies_list=cookies, **(browser_options() if factory_is_default else {}))
        original=None
        old_path=None
        try:
            if module is not None:
                from .upload_guard import guard_post
                # The bundled version targets an obsolete creator-center URL.
                old_path=module.config.paths.upload
                module.config.paths.upload=STUDIO_UPLOAD
                original=module._post_video
                module._post_video=lambda page: guard_post(page,caption,module.config)
                require_studio(uploader.page)
            if on_ready is not None: on_ready()
            return uploader.upload_video(path,description=caption,schedule=uploader_local_time(slot)) is True
        finally:
            if original is not None: module._post_video=original
            if old_path is not None: module.config.paths.upload=old_path
            uploader.close()

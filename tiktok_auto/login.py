"""Interactive TikTok sign-in. Credentials are entered only in the browser."""
from pathlib import Path
import http.cookiejar
import os
import tempfile


def export_cookies(cookies, destination):
    """Export TikTok cookies in the Netscape format used by tiktok-uploader."""
    relevant = [c for c in cookies if c.get('domain', '').lstrip('.').lower() in ('tiktok.com', 'www.tiktok.com') or c.get('domain', '').lower().endswith('.tiktok.com')]
    if not any(c.get('name') == 'sessionid' and c.get('value') for c in relevant):
        raise ValueError('Сессия TikTok не найдена: завершите вход в браузере')
    dest=Path(destination)
    dest.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd, name = tempfile.mkstemp(prefix='.cookies-', dir=dest.parent)
    os.close(fd)
    jar=http.cookiejar.MozillaCookieJar(name)
    try:
        for c in relevant:
            domain=c['domain']
            expires=c.get('expires', -1)
            expires=int(expires) if expires and expires > 0 else None
            jar.set_cookie(http.cookiejar.Cookie(version=0, name=c['name'], value=c['value'], port=None, port_specified=False, domain=domain, domain_specified=bool(domain), domain_initial_dot=domain.startswith('.'), path=c.get('path','/'), path_specified=True, secure=bool(c.get('secure')), expires=expires, discard=expires is None, comment=None, comment_url=None, rest={'HttpOnly':None} if c.get('httpOnly') else {}, rfc2109=False))
        jar.save(ignore_discard=True,ignore_expires=True)
        os.chmod(name,0o600)
        os.replace(name,dest)
    finally:
        Path(name).unlink(missing_ok=True)
    return dest


def login(account, root, credentials_file=None):
    from playwright.sync_api import sync_playwright
    root=Path(root)
    profile=root/'profiles'/account
    profile.mkdir(parents=True,exist_ok=True,mode=0o700)
    with sync_playwright() as pw:
        ctx=pw.chromium.launch_persistent_context(str(profile), headless=False)
        try:
            page=ctx.pages[0] if ctx.pages else ctx.new_page()
            if credentials_file:
                import json
                source=Path(credentials_file)
                credentials=json.loads(source.read_text(encoding='utf-8'))
                source.unlink()
                try:
                    page.goto('https://www.tiktok.com/login/phone-or-email/email',wait_until='domcontentloaded',timeout=60000)
                    from urllib.parse import urlparse
                    if urlparse(page.url).hostname not in ('tiktok.com','www.tiktok.com'):
                        raise ValueError('Неожиданный сайт входа')
                    page.locator('input[name="username"]').fill(credentials['username'],timeout=30000)
                    page.locator('input[type="password"]').fill(credentials['password'],timeout=30000)
                    page.locator('button[type="submit"]').click(timeout=30000)
                except Exception:
                    raise ValueError('Не удалось заполнить форму TikTok. Войдите вручную командой login.') from None
                finally:
                    credentials.clear()
            else:
                page.goto('https://www.tiktok.com/login',wait_until='domcontentloaded',timeout=60000)
            print('Если TikTok запросит проверку, выполните её в открывшемся браузере.')
            input('После завершения входа вернитесь сюда и нажмите Enter: ')
            if page.is_closed(): raise ValueError('Окно закрыто до сохранения сессии')
            out=export_cookies(ctx.cookies(),root/'cookies'/f'{account}.txt')
            print(f'Сессия сохранена: {out}. Проверяйте, что это правильный аккаунт.')
        finally:
            ctx.close()


def read_cookies(path):
    """Convert Netscape cookies for the uploader, preserving session cookies."""
    jar=http.cookiejar.MozillaCookieJar(str(path))
    jar.load(ignore_discard=True,ignore_expires=False)
    result=[]
    for c in jar:
        item={'name':c.name, 'value':c.value, 'domain':c.domain, 'path':c.path, 'secure':c.secure}
        if c.expires is not None and c.expires > 0:
            item['expiry']=c.expires
        result.append(item)
    if not any(c['name']=='sessionid' and c['value'] for c in result):
        raise ValueError('Файл сессии не содержит действительного sessionid; выполните login')
    return result

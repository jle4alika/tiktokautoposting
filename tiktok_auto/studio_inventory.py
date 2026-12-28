"""Read and validate Studio's paginated content list without modifying posts."""
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit
import re
import time

class InventoryError(ValueError):
    pass

@dataclass(frozen=True)
class Inventory:
    items: tuple
    visible_video_ids: frozenset


def assemble_pages(pages):
    """Return a deduplicated full chain, or None while pages are incomplete."""
    cursor=0
    visited=set()
    result={}
    while True:
        if cursor in visited: raise InventoryError('TikTok вернул циклическую пагинацию')
        visited.add(cursor)
        if cursor not in pages: return None
        data=pages[cursor]
        if not isinstance(data,dict) or data.get('status_code')!=0 or not isinstance(data.get('item_list'),list) or not isinstance(data.get('has_more'),bool):
            raise InventoryError('Неизвестный ответ списка TikTok')
        for item in data['item_list']:
            if not isinstance(item,dict): raise InventoryError('Неизвестный формат ролика TikTok')
            ident=str(item.get('item_id',''))
            if not ident.isdecimal(): raise InventoryError('У ролика TikTok нет идентификатора')
            if not isinstance(item.get('status'),int) or isinstance(item.get('status'),bool): raise InventoryError('Неизвестный статус ролика TikTok')
            try:
                post_time=int(item['post_time']); schedule_time=int(item['schedule_time'])
            except (KeyError,ValueError,TypeError): raise InventoryError('Неизвестное время ролика TikTok') from None
            if post_time<=0 or schedule_time<0 or not isinstance(item.get('desc'),str): raise InventoryError('Неизвестные данные ролика TikTok')
            previous=result.get(ident)
            if previous is not None and (previous['post_time']!=item['post_time'] or previous['schedule_time']!=item['schedule_time']):
                raise InventoryError('Данные ролика изменились при чтении страниц TikTok')
            result[ident]=item
        if not data['has_more']: return tuple(result.values())
        next_cursor=data.get('cursor')
        if isinstance(next_cursor,bool) or not isinstance(next_cursor,int) or next_cursor<=cursor:
            raise InventoryError('Некорректная пагинация TikTok')
        cursor=next_cursor


def read_inventory(cookie_file,timeout_ms=90000):
    from playwright.sync_api import sync_playwright
    from .login import read_cookies
    from .uploader import browser_options
    pages={}; links=set();errors=[]
    with sync_playwright() as pw:
        options=browser_options(); launch={'headless':options['headless']}
        if options['browser']=='chrome': launch['channel']='chrome'
        browser=pw.chromium.launch(**launch)
        ctx=browser.new_context(locale='en-US',timezone_id='Europe/Moscow')
        try:
            cookies=read_cookies(Path(cookie_file)); adapted=[]
            for cookie in cookies:
                item=dict(cookie)
                if 'expiry' in item: item['expires']=item.pop('expiry')
                adapted.append(item)
            ctx.add_cookies(adapted);page=ctx.new_page()
            def response_seen(response):
                try:
                    url=urlsplit(response.url)
                    if not (url.hostname or '').endswith('.tiktok.com') or url.path!='/tiktok/creator/manage/item_list/v1/': return
                    body=response.request.post_data_json
                    if not isinstance(body,dict) or not isinstance(body.get('query'),dict) or body['query'].get('is_recent_posts') is not False:return
                    cursor=body.get('cursor')
                    if isinstance(cursor,bool) or not isinstance(cursor,int) or cursor<0:return
                    pages[cursor]=response.json()
                except Exception: errors.append('Не удалось прочитать ответ списка TikTok')
            page.on('response',response_seen)
            page.goto('https://www.tiktok.com/tiktokstudio/content',wait_until='domcontentloaded',timeout=45000)
            if not urlsplit(page.url).path.startswith('/tiktokstudio/content'):
                raise InventoryError('Сессия TikTok не открыла список публикаций')
            deadline=time.monotonic()+timeout_ms/1000
            while time.monotonic()<deadline:
                hrefs=page.locator('a[href*="/video/"]').evaluate_all("els=>els.map(e=>e.getAttribute('href'))")
                for href in hrefs:
                    if isinstance(href,str):
                        match=re.search(r'/video/(\d+)(?:[/?#]|$)',href)
                        if match:links.add(match.group(1))
                complete=assemble_pages(pages)
                if complete is not None:return Inventory(complete,frozenset(links))
                page.evaluate('''() => {let e=[...document.querySelectorAll('*')].find(x=>x.scrollHeight>x.clientHeight+30 && x.clientHeight>200 && ['auto','scroll'].includes(getComputedStyle(x).overflowY));if(e){e.scrollTop=e.scrollHeight;e.dispatchEvent(new Event('scroll',{bubbles:true}));}}''')
                page.wait_for_timeout(1200)
            raise InventoryError('Не удалось прочитать все страницы списка TikTok')
        finally:
            ctx.close();browser.close()

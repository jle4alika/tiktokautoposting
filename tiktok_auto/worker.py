"""Conservative queue runner. Uncertain outcomes always require reconciliation."""
from datetime import datetime, timedelta, timezone
from pathlib import Path
import fcntl
import subprocess
import sys
from .core import ACCOUNTS, Store


def ensure_distinct_cookie_accounts(cookies_by_account):
    """Reject matching identifiers; different cookies alone do not prove identity."""
    if len(cookies_by_account)!=2:
        raise ValueError('Нужны две сессии TikTok')
    for key in ('sessionid','uid_tt','uid_tt_ss'):
        values=[]
        for cookies in cookies_by_account:
            matched={c.get('value') for c in cookies if c.get('name')==key and c.get('value')}
            if len(matched)>1:
                raise ValueError('Неоднозначные cookies TikTok: проверьте сессии')
            values.append(next(iter(matched),None))
        if key=='sessionid' and not all(values):
            raise ValueError('В одном из аккаунтов нет sessionid')
        if all(values) and values[0]==values[1]:
            raise ValueError('Похоже, оба файла принадлежат одному аккаунту TikTok')


def select_ready_task(api, cfg, rows):
    """Skip stale queued work; upload performs the same check again immediately before use."""
    from .preflight import verify_job
    seen=set()
    for row in rows:
        if row['status']!='pending' or row['task_id'] in seen:
            continue
        seen.add(row['task_id'])
        try:
            verify_job(api,cfg,row)
        except ValueError:
            print(f"Задача {row['task_id']}: очередь устарела или видео неоднозначно; пропущена до проверки WEEEK")
            continue
        return row['task_id']
    return None


def run(cfg, config_path):
    root=Path(cfg.get('state_dir','state')); root.mkdir(parents=True,exist_ok=True)
    with open(root/'worker.lock','a') as lock:
        try: fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError: raise ValueError('Обработчик очереди уже запущен')
        def cli(command,*args):
            return subprocess.run([sys.executable,'-m','tiktok_auto.cli','--config',str(Path(config_path).resolve()),command,*args],check=False).returncode
        if cli('prepare') != 0: raise ValueError('Не удалось подготовить очередь WEEEK')
        if cli('move-published') != 0: raise ValueError('Не удалось проверить перенос в WEEEK')
        db=Store(root/'queue.sqlite3')
        try:
            db.recover()
            rows=db.list()
            if any(row['status'] in ('uncertain','in_flight') for row in rows):
                raise ValueError('Есть публикация с неизвестным результатом; проверьте TikTok Studio')
            from .cli import client
            api=client(cfg)
            try: task=select_ready_task(api,cfg,rows)
            finally: api.close()
            if task is None:
                print('Нет готовых к загрузке задач'); return
            if not all((root/'cookies'/f'{a}.txt').is_file() for a in ACCOUNTS):
                raise ValueError('Сначала войдите в оба аккаунта TikTok')
            from .login import read_cookies
            cookies_by_account=[read_cookies(root/'cookies'/f'{account}.txt') for account in ACCOUNTS]
            ensure_distinct_cookie_accounts(cookies_by_account)
            # Check both accounts before either submission to reduce partial batches.
            for account in ACCOUNTS:
                if cli('check-tiktok',account) != 0:
                    raise ValueError(f'{account}: TikTok Studio недоступен; отправка не начата')
            now=datetime.now(timezone.utc)
            slot=db.replan_if_expired(task,now,cfg['times'])
            if slot-now>timedelta(days=10):
                print('Слот пока за пределами горизонта TikTok'); return
            for row in rows:
                if row['task_id']==task and row['status']=='pending':
                    if cli('upload',task,row['account']) != 0:
                        raise ValueError('Загрузка завершилась ошибкой; проверьте журнал')
            print('Проверьте результат обоих аккаунтов в TikTok Studio; повторные попытки заблокированы до проверки.')
        finally: db.close()

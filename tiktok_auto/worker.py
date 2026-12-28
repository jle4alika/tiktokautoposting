"""Conservative queue runner. Uncertain outcomes always require reconciliation."""
from datetime import datetime, timedelta, timezone
from pathlib import Path
import fcntl
import subprocess
import sys
from .core import ACCOUNTS, Store
from .studio_inventory import read_inventory
from .reconcile import reconcile_account, choose_safe_slot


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
        db=Store(root/'queue.sqlite3')
        try:
            db.recover()
            db.retry_due_pre_submit(datetime.now(timezone.utc))
            if not all((root/'cookies'/f'{a}.txt').is_file() for a in ACCOUNTS):
                raise ValueError('Сначала войдите в оба аккаунта TikTok')
            from .login import read_cookies
            cookies_by_account=[read_cookies(root/'cookies'/f'{account}.txt') for account in ACCOUNTS]
            ensure_distinct_cookie_accounts(cookies_by_account)
            # Never infer absence or a daily limit from an incomplete Studio list.
            inventories={a:read_inventory(root/'cookies'/f'{a}.txt') for a in ACCOUNTS}
            now=datetime.now(timezone.utc)
            for account in ACCOUNTS:
                reconcile_account(db,account,inventories[account],cfg['caption'],now)
            if cli('move-published') != 0: raise ValueError('Не удалось проверить перенос в WEEEK')
            rows=db.list()
            blocked={r['task_id'] for r in rows if r['status'] in ('uncertain','in_flight')}
            eligible=[r for r in rows if r['task_id'] not in blocked]
            from .cli import client
            api=client(cfg)
            try: task=select_ready_task(api,cfg,eligible)
            finally: api.close()
            if task is None:
                print('Нет готовых к загрузке задач; неоднозначные попытки остаются заблокированы'); return
            for account in ACCOUNTS:
                if cli('check-tiktok',account) != 0:
                    raise ValueError(f'{account}: TikTok Studio недоступен; отправка не начата')
            slot=choose_safe_slot(db,cfg,task,inventories,now)
            if slot-now>timedelta(days=10):
                print('Слот пока за пределами горизонта TikTok'); return
            for account in ACCOUNTS:
                current=next(r for r in db.list() if r['task_id']==task and r['account']==account)
                if current['status']!='pending':continue
                # Refresh both lists before each submission; a manual post may have appeared.
                inventories={a:read_inventory(root/'cookies'/f'{a}.txt') for a in ACCOUNTS}
                now=datetime.now(timezone.utc)
                slot=choose_safe_slot(db,cfg,task,inventories,now)
                if slot-now>timedelta(days=10):return
                if cli('upload',task,account) != 0:
                    raise ValueError('Загрузка завершилась ошибкой; задача заблокирована до проверки')
                inventory=read_inventory(root/'cookies'/f'{account}.txt')
                reconcile_account(db,account,inventory,cfg['caption'],datetime.now(timezone.utc))
                current=next(r for r in db.list() if r['task_id']==task and r['account']==account)
                if current['status']!='scheduled':
                    print(f'{account}: ожидание подтверждения Studio; повторная отправка запрещена');return
            if cli('move-published') != 0:
                raise ValueError('Не удалось перенести запланированные задачи в WEEEK')
            print(f'Задача {task}: планирование подтверждено в обоих аккаунтах')
        finally: db.close()

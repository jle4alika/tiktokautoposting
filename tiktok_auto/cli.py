from __future__ import annotations
import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import sys
from .core import ACCOUNTS, DEFAULT, MOSCOW, Store, AmbiguousVideo, load_config, uploader_local_time
from .weeek import Weeek

def state(cfg): return Path(cfg.get('state_dir','state'))
def client(cfg):
    token = os.environ.get('WEEEK_TOKEN')
    token_file = state(cfg)/'weeek_token'
    if not token and token_file.is_file():
        token = token_file.read_text(encoding='utf-8').strip()
    return Weeek(token)
def main():
    parser=argparse.ArgumentParser(description='WEEEK → TikTok: подготовка и очередь')
    parser.add_argument('--config',default='config.json')
    sub=parser.add_subparsers(dest='command',required=True)
    sub.add_parser('init')
    sub.add_parser('check')
    tiktok_check=sub.add_parser('check-tiktok',help='Проверить сессию TikTok без отправки видео')
    tiktok_check.add_argument('account',choices=ACCOUNTS)
    sub.add_parser('scan')
    sub.add_parser('queue')
    sub.add_parser('recover')
    sub.add_parser('run',help='Один безопасный проход по очереди')
    sub.add_parser('move-published',help='Перенести задачи после подтверждения планирования в обоих аккаунтах')
    sub.add_parser('login-weeek',help='Войти в WEEEK через браузер')
    sub.add_parser('prepare',help='Скачать подтверждённые видео из Готово и добавить в очередь')
    login_cmd=sub.add_parser('login',help='Войти в TikTok в браузере и сохранить сессию')
    login_cmd.add_argument('account',choices=ACCOUNTS)
    login_cmd.add_argument('--credentials-file',help='Одноразовый защищённый JSON-файл с username и password')
    add=sub.add_parser('add-local',help='Добавить проверенное видео в очередь вручную')
    add.add_argument('task_id'); add.add_argument('comment_id'); add.add_argument('video_id'); add.add_argument('path')
    upload=sub.add_parser('upload',help='Запустить экспериментальную загрузку одного ролика')
    upload.add_argument('task_id'); upload.add_argument('account',choices=ACCOUNTS); upload.add_argument('--cookies')
    retry=sub.add_parser('retry-absent',help='Разрешить повтор после ручной проверки отсутствия поста')
    retry.add_argument('task_id'); retry.add_argument('account',choices=ACCOUNTS)
    retry.add_argument('--checked-studio',action='store_true',required=True)
    retry.add_argument('--evidence',required=True,help='Краткое описание ручной проверки')
    confirm=sub.add_parser('confirm',help='Подтвердить состояние после проверки в TikTok Studio')
    confirm.add_argument('task_id'); confirm.add_argument('account',choices=ACCOUNTS); confirm.add_argument('status',choices=['scheduled','published']); confirm.add_argument('--remote-id',required=True)
    args=parser.parse_args()
    try:
        if args.command=='init':
            p=Path(args.config)
            fd=os.open(p,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
            with os.fdopen(fd,'w',encoding='utf-8') as f: json.dump(DEFAULT,f,ensure_ascii=False,indent=2)
            print('Создан config.json с настройками проекта «Публичка» и доски «ВИДЕО».')
            return
        cfg=load_config(args.config)
        if args.command=='run':
            from .worker import run
            run(cfg,args.config)
            return
        if args.command=='check-tiktok':
            from .login import read_cookies
            from .uploader import check_session
            check_session(read_cookies(state(cfg)/'cookies'/f'{args.account}.txt'))
            print(f'{args.account}: страница загрузки TikTok Studio открыта; личность аккаунта не проверена')
            return
        if args.command=='login-weeek':
            from .weeek_browser import browser_login
            browser_login(state(cfg))
            return
        if args.command=='prepare':
            from .weeek_browser import download_video, select_comment_video
            api=client(cfg); db=Store(state(cfg)/'queue.sqlite3')
            failed=False
            try:
                queued={r['task_id']:r for r in db.list()}
                for task in api.tasks(cfg):
                    tid=str(task['id'])
                    try:
                        from uuid import UUID
                        details=api.client.get(f'/tm/tasks/{int(tid)}'); details.raise_for_status()
                        selected=select_comment_video(api,cfg,tid,details.json()['task'])
                        if not selected:
                            print(f'Задача {tid}: видео в комментариях нет'); continue
                        comment_id,attachment=selected
                        if tid in queued and str(attachment['id'])==queued[tid]['video_id']:
                            if str(comment_id)!=queued[tid]['comment_id']:
                                statuses=[r['status'] for r in db.list() if r['task_id']==tid]
                                if len(statuses)==2 and all(status=='pending' for status in statuses):
                                    db.refresh_video(tid,attachment['id'],queued[tid]['video_path'],comment_id)
                            continue
                        file_id=str(UUID(str(attachment['id'])))
                        suffix=Path(attachment['name']).suffix.lower()
                        dest=state(cfg)/'videos'/f'{tid}-{file_id}{suffix}'
                        if tid in queued:
                            # Check before download; refresh_video checks again under a transaction.
                            statuses=[r['status'] for r in db.list() if r['task_id']==tid]
                            if len(statuses)!=2 or any(status!='pending' for status in statuses):
                                raise ValueError('Видео изменилось после начала отправки: нужна ручная проверка')
                        download_video(api,attachment,cfg['workspace_id'],dest)
                        if tid in queued:
                            db.refresh_video(tid,file_id,dest,comment_id)
                            print(f'Задача {tid}: очередь обновлена до последнего видео')
                        else:
                            slot=db.enqueue(tid,comment_id,file_id,dest,datetime.now(timezone.utc),cfg['times'])
                            print(f'Задача {tid}: добавлена на {datetime.fromisoformat(slot).astimezone(MOSCOW)}')
                    except AmbiguousVideo as exc:
                        print(f'Задача {tid}: {exc}',file=sys.stderr)
                    except Exception as exc:
                        failed=True
                        print(f'Задача {tid}: не обработана ({type(exc).__name__}); проверьте данные и соединение.',file=sys.stderr)
            finally: db.close(); api.close()
            if failed: sys.exit(1)
            return
        if args.command=='login':
            from .login import login
            login(args.account, state(cfg), args.credentials_file)
            return
        if args.command in ('check','scan'):
            api=client(cfg)
            try:
                tasks=api.tasks(cfg)
                if args.command=='check':
                    print(f'WEEEK: подключено, найдено задач: {len(tasks)}')
                    print('TikTok и API вложений не проверены.')
                else:
                    from .weeek_browser import select_comment_video
                    for task in tasks:
                        details=api.client.get(f"/tm/tasks/{int(task['id'])}"); details.raise_for_status()
                        try:
                            selected=select_comment_video(api,cfg,task['id'],details.json()['task'])
                            video=selected[1] if selected else None
                            print(f"Задача {task['id']}: " + (f"последнее видео: {video['name']} ({video['createdAt']})" if video else 'нет видео'))
                        except AmbiguousVideo as exc:
                            print(f"Задача {task['id']}: {exc}")
            finally: api.close()
            return
        db=Store(state(cfg)/'queue.sqlite3')
        try:
            if args.command=='queue':
                for row in db.list():
                    row['slot_msk']=datetime.fromisoformat(row['slot_utc']).astimezone(MOSCOW).isoformat()
                    print(json.dumps(row,ensure_ascii=False))
            elif args.command=='move-published':
                api=client(cfg)
                try:
                    ids={r['task_id'] for r in db.list() if not r['moved']}
                    for tid in ids:
                        if db.ready_to_move(tid):
                            api.move_published(tid,cfg); db.mark_moved(tid)
                            print(f'Задача {tid}: перенесена в «Выложено»')
                finally: api.close()
            elif args.command=='recover':
                db.recover(); print('Прерванные загрузки помечены для проверки.')
            elif args.command=='add-local':
                p=Path(args.path).resolve(strict=True)
                if not p.is_file(): raise ValueError('Нужен файл видео')
                slot=db.enqueue(args.task_id,args.comment_id,args.video_id,p,datetime.now(timezone.utc),cfg['times'])
                print(f'Добавлено: {datetime.fromisoformat(slot).astimezone(MOSCOW)}')
            elif args.command=='retry-absent':
                db.retry_after_verified_absence(args.task_id,args.account,args.evidence,datetime.now(timezone.utc))
                print('Проверка записана; задача возвращена в очередь. При необходимости время будет выбрано заново.')
            elif args.command=='confirm':
                db.confirm(args.task_id,args.account,args.status,args.remote_id)
                print('Статус сохранён.' + (' Можно переносить задачу после проверки WEEEK.' if db.ready_to_move(args.task_id) else ''))
            elif args.command=='upload':
                rows=[r for r in db.list() if r['task_id']==args.task_id and r['account']==args.account]
                if len(rows)!=1: raise ValueError('Задача не найдена')
                row=rows[0]
                cookie=Path(args.cookies or state(cfg)/'cookies'/f'{args.account}.txt').resolve(strict=True)
                configured_cookie=(state(cfg)/'cookies'/f'{args.account}.txt').resolve(strict=True)
                if cookie!=configured_cookie: raise ValueError('Для загрузки используйте настроенную сессию указанного аккаунта')
                from .studio_inventory import read_inventory
                from .reconcile import choose_safe_slot
                inventories={a:read_inventory(state(cfg)/'cookies'/f'{a}.txt') for a in ACCOUNTS}
                now=datetime.now(timezone.utc)
                slot=choose_safe_slot(db,cfg,args.task_id,inventories,now)
                row=next(r for r in db.list() if r['task_id']==args.task_id and r['account']==args.account)
                from datetime import timedelta
                delta=slot-now
                if not timedelta(minutes=20)<delta<=timedelta(days=10): raise ValueError('Слот вне диапазона библиотеки: 20 минут — 10 дней')
                from .preflight import verify_job
                api=client(cfg)
                try: verify_job(api,cfg,row)
                finally: api.close()
                from .uploader import submit_video, StudioUnavailable
                from .login import read_cookies
                cookies=read_cookies(cookie)
                started=False
                submitted=False
                def on_submit():
                    nonlocal submitted
                    submitted=True
                def on_ready():
                    nonlocal started
                    db.begin_upload(args.task_id,args.account)
                    started=True
                try:
                    reported=submit_video(cookies,row['video_path'],cfg['caption'],slot,on_ready=on_ready,on_submit=on_submit)
                    detail=('Загрузчик сообщил об успехе' if reported else 'Загрузчик сообщил об ошибке') + '; вручную проверьте TikTok Studio до повторной попытки.'
                except Exception as exc:
                    if not started:
                        print('Загрузка не начата: ' + (str(exc) if isinstance(exc,StudioUnavailable) else type(exc).__name__),file=sys.stderr)
                        sys.exit(1)
                    reported=False
                    from .studio import StudioFormError
                    reason=str(exc) if isinstance(exc,StudioFormError) else type(exc).__name__
                    if not submitted:
                        db.mark_pre_submit_failure(args.task_id,args.account,reason,datetime.now(timezone.utc))
                        print(f'Планирование не началось: {reason}',file=sys.stderr)
                        sys.exit(1)
                    detail=f'Загрузка завершилась ошибкой: {reason}; проверьте Studio перед повтором.'
                db.mark_uncertain(args.task_id,args.account,detail)
                print(detail)
                if not reported: sys.exit(1)
        finally: db.close()
    except (ValueError, OSError, KeyError, ImportError) as exc:
        print(f'Ошибка: {exc}',file=sys.stderr); sys.exit(1)
    except Exception as exc:
        print(f'Ошибка {type(exc).__name__}: {exc}',file=sys.stderr); sys.exit(1)
if __name__=='__main__': main()

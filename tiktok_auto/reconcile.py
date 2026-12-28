"""Conservative matching of local jobs with independently observed Studio items."""
from datetime import datetime, timedelta, timezone
from uuid import uuid4
from .core import ACCOUNTS, MAX_DAILY_POSTS, MOSCOW
from .studio_inventory import InventoryError


def _caption(value):
    return ' '.join(value.split())


def reconcile_account(db, account, inventory, caption, now):
    if account not in ACCOUNTS or now.tzinfo is None: raise ValueError('Некорректный аккаунт или время')
    items=inventory.items
    for row in [r for r in db.list() if r['account']==account]:
        if row['status']=='uncertain' and (row['detail'] or '').startswith('Загрузчик сообщил об успехе'):
            target=int(datetime.fromisoformat(row['slot_utc']).timestamp())
            at_slot=[x for x in items if int(x['post_time'])==target or int(x['schedule_time'])==target]
            if len(at_slot)!=1: continue
            item=at_slot[0]
            if (item['status']==140 and item.get('item_type')==1 and item.get('in_review') is False
                and int(item['post_time'])==target and int(item['schedule_time'])==target
                and _caption(item['desc'])==_caption(caption)):
                db.confirm(row['task_id'],account,'scheduled',str(item['item_id']))
                print(f"Задача {row['task_id']}, {account}: планирование подтверждено")
        elif row['status']=='scheduled':
            matching=[x for x in items if str(x['item_id'])==row['remote_id']]
            if len(matching)!=1: continue
            item=matching[0]
            if (item['status']==102 and item.get('in_review') is False and row['remote_id'] in inventory.visible_video_ids
                and int(item['post_time'])<=int(now.timestamp()) and _caption(item['desc'])==_caption(caption)):
                db.confirm(row['task_id'],account,'published',row['remote_id'])
                print(f"Задача {row['task_id']}, {account}: публикация подтверждена")


def choose_safe_slot(db, cfg, task_id, inventories, now):
    """Respect local reservations and every independently observed external post."""
    from datetime import date, time
    if now.tzinfo is None or set(inventories)!=set(ACCOUNTS): raise ValueError('Нет данных обоих аккаунтов')
    rows=db.list(); jobs={r['task_id']:r for r in rows}
    if str(task_id) not in jobs:raise ValueError('Задача не найдена')
    target=jobs[str(task_id)]; target_rows=[r for r in rows if r['task_id']==str(task_id)]
    if len(target_rows)!=2:raise ValueError('Неполная очередь задачи')
    known={a:{r['remote_id'] for r in rows if r['account']==a and r['remote_id']} for a in ACCOUNTS}
    external={}
    for a in ACCOUNTS:
        external[a]=[]
        for item in inventories[a].items:
            if str(item['item_id']) in known[a]:continue
            try: instant=datetime.fromtimestamp(int(item['post_time']),timezone.utc)
            except (TypeError,ValueError,OverflowError,OSError):raise InventoryError('Некорректное время поста TikTok') from None
            external[a].append(instant)
    others=[datetime.fromisoformat(row['slot_utc']).astimezone(timezone.utc) for tid,row in jobs.items() if tid!=str(task_id)]
    desired=datetime.fromisoformat(target['slot_utc']).astimezone(timezone.utc)
    def available(slot):
        if slot<=now.astimezone(timezone.utc)+timedelta(minutes=20) or slot in others:return False
        day=slot.astimezone(MOSCOW).date()
        local_count=sum(x.astimezone(MOSCOW).date()==day for x in others)
        for a in ACCOUNTS:
            # A matching managed post belongs to this task and is excluded above.
            if slot in external[a]:return False
            if local_count+sum(x.astimezone(MOSCOW).date()==day for x in external[a])>=MAX_DAILY_POSTS:return False
        return True
    if available(desired):
        # A video that failed before the submit click must not keep an earlier
        # slot idle while another video is ready. Never move a partially sent
        # job or one whose submission outcome is unknown.
        if all(r['status']=='pending' and not r['remote_id'] for r in target_rows):
            grouped={}
            for row in rows:
                grouped.setdefault(row['task_id'],[]).append(row)
            for tid, held_rows in sorted(grouped.items(), key=lambda pair: pair[1][0]['slot_utc']):
                if tid==str(task_id) or len(held_rows)!=2: continue
                held=datetime.fromisoformat(held_rows[0]['slot_utc']).astimezone(timezone.utc)
                if held>=desired or held<=now.astimezone(timezone.utc)+timedelta(minutes=20): continue
                if any(held in external[a] for a in ACCOUNTS): continue
                days={held.astimezone(MOSCOW).date(),desired.astimezone(MOSCOW).date()}
                all_slots=others+[desired]
                if any(sum(x.astimezone(MOSCOW).date()==day for x in all_slots)+
                       sum(x.astimezone(MOSCOW).date()==day for x in external[a])>MAX_DAILY_POSTS
                       for day in days for a in ACCOUNTS): continue
                with db.db:
                    db.db.execute('BEGIN IMMEDIATE')
                    current=db.db.execute('SELECT task_id,slot_utc FROM jobs WHERE task_id IN (?,?)',(tid,str(task_id))).fetchall()
                    if {r['task_id']:r['slot_utc'] for r in current}!={tid:held_rows[0]['slot_utc'],str(task_id):target['slot_utc']}:
                        raise ValueError('Очередь изменилась при переносе слота')
                    posts=db.db.execute('SELECT task_id,account,status,remote_id,detail FROM posts WHERE task_id IN (?,?)',(tid,str(task_id))).fetchall()
                    by_task={t:[r for r in posts if r['task_id']==t] for t in (tid,str(task_id))}
                    if any(len(by_task[t])!=2 or {r['account'] for r in by_task[t]}!=set(ACCOUNTS) for t in by_task): continue
                    if any(r['status']!='pending' or r['remote_id'] for r in by_task[str(task_id)]): continue
                    blocked=by_task[tid]
                    if any(r['remote_id'] or (r['status']!='pending' and not (r['status']=='uncertain' and (r['detail'] or '').startswith('До нажатия планирования:'))) for r in blocked): continue
                    uncertain=[r for r in blocked if r['status']=='uncertain']
                    if not uncertain: continue
                    if any(not db.db.execute("SELECT 1 FROM post_audit WHERE task_id=? AND account=? AND event='pre_submit_failure' LIMIT 1",(tid,r['account'])).fetchone() for r in uncertain): continue
                    temporary='swap-'+uuid4().hex
                    db.db.execute('UPDATE jobs SET slot_utc=? WHERE task_id=?',(temporary,tid))
                    db.db.execute('UPDATE jobs SET slot_utc=? WHERE task_id=?',(held_rows[0]['slot_utc'],str(task_id)))
                    db.db.execute('UPDATE jobs SET slot_utc=? WHERE task_id=?',(target['slot_utc'],tid))
                print(f'Задача {task_id}: занят более ранний слот; задача {tid} отложена до повтора')
                return held
        return desired
    if any(r['status']!='pending' for r in target_rows):
        raise ValueError('Общий слот больше недоступен после начала отправки: нужна проверка')
    clocks=sorted({time.fromisoformat(v) for v in cfg['times']})
    start=now.astimezone(MOSCOW).date()
    for offset in range(3660):
        day=start+timedelta(days=offset)
        for clock in clocks:
            slot=datetime.combine(day,clock,tzinfo=MOSCOW).astimezone(timezone.utc)
            if available(slot):
                with db.db:
                    db.db.execute('BEGIN IMMEDIATE')
                    if any(x[0]!='pending' for x in db.db.execute('SELECT status FROM posts WHERE task_id=?',(str(task_id),))):raise ValueError('Статус изменился при переносе слота')
                    db.db.execute('UPDATE jobs SET slot_utc=? WHERE task_id=?',(slot.isoformat(),str(task_id)))
                return slot
    raise ValueError('Свободный слот не найден')

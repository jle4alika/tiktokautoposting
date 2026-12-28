from datetime import datetime,timezone
import pytest
from tiktok_auto.core import Store,ACCOUNTS
from tiktok_auto.studio_inventory import Inventory
from tiktok_auto.reconcile import reconcile_account,choose_safe_slot

NOW=datetime.fromisoformat('2026-12-27T00:00:00+00:00')
CAPTION='Текст\n#тег'
def post(ident,slot,status=140,caption=CAPTION,review=False):
 return {'item_id':str(ident),'post_time':str(int(slot.timestamp())),'schedule_time':str(int(slot.timestamp())), 'status':status,'desc':caption,'item_type':1,'in_review':review}
def inventory(items=(),links=()):return Inventory(tuple(items),frozenset(links))

def test_reconcile_requires_success_exact_unique_item_and_published_link(tmp_path):
 db=Store(tmp_path/'db');slot=datetime.fromisoformat(db.enqueue('1','1','1','/video',NOW))
 db.begin_upload('1','account1');db.mark_uncertain('1','account1','Загрузчик сообщил об успехе; проверить')
 reconcile_account(db,'account1',inventory([post(1,slot,status=141)]),CAPTION,NOW)
 assert db.list()[0]['status']=='uncertain'
 reconcile_account(db,'account1',inventory([post(1,slot),post(2,slot)]),CAPTION,NOW)
 assert db.list()[0]['status']=='uncertain'
 reconcile_account(db,'account1',inventory([post(1,slot)]),CAPTION,NOW)
 assert db.list()[0]['status']=='scheduled'
 past=slot.replace(year=2027)
 reconcile_account(db,'account1',inventory([post(1,slot,status=102)]),CAPTION,past)
 assert db.list()[0]['status']=='scheduled'
 reconcile_account(db,'account1',inventory([post(1,slot,status=102)],['1']),CAPTION,past)
 assert db.list()[0]['status']=='published';db.close()

def test_reconcile_does_not_infer_unknown_failure_or_wrong_caption(tmp_path):
 db=Store(tmp_path/'db');slot=datetime.fromisoformat(db.enqueue('1','1','1','/video',NOW))
 db.begin_upload('1','account1');db.mark_uncertain('1','account1','неизвестный результат')
 reconcile_account(db,'account1',inventory([post(1,slot)]),CAPTION,NOW)
 assert db.list()[0]['status']=='uncertain';db.close()

def test_external_posts_reduce_daily_capacity_for_both_accounts(tmp_path):
 db=Store(tmp_path/'db'); slot=datetime.fromisoformat(db.enqueue('1','1','1','/video',NOW))
 db.enqueue('2','2','2','/video',NOW);db.enqueue('3','3','3','/video',NOW)
 # An independently created post on the same Moscow day occupies one of three places.
 external=datetime.fromisoformat('2026-12-27T03:00:00+00:00')
 views={'account1':inventory([post('999',external,status=102)]),'account2':inventory()}
 chosen=choose_safe_slot(db,{'times':['08:00','12:00','20:00']},'1',views,NOW)
 assert chosen.astimezone(__import__('zoneinfo').ZoneInfo('Europe/Moscow')).date().isoformat()=='2026-12-28'
 db.close()

def test_slot_collision_and_partial_upload_cannot_be_replanned(tmp_path):
 db=Store(tmp_path/'db');slot=datetime.fromisoformat(db.enqueue('1','1','1','/video',NOW))
 db.begin_upload('1','account1');db.mark_uncertain('1','account1','unknown')
 views={'account1':inventory(),'account2':inventory([post('999',slot)])}
 with pytest.raises(ValueError,match='после начала'):choose_safe_slot(db,{'times':['08:00','12:00','20:00']},'1',views,NOW)
 db.close()

def test_remote_id_cannot_be_assigned_to_two_tasks(tmp_path):
 db=Store(tmp_path/'db')
 for tid in ('1','2'):
  db.enqueue(tid,'1','1','/video',NOW);db.begin_upload(tid,'account1');db.mark_uncertain(tid,'account1','verify')
 db.confirm('1','account1','scheduled','same')
 with pytest.raises(ValueError,match='другой задаче'):db.confirm('2','account1','scheduled','same')
 db.close()

def test_known_presubmit_failure_retries_only_after_backoff(tmp_path):
 from datetime import timedelta
 db=Store(tmp_path/'db');db.enqueue('1','1','1','/video',NOW)
 db.begin_upload('1','account1');db.mark_pre_submit_failure('1','account1','проверка не закончена',NOW)
 db.retry_due_pre_submit(NOW+timedelta(minutes=29));assert db.list()[0]['status']=='uncertain'
 db.retry_due_pre_submit(NOW+timedelta(minutes=31));assert db.list()[0]['status']=='pending'
 db.begin_upload('1','account1');db.mark_uncertain('1','account1','неизвестный результат после нажатия')
 db.retry_due_pre_submit(NOW+timedelta(hours=1));assert db.list()[0]['status']=='uncertain';db.close()

def test_ready_video_uses_slot_held_by_known_presubmit_failure(tmp_path):
 db=Store(tmp_path/'db')
 first=datetime.fromisoformat(db.enqueue('1','1','1','/video',NOW))
 second=datetime.fromisoformat(db.enqueue('2','2','2','/video',NOW))
 db.begin_upload('1','account1');db.mark_pre_submit_failure('1','account1','проверка не закончена',NOW)
 views={a:inventory() for a in ACCOUNTS}
 assert choose_safe_slot(db,{'times':['08:00','12:00','20:00']},'2',views,NOW)==first
 slots={r['task_id']:datetime.fromisoformat(r['slot_utc']) for r in db.list()}
 assert slots=={'1':second,'2':first}
 db.close()

@pytest.mark.parametrize('state',['unknown','partially_scheduled','external_conflict'])
def test_earlier_slot_is_not_taken_when_its_safety_is_unproven(tmp_path,state):
 db=Store(tmp_path/'db')
 first=datetime.fromisoformat(db.enqueue('1','1','1','/video',NOW))
 second=datetime.fromisoformat(db.enqueue('2','2','2','/video',NOW))
 db.begin_upload('1','account1')
 if state=='unknown':db.mark_uncertain('1','account1','неизвестный результат')
 elif state=='partially_scheduled':
  db.mark_uncertain('1','account1','проверить');db.confirm('1','account1','scheduled','100')
 else:db.mark_pre_submit_failure('1','account1','проверка не закончена',NOW)
 views={a:inventory() for a in ACCOUNTS}
 if state=='external_conflict':views['account1']=inventory([post('999',first)])
 assert choose_safe_slot(db,{'times':['08:00','12:00','20:00']},'2',views,NOW)==second
 assert {r['task_id']:datetime.fromisoformat(r['slot_utc']) for r in db.list()}=={'1':first,'2':second}
 db.close()

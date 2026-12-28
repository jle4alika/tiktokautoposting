from __future__ import annotations

from datetime import datetime, time, timedelta, timezone
from pathlib import Path
import json
import sqlite3
from zoneinfo import ZoneInfo

MOSCOW = ZoneInfo("Europe/Moscow")
CAPTION = "Лучший хостинг по приемлимым ценам\n#хостинг #вдс #впс #хостингсайтов #hosting #vps #vds #minecrafthosting #майнкрафтхостинг"
ACCOUNTS = ("account1", "account2")
MAX_DAILY_POSTS = 3
DEFAULT = {"workspace_id": 1017941, "project_id": 4, "ready_board_id": 12, "ready_column_id": 48,
           "published_board_id": 12, "published_column_id": 36,
           "times": ["08:00", "12:00", "20:00"], "timezone": "Europe/Moscow",
           "caption": CAPTION, "accounts": list(ACCOUNTS), "state_dir": "state"}

class AmbiguousVideo(ValueError):
    pass

def latest_video(comments):
    """Accept only explicit attachment lists; don't guess about unknown response shapes."""
    dated = []
    for c in comments:
        stamp = c.get("createdAt") or c.get("created_at")
        if not stamp or not c.get("id"):
            raise ValueError("Комментарий без id или даты; формат ответа WEEEK требует проверки")
        try:
            dt = datetime.fromisoformat(str(stamp).replace("Z", "+00:00"))
        except ValueError as exc:
            raise ValueError("Непонятная дата комментария") from exc
        if dt.tzinfo is None:
            raise ValueError("Дата комментария без часового пояса")
        files = c.get("attachments", c.get("files", []))
        if not isinstance(files, list):
            raise ValueError("Неизвестный формат вложений WEEEK")
        videos = []
        for f in files:
            if not isinstance(f, dict):
                raise ValueError("Неизвестный формат вложения WEEEK")
            mime = str(f.get("mimeType") or f.get("mime_type") or f.get("contentType") or "").lower()
            name = str(f.get("name") or f.get("filename") or "").lower()
            if mime.startswith("video/") or name.endswith((".mp4", ".mov", ".webm", ".m4v")):
                videos.append(f)
        dated.append((dt, str(c["id"]), c, videos))
    for _, _, comment, videos in sorted(dated, key=lambda x: (x[0], x[1]), reverse=True):
        if len(videos) > 1:
            raise AmbiguousVideo("В последнем комментарии с видео несколько файлов")
        if videos:
            return comment, videos[0]
    return None

def next_slot(now, occupied, times=None, tz=MOSCOW, min_delay=timedelta(minutes=20)):
    if now.tzinfo is None:
        raise ValueError("now должен содержать часовой пояс")
    slots = sorted({time.fromisoformat(s) for s in (times or DEFAULT["times"])})
    if not slots:
        raise ValueError("Список времени пуст")
    occupied = list(occupied)
    if any(d.tzinfo is None for d in occupied):
        raise ValueError("Занятые слоты должны содержать часовой пояс")
    busy = {d.astimezone(timezone.utc) for d in occupied}
    counts = {}
    for instant in busy:
        day = instant.astimezone(tz).date()
        counts[day] = counts.get(day, 0) + 1
    local = now.astimezone(tz)
    for i in range(3660):
        day = local.date() + timedelta(days=i)
        if counts.get(day, 0) >= MAX_DAILY_POSTS:
            continue
        for clock in slots:
            candidate = datetime.combine(day, clock, tzinfo=tz)
            if candidate.astimezone(timezone.utc) > (now + min_delay).astimezone(timezone.utc) and candidate.astimezone(timezone.utc) not in busy:
                return candidate
    raise ValueError("Не найден свободный слот")

def uploader_local_time(slot):
    """Version 1.2.0 interprets a naive datetime in the host local timezone."""
    if slot.tzinfo is None:
        raise ValueError("slot должен содержать часовой пояс")
    return slot.astimezone().replace(tzinfo=None)

class Store:
    def __init__(self, path):
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(path, timeout=30)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA foreign_keys=ON")
        self.db.executescript('''
        CREATE TABLE IF NOT EXISTS jobs (
          task_id TEXT PRIMARY KEY, comment_id TEXT NOT NULL, video_id TEXT NOT NULL,
          video_path TEXT NOT NULL, slot_utc TEXT NOT NULL UNIQUE,
          moved INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS posts (
          task_id TEXT NOT NULL REFERENCES jobs(task_id), account TEXT NOT NULL,
          status TEXT NOT NULL CHECK(status IN ('pending','in_flight','uncertain','scheduled','published')),
          remote_id TEXT, detail TEXT, PRIMARY KEY(task_id, account));
        CREATE TABLE IF NOT EXISTS post_audit (
          id INTEGER PRIMARY KEY AUTOINCREMENT, task_id TEXT NOT NULL,
          account TEXT NOT NULL, event TEXT NOT NULL, evidence TEXT NOT NULL,
          created_at TEXT NOT NULL,
          FOREIGN KEY(task_id,account) REFERENCES posts(task_id,account));
        ''')
        self.db.commit()
    def close(self): self.db.close()
    def enqueue(self, task_id, comment_id, video_id, video_path, now, times=None):
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            existing = self.db.execute("SELECT slot_utc FROM jobs WHERE task_id=?", (str(task_id),)).fetchone()
            if existing:
                return existing[0]
            occupied = [datetime.fromisoformat(r[0]) for r in self.db.execute("SELECT slot_utc FROM jobs")]
            slot = next_slot(now, occupied, times).astimezone(timezone.utc).isoformat()
            self.db.execute("INSERT INTO jobs(task_id,comment_id,video_id,video_path,slot_utc,created_at) VALUES (?,?,?,?,?,?)", (str(task_id),str(comment_id),str(video_id),str(video_path),slot,now.astimezone(timezone.utc).isoformat()))
            self.db.executemany("INSERT INTO posts(task_id,account,status) VALUES (?,?,'pending')", [(str(task_id), a) for a in ACCOUNTS])
            return slot
    def list(self):
        return [dict(row) for row in self.db.execute("SELECT jobs.*,posts.account,posts.status,posts.remote_id,posts.detail FROM jobs JOIN posts USING(task_id) ORDER BY slot_utc, account")]
    def refresh_video(self, task, video_id, video_path, comment_id="attachment"):
        """Change video only while both accounts have never been attempted."""
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            rows=self.db.execute("SELECT account,status FROM posts WHERE task_id=?",(str(task),)).fetchall()
            if len(rows)!=2 or {r['account'] for r in rows}!=set(ACCOUNTS) or any(r['status']!='pending' for r in rows):
                raise ValueError('Видео изменилось после начала отправки: нужна ручная проверка')
            self.db.execute("UPDATE jobs SET comment_id=?,video_id=?,video_path=? WHERE task_id=?",(str(comment_id),str(video_id),str(video_path),str(task)))
    def replan_if_expired(self, task, now, times=None):
        """Move a stale slot only when neither account has been attempted."""
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            job=self.db.execute("SELECT slot_utc FROM jobs WHERE task_id=?",(str(task),)).fetchone()
            if not job: raise ValueError('Задача не найдена')
            slot=datetime.fromisoformat(job['slot_utc'])
            if slot > now.astimezone(timezone.utc)+timedelta(minutes=20): return slot
            posts=self.db.execute("SELECT status FROM posts WHERE task_id=?",(str(task),)).fetchall()
            if len(posts)!=2 or any(p['status']!='pending' for p in posts):
                raise ValueError('Время прошло после начала загрузки: нужна проверка вручную')
            busy=[datetime.fromisoformat(r[0]) for r in self.db.execute("SELECT slot_utc FROM jobs WHERE task_id<>?",(str(task),))]
            slot=next_slot(now,busy,times).astimezone(timezone.utc)
            self.db.execute("UPDATE jobs SET slot_utc=? WHERE task_id=?",(slot.isoformat(),str(task)))
            return slot
    def begin_upload(self, task, account):
        with self.db:
            cur = self.db.execute("UPDATE posts SET status='in_flight',detail=NULL WHERE task_id=? AND account=? AND status='pending'", (str(task),account))
            if cur.rowcount != 1: raise ValueError("Публикация не ожидает загрузки")
    def mark_uncertain(self, task, account, detail):
        with self.db:
            cur=self.db.execute("UPDATE posts SET status='uncertain',detail=? WHERE task_id=? AND account=? AND status='in_flight'", (detail,str(task),account))
            if cur.rowcount != 1: raise ValueError("Неверный переход статуса")
    def mark_pre_submit_failure(self, task, account, detail, now):
        """Record a failure known to have occurred before the submission click."""
        if now.tzinfo is None: raise ValueError('Время должно содержать часовой пояс')
        with self.db:
            self.db.execute('BEGIN IMMEDIATE')
            cur=self.db.execute("UPDATE posts SET status='uncertain',detail=? WHERE task_id=? AND account=? AND status='in_flight'",('До нажатия планирования: '+detail,str(task),account))
            if cur.rowcount!=1: raise ValueError('Неверный переход статуса')
            self.db.execute("INSERT INTO post_audit(task_id,account,event,evidence,created_at) VALUES (?,?,?,?,?)",(str(task),account,'pre_submit_failure',detail,now.astimezone(timezone.utc).isoformat()))
    def retry_due_pre_submit(self, now, delay=timedelta(minutes=30)):
        if now.tzinfo is None: raise ValueError('Время должно содержать часовой пояс')
        candidates=self.db.execute("""SELECT p.task_id,p.account,a.created_at FROM posts p JOIN post_audit a ON a.id=(
            SELECT MAX(a2.id) FROM post_audit a2 WHERE a2.task_id=p.task_id AND a2.account=p.account AND a2.event='pre_submit_failure')
            WHERE p.status='uncertain' AND p.detail LIKE 'До нажатия планирования:%'""").fetchall()
        for row in candidates:
            if datetime.fromisoformat(row['created_at'])+delay>now.astimezone(timezone.utc):continue
            try:self.retry_after_verified_absence(row['task_id'],row['account'],'Предыдущая попытка завершилась до нажатия кнопки',now)
            except ValueError:continue
            print(f"Задача {row['task_id']}, {row['account']}: повторная проверка разрешена")
    def recover(self):
        with self.db:
            self.db.execute("UPDATE posts SET status='uncertain',detail='Процесс прерван во время загрузки; проверьте TikTok Studio' WHERE status='in_flight'")
    def retry_after_verified_absence(self, task, account, evidence, now):
        """Record an operator's explicit absence check before allowing one retry."""
        if not isinstance(evidence,str) or not evidence.strip() or len(evidence)>500:
            raise ValueError('Укажите краткое описание проверки TikTok Studio')
        if now.tzinfo is None:
            raise ValueError('Время проверки должно содержать часовой пояс')
        with self.db:
            self.db.execute('BEGIN IMMEDIATE')
            job=self.db.execute('SELECT slot_utc,moved FROM jobs WHERE task_id=?',(str(task),)).fetchone()
            rows=self.db.execute('SELECT account,status FROM posts WHERE task_id=?',(str(task),)).fetchall()
            if not job or job['moved'] or len(rows)!=2 or {r['account'] for r in rows}!=set(ACCOUNTS):
                raise ValueError('Задача недоступна для повторной отправки')
            current=next((r for r in rows if r['account']==account),None)
            if not current or current['status']!='uncertain':
                raise ValueError('Повтор разрешён только для статуса uncertain')
            other=next(r for r in rows if r['account']!=account)
            if other['status'] in ('uncertain','in_flight'):
                raise ValueError('Сначала проверьте результат второго аккаунта')
            slot=datetime.fromisoformat(job['slot_utc'])
            if other['status'] in ('scheduled','published') and slot<=now.astimezone(timezone.utc)+timedelta(minutes=20):
                raise ValueError('Время второго аккаунта уже прошло: требуется ручная сверка')
            self.db.execute("INSERT INTO post_audit(task_id,account,event,evidence,created_at) VALUES (?,?,?,?,?)",
                            (str(task),account,'verified_absent_retry',evidence.strip(),now.astimezone(timezone.utc).isoformat()))
            self.db.execute("UPDATE posts SET status='pending',remote_id=NULL,detail=NULL WHERE task_id=? AND account=? AND status='uncertain'",(str(task),account))
    def confirm(self, task, account, status, remote_id):
        if status not in ('scheduled','published') or not remote_id.strip():
            raise ValueError("Нужны статус и идентификатор публикации")
        allowed = ('uncertain',) if status == 'scheduled' else ('uncertain','scheduled')
        with self.db:
            self.db.execute('BEGIN IMMEDIATE')
            duplicate=self.db.execute('SELECT task_id FROM posts WHERE account=? AND remote_id=? AND task_id<>?',(account,remote_id,str(task))).fetchone()
            if duplicate: raise ValueError('Идентификатор TikTok уже привязан к другой задаче')
            cur = self.db.execute("UPDATE posts SET status=?,remote_id=?,detail=NULL WHERE task_id=? AND account=? AND status IN (%s)" % ','.join('?'*len(allowed)), (status,remote_id,str(task),account,*allowed))
            if cur.rowcount != 1: raise ValueError("Неверный переход статуса")
    def mark_moved(self, task):
        if not self.ready_to_move(task): raise ValueError("Планирование в обоих аккаунтах не подтверждено")
        with self.db:
            self.db.execute("UPDATE jobs SET moved=1 WHERE task_id=?",(str(task),))
    def ready_to_move(self, task):
        rows = self.db.execute("SELECT account,status FROM posts WHERE task_id=?",(str(task),)).fetchall()
        return len(rows)==2 and {r['account'] for r in rows}==set(ACCOUNTS) and all(r['status'] in ('scheduled','published') for r in rows)

def load_config(path):
    with open(path, encoding='utf-8') as f: cfg=json.load(f)
    cfg.setdefault('workspace_id', 1017941)
    if cfg.get('accounts') != list(ACCOUNTS): raise ValueError('Нужны account1 и account2')
    if cfg.get('timezone') != 'Europe/Moscow': raise ValueError('Поддерживается Europe/Moscow')
    return cfg

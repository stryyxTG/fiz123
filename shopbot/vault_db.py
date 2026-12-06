"""Persistent storage and atomic access/number allocation for the vault bot."""
import secrets
import sqlite3
import string
import json
from contextlib import contextmanager
from datetime import datetime, timezone, timedelta
from .paths import DATA_DIR

DB_PATH = DATA_DIR / 'vault.db'

def now():
    return datetime.now(timezone.utc).isoformat()

def password():
    return ''.join(secrets.choice(string.ascii_letters + string.digits) for _ in range(20))

@contextmanager
def connection():
    db = sqlite3.connect(DB_PATH, timeout=30)
    try:
        db.row_factory = sqlite3.Row
        with db:
            yield db
    finally:
        db.close()

def init():
    with connection() as db:
        db.executescript('''
        CREATE TABLE IF NOT EXISTS access(user_id INTEGER PRIMARY KEY, username TEXT, granted_at TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY, value TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS admins(user_id INTEGER PRIMARY KEY);
        CREATE TABLE IF NOT EXISTS audit_events(
          event_id INTEGER PRIMARY KEY, created_at TEXT NOT NULL,
          actor_id INTEGER NOT NULL, username TEXT NOT NULL, action TEXT NOT NULL,
          status TEXT NOT NULL, account_id INTEGER, phone TEXT, details TEXT NOT NULL,
          channel_sent_at TEXT);
        CREATE INDEX IF NOT EXISTS audit_pending ON audit_events(channel_sent_at, event_id);
        CREATE TABLE IF NOT EXISTS accounts(
          id INTEGER PRIMARY KEY, phone TEXT UNIQUE NOT NULL, session_path TEXT NOT NULL,
          added_at TEXT NOT NULL, owner_id INTEGER, issued_at TEXT, recipient_username TEXT,
          code_at TEXT, session_at TEXT, tdata_at TEXT, terminated_at TEXT);
        CREATE INDEX IF NOT EXISTS accounts_owner ON accounts(owner_id, id);
        ''')
        if 'recipient_username' not in {r[1] for r in db.execute('PRAGMA table_info(accounts)')}:
            db.execute('ALTER TABLE accounts ADD COLUMN recipient_username TEXT')
        db.execute('INSERT OR IGNORE INTO meta VALUES (?,?)', ('password', password()))

def init_admins(admin_ids, owner_id):
    with connection() as db:
        db.execute('BEGIN IMMEDIATE')
        if not db.execute("SELECT 1 FROM meta WHERE key='admins_initialized'").fetchone():
            db.executemany('INSERT OR IGNORE INTO admins VALUES (?)', [(uid,) for uid in admin_ids])
            db.execute("INSERT INTO meta VALUES ('admins_initialized','1')")
        db.execute('INSERT OR IGNORE INTO admins VALUES (?)', (owner_id,))

def admin_list():
    with connection() as db:
        return [r[0] for r in db.execute('SELECT user_id FROM admins ORDER BY user_id')]

def admins_initialized():
    with connection() as db:
        return db.execute("SELECT 1 FROM meta WHERE key='admins_initialized'").fetchone() is not None

def change_admin(user_id, enabled):
    with connection() as db:
        if enabled:
            db.execute('INSERT OR IGNORE INTO admins VALUES (?)', (user_id,))
        else:
            db.execute('DELETE FROM admins WHERE user_id=?', (user_id,))

def has_access(user_id):
    with connection() as db:
        return db.execute('SELECT 1 FROM access WHERE user_id=?', (user_id,)).fetchone() is not None

def grant(user_id, username, supplied):
    with connection() as db:
        db.execute('BEGIN IMMEDIATE')
        if db.execute('SELECT 1 FROM access WHERE user_id=?', (user_id,)).fetchone():
            return True
        current = db.execute("SELECT value FROM meta WHERE key='password'").fetchone()[0]
        if not secrets.compare_digest(current, supplied):
            return False
        db.execute('INSERT INTO access VALUES (?,?,?)', (user_id, username or '', now()))
        return True

def set_password(value):
    if not value:
        raise ValueError('Password must not be empty')
    with connection() as db:
        db.execute("UPDATE meta SET value=? WHERE key='password'", (value,))

def current_password():
    with connection() as db:
        return db.execute("SELECT value FROM meta WHERE key='password'").fetchone()[0]

def add(phone, path):
    phone = ''.join(c for c in str(phone) if c.isdigit())
    if not phone:
        raise ValueError('Не удалось определить номер аккаунта')
    with connection() as db:
        cur = db.execute('INSERT OR IGNORE INTO accounts(phone,session_path,added_at) VALUES (?,?,?)', (phone,str(path),now()))
        return cur.rowcount == 1

def allocate(user_id, username=None):
    with connection() as db:
        db.execute('BEGIN IMMEDIATE')
        row = db.execute('SELECT id FROM accounts WHERE owner_id IS NULL AND terminated_at IS NULL ORDER BY id LIMIT 1').fetchone()
        if not row:
            return None
        user = db.execute('SELECT username FROM access WHERE user_id=?',(user_id,)).fetchone()
        db.execute('UPDATE accounts SET owner_id=?,issued_at=?,recipient_username=? WHERE id=?', (user_id,now(),username or (user[0] if user else ''),row[0]))
        account = dict(db.execute('SELECT * FROM accounts WHERE id=?', (row[0],)).fetchone())
        _audit_insert(db, user_id, username or (user[0] if user else ''), 'number_allocated', 'success', account, {})
        return account

def _audit_insert(db, actor_id, username, action, status, account, details):
    cur = db.execute('''INSERT INTO audit_events
        (created_at,actor_id,username,action,status,account_id,phone,details)
        VALUES (?,?,?,?,?,?,?,?)''', (now(), actor_id, username or '', action, status,
        account.get('id') if account else None, account.get('phone') if account else None,
        json.dumps(details, ensure_ascii=False)))
    return cur.lastrowid

def audit(actor_id, username, action, status='success', account=None, **details):
    with connection() as db:
        return _audit_insert(db, actor_id, username, action, status, account, details)

def pending_audit(limit=50):
    with connection() as db:
        return [dict(row) for row in db.execute(
            'SELECT * FROM audit_events WHERE channel_sent_at IS NULL ORDER BY event_id LIMIT ?', (limit,))]

def audit_delivered(event_id):
    with connection() as db:
        db.execute('UPDATE audit_events SET channel_sent_at=? WHERE event_id=?', (now(), event_id))

def get(account_id):
    with connection() as db:
        row = db.execute('SELECT a.*, a.recipient_username AS username FROM accounts a WHERE a.id=?', (account_id,)).fetchone()
        return dict(row) if row else None

def listing(kind='stock', user_id=None):
    where, args = ('owner_id IS NULL', ()) if kind == 'stock' else ('owner_id IS NOT NULL', ())
    if kind == 'mine':
        where, args = 'owner_id=?', (user_id,)
    with connection() as db:
        return [dict(r) for r in db.execute('SELECT * FROM accounts WHERE '+where+' ORDER BY id DESC', args)]

def event(account_id, name):
    if name not in {'code_at','session_at','tdata_at','terminated_at'}:
        raise ValueError(name)
    with connection() as db:
        db.execute(f'UPDATE accounts SET {name}=? WHERE id=?', (now(),account_id))

def users():
    with connection() as db:
        return [dict(r) for r in db.execute('SELECT * FROM access ORDER BY granted_at DESC')]

def revoke(user_id):
    with connection() as db:
        db.execute('DELETE FROM access WHERE user_id=?', (user_id,))

def stats(user_id=None):
    with connection() as db:
        result = []
        for days in (1,7,30,None):
            where, args = 'owner_id IS NOT NULL', []
            if user_id is not None:
                where += ' AND owner_id=?'; args.append(user_id)
            if days:
                where += ' AND issued_at>=?'; args.append((datetime.now(timezone.utc)-timedelta(days=days)).isoformat())
            count = db.execute('SELECT count(*) FROM accounts WHERE '+where,args).fetchone()[0]
            result.append(f'{str(days)+" дн." if days else "Всё время"}: {count}')
        return '\n'.join(result)

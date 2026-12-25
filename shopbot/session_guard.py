"""Serialize access to copies of one authorization in cooperating bot processes."""
import asyncio
import hashlib
import os
import sqlite3
import time
import weakref
from contextlib import asynccontextmanager, closing
from pathlib import Path

from .paths import RUNTIME_DIR

LOCK_DIR = RUNTIME_DIR / 'session_locks'
_loops = weakref.WeakKeyDictionary()

def session_identity(path):
    path = Path(path).resolve()
    try:
        with closing(sqlite3.connect(path.as_uri() + '?mode=ro',uri=True,timeout=1)) as db:
            row = db.execute('SELECT auth_key FROM sessions LIMIT 1').fetchone()
        if row and row[0]:
            return hashlib.sha256(bytes(row[0])).hexdigest()
    except sqlite3.Error:
        pass
    text = str(path)
    if text.endswith('.telethon.session'):
        text = text[:-len('.telethon.session')] + '.session'
    return hashlib.sha256(os.path.normcase(text).encode()).hexdigest()

def _file_lock(handle):
    if os.name == 'nt':
        import msvcrt
        handle.seek(0)
        msvcrt.locking(handle.fileno(),msvcrt.LK_NBLCK,1)
    else:
        import fcntl
        fcntl.flock(handle.fileno(),fcntl.LOCK_EX | fcntl.LOCK_NB)

def _file_unlock(handle):
    if os.name == 'nt':
        import msvcrt
        handle.seek(0)
        msvcrt.locking(handle.fileno(),msvcrt.LK_UNLCK,1)
    else:
        import fcntl
        fcntl.flock(handle.fileno(),fcntl.LOCK_UN)

@asynccontextmanager
async def session_guard(path, timeout=30):
    key = await asyncio.to_thread(session_identity,path)
    loop_locks = _loops.setdefault(asyncio.get_running_loop(),weakref.WeakValueDictionary())
    lock = loop_locks.get(key)
    if lock is None:
        lock = asyncio.Lock(); loop_locks[key] = lock
    try:
        await asyncio.wait_for(lock.acquire(),timeout=timeout)
    except asyncio.TimeoutError:
        raise TimeoutError('Аккаунт занят другой операцией. Повторите позже.') from None
    handle = None
    acquired = False
    try:
        LOCK_DIR.mkdir(parents=True,exist_ok=True)
        handle = (LOCK_DIR/(key+'.lock')).open('a+b')
        if handle.tell() == 0:
            handle.write(b'0'); handle.flush()
        deadline=time.monotonic()+timeout
        while True:
            try:
                _file_lock(handle); acquired=True; break
            except OSError:
                if time.monotonic() >= deadline:
                    raise TimeoutError('Аккаунт занят другим процессом. Повторите позже.') from None
                await asyncio.sleep(.1)
        yield
    finally:
        if handle is not None:
            try:
                if acquired: _file_unlock(handle)
            finally: handle.close()
        lock.release()

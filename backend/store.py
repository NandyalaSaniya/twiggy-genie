"""Persistent per-user aggregate, serialized for atomic cart/confirmation/order writes."""
import os, sqlite3, json, hashlib, secrets, time, uuid
from contextlib import contextmanager
from pathlib import Path

DATABASE_URL = os.getenv("DATABASE_URL", "sqlite:///./twiggy.db")
PG = DATABASE_URL.startswith(("postgres://", "postgresql://"))
def connect():
    if PG:
        import psycopg
        from psycopg.rows import dict_row
        return psycopg.connect(DATABASE_URL.replace("postgres://","postgresql://",1), row_factory=dict_row)
    path = DATABASE_URL.removeprefix("sqlite:///")
    c = sqlite3.connect(path, timeout=15)
    c.row_factory = sqlite3.Row
    c.execute("PRAGMA foreign_keys=ON")
    return c

def execute(c, sql, args=()):
    return c.execute(sql.replace("?", "%s") if PG else sql, args)

@contextmanager
def transaction(write=False):
    c=connect()
    try:
        if not PG and write: c.execute("BEGIN IMMEDIATE")
        yield c
        c.commit()
    except BaseException:
        c.rollback()
        raise
    finally: c.close()

def init():
    with transaction(True) as c:
        execute(c,"CREATE TABLE IF NOT EXISTS users (id TEXT PRIMARY KEY, email TEXT UNIQUE NOT NULL, password_hash TEXT NOT NULL, state TEXT NOT NULL)")
        execute(c,"CREATE TABLE IF NOT EXISTS tokens (digest TEXT PRIMARY KEY, user_id TEXT NOT NULL REFERENCES users(id), expires BIGINT NOT NULL)")
        execute(c,"CREATE INDEX IF NOT EXISTS tokens_user ON tokens(user_id)")

def as_text(value): return value.decode("utf-8") if isinstance(value,bytes) else value
def digest(token): return hashlib.sha256(token.encode()).hexdigest()
def hash_password(password, salt=None):
    salt = salt or secrets.token_hex(16)
    return salt+":"+hashlib.scrypt(password.encode(),salt=bytes.fromhex(salt),n=16384,r=8,p=1,dklen=32).hex()

def token_for(c, uid):
    token=secrets.token_urlsafe(40)
    execute(c,"INSERT INTO tokens VALUES (?,?,?)",(digest(token),uid,int(time.time())+7*86400))
    return token

def create_user(email,password,profile):
    uid=uuid.uuid4().hex
    s={"profile":profile,"cart":{},"constraints":{},"revision":0,"confirmation":None,"challenge":None,"orders":{},"chat":None}
    with transaction(True) as c:
        if execute(c,"SELECT id FROM users WHERE email=?",(email,)).fetchone(): raise ValueError("Email already registered")
        execute(c,"INSERT INTO users VALUES (?,?,?,?)",(uid,email,hash_password(password),json.dumps(s)))
        return token_for(c,uid)

def login(email,password):
    with transaction(True) as c:
        row=execute(c,"SELECT id,password_hash FROM users WHERE email=?",(email,)).fetchone()
        if not row: raise ValueError("Invalid email or password")
        stored=as_text(row["password_hash"])
        if not secrets.compare_digest(stored,hash_password(password,stored.split(":")[0])):raise ValueError("Invalid email or password")
        return token_for(c,as_text(row["id"]))

def identify(token):
    if not token: return None
    with transaction() as c:
        row=execute(c,"SELECT user_id FROM tokens WHERE digest=? AND expires>?",(digest(token),int(time.time()))).fetchone()
        return as_text(row["user_id"]) if row else None

def revoke(token):
    with transaction(True) as c: execute(c,"DELETE FROM tokens WHERE digest=?",(digest(token),))

@contextmanager
def state(uid,write=False):
    with transaction(write) as c:
        row=execute(c,"SELECT state FROM users WHERE id=?"+(" FOR UPDATE" if PG and write else ""),(uid,)).fetchone()
        if not row: raise ValueError("Unknown user")
        s=json.loads(row["state"])
        yield s
        if write: execute(c,"UPDATE users SET state=? WHERE id=?",(json.dumps(s),uid))

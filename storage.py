import asyncio
import json
import logging
import os
import asyncpg
from catalog import NAMES, LUNA

SCHEMA = '''
CREATE TABLE IF NOT EXISTS nh_users (
 uid bigint PRIMARY KEY, model text NOT NULL DEFAULT 'gpt-6-luna',
 prefs jsonb NOT NULL DEFAULT '{}'::jsonb, created_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS nh_turns (
 id bigserial PRIMARY KEY, uid bigint NOT NULL REFERENCES nh_users(uid) ON DELETE CASCADE,
 model text NOT NULL, question text NOT NULL, answer text NOT NULL, created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS nh_context ON nh_turns(uid,model,id DESC);
CREATE TABLE IF NOT EXISTS nh_requests (
 uid bigint NOT NULL REFERENCES nh_users(uid) ON DELETE CASCADE, mid bigint NOT NULL,
 model text NOT NULL, kind text NOT NULL, status text NOT NULL DEFAULT 'started',
 job_id text, voice boolean NOT NULL DEFAULT false, web boolean NOT NULL DEFAULT false,
 prompt_tokens bigint DEFAULT 0, completion_tokens bigint DEFAULT 0,
 created_at timestamptz NOT NULL DEFAULT now(), PRIMARY KEY(uid,mid)
);
CREATE INDEX IF NOT EXISTS nh_daily ON nh_requests(created_at);
CREATE INDEX IF NOT EXISTS nh_user_daily ON nh_requests(uid,kind,created_at DESC);
'''

def number(name, default):
    value = int(os.getenv(name,str(default)))
    if value < 1:
        raise ValueError(name)
    return value

async def connect():
    env = os.environ
    db = await asyncpg.create_pool(host=env['PGHOST'], port=number('PGPORT',5432),
        user=env['PGUSER'], password=env['PGPASSWORD'], database=env['PGDATABASE'],
        ssl=env.get('PGSSLMODE','prefer'), min_size=1, max_size=5, timeout=12,
        command_timeout=15, server_settings={'timezone':'UTC'})
    async with db.acquire() as c, c.transaction():
        await c.execute('SELECT pg_advisory_xact_lock(38720260)')
        await c.execute(SCHEMA)
    return db

async def cleanup(db):
    while True:
        try:
            await db.execute('DELETE FROM nh_turns WHERE created_at < now() - make_interval(days => 7)')
            await db.execute('DELETE FROM nh_requests WHERE created_at < now() - make_interval(days => 30)')
        except Exception as exc:
            logging.warning('cleanup: %s',type(exc).__name__)
        await asyncio.sleep(3600)

async def profile(db,uid):
    await db.execute('INSERT INTO nh_users(uid) VALUES($1) ON CONFLICT DO NOTHING',uid)
    row = await db.fetchrow('SELECT model,prefs FROM nh_users WHERE uid=$1',uid)
    return row['model'] if row['model'] in NAMES else LUNA, json.loads(row['prefs'])

async def save(db,uid,model,prefs):
    await db.execute('UPDATE nh_users SET model=$2,prefs=$3::jsonb WHERE uid=$1',uid,model,json.dumps(prefs))

async def reserve(db, uid, mid, model, kind, voice):
    per = number('DAILY_TEXT',30) if kind == 'text' else number('DAILY_IMAGE',3)
    async with db.acquire() as c, c.transaction():
        await c.execute('SELECT pg_advisory_xact_lock(38720261)')
        row = await c.fetchrow('''SELECT count(*) AS total,
          count(*) FILTER (WHERE uid=$1 AND kind=$2) AS personal
          FROM nh_requests WHERE created_at >= CURRENT_DATE''',uid,kind)
        if row['total'] >= number('DAILY_TOTAL',100) or row['personal'] >= per:
            return 'Дневной лимит исчерпан. Обновление в 00:00 UTC.'
        ok = await c.fetchval('''INSERT INTO nh_requests(uid,mid,model,kind,voice)
            VALUES ($1,$2,$3,$4,$5) ON CONFLICT DO NOTHING RETURNING true''',uid,mid,model,kind,voice)
        if not ok:
            return 'Это сообщение уже принято.'

async def history(db,uid,model):
    rows = await db.fetch('''SELECT question,answer FROM nh_turns WHERE uid=$1 AND model=$2
        AND created_at >= now() - interval '7 days' ORDER BY id DESC LIMIT 6''',uid,model)
    out = []
    for row in reversed(rows):
        out.extend([{'role':'user','content':row['question']},{'role':'assistant','content':row['answer']}])
    return out

async def remember(db,uid,model,question,answer):
    async with db.acquire() as c, c.transaction():
        await c.execute('INSERT INTO nh_turns(uid,model,question,answer) VALUES($1,$2,$3,$4)',uid,model,question[:4096],answer[:5000])
        await c.execute('''DELETE FROM nh_turns WHERE uid=$1 AND model=$2 AND id NOT IN
            (SELECT id FROM nh_turns WHERE uid=$1 AND model=$2 ORDER BY id DESC LIMIT 6)''',uid,model)

async def finish(db,uid,mid,status,usage):
    await db.execute('''UPDATE nh_requests SET status=$3,web=$4,prompt_tokens=$5,completion_tokens=$6
        WHERE uid=$1 AND mid=$2''',uid,mid,status,usage.web,usage.input,usage.output)

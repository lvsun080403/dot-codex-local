"""Queue one message in an existing local Codex thread and verify its receipt.

Portable edition of dot-codex-local. It uses only the Python standard library and the
official Codex desktop CLI's read/queue operations. It never writes Codex data directly,
starts a background daemon, or changes accounts, proxy settings or session locks.
"""
import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import subprocess
import sys
import time

UUID = r'[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}'


def codex_home():
    """The active Codex profile. DOT_CODEX_HOME exists mainly for tests/portable setups."""
    return Path(os.environ.get('DOT_CODEX_HOME') or os.environ.get('CODEX_HOME') or Path.home() / '.codex').expanduser()


def receipts_root():
    explicit = os.environ.get('DOT_CODEX_LOCAL_RECEIPTS')
    if explicit:
        return Path(explicit).expanduser()
    if os.name == 'nt':
        base = os.environ.get('LOCALAPPDATA') or str(Path.home() / 'AppData/Local')
        return Path(base) / 'DotCodexLocal/receipts'
    return Path(os.environ.get('XDG_STATE_HOME') or str(Path.home() / '.local/state')) / 'dot-codex-local/receipts'


HOME = codex_home()
RECEIPTS = receipts_root()

def fail(s):
    raise ValueError(s)

def verify_host():
    """Refuse to act on a redirected or incomplete profile. No machine-name allowlist."""
    if HOME.resolve() != HOME:
        fail('profile directory must not be a symlink')
    active = os.environ.get('CODEX_HOME')
    if active and Path(active).resolve() != HOME:
        fail('different CODEX_HOME, refusing cross-profile delivery')
    if not (HOME / 'session_index.jsonl').is_file():
        fail('no Codex session index in the active profile')


def package_executables():
    """Find the official Microsoft Store Codex executable without pinning its version."""
    if os.name != 'nt':
        return
    roots = []
    for key in ('ProgramFiles', 'ProgramW6432'):
        if os.environ.get(key):
            roots.append(Path(os.environ[key]) / 'WindowsApps')
    program_files = os.environ.get('ProgramFiles', r'C:\Program Files')
    roots.append(Path(program_files) / 'WindowsApps')
    seen = set()
    for root in roots:
        if root in seen:
            continue
        seen.add(root)
        try:
            entries = list(root.glob('OpenAI.Codex_*_x64__*/app/resources/codex.exe'))
        except OSError:
            continue
        for candidate in entries:
            # Confirm the layout of the package, not just the file name.
            if (re.fullmatch(r'OpenAI\.Codex_[0-9.]+_x64__[a-z0-9]+', candidate.parents[2].name)
                    and candidate.parent == candidate.parents[2] / 'app/resources'
                    and candidate.name.lower() == 'codex.exe'):
                yield candidate

def cli():
    override = os.environ.get('DOT_CODEX_CLI')
    if override:
        p = Path(override).expanduser().resolve()
        if p.is_file():
            return p
        fail('DOT_CODEX_CLI does not name a file')
    for name in ('codex.exe', 'codex'):
        found = shutil.which(name)
        if found:
            return Path(found).resolve()
    for candidate in package_executables():
        if candidate.is_file():
            return candidate.resolve()
    fail('official Windows Codex CLI not found (set DOT_CODEX_CLI to its full path)')

def records(stream):
    for line in stream:
        try:
            data=json.loads(line)
        except (ValueError,UnicodeError):
            continue
        if isinstance(data,dict):
            yield data

def locate(key,by_name=False):
    key=key.strip()
    is_id=bool(re.fullmatch(UUID,key.lower()))
    if not is_id and (not by_name or not key):
        fail('exact local thread UUID required')
    names={}
    with (HOME/'session_index.jsonl').open('rb') as stream:
        for row in records(stream):
            if row.get('id'):
                names[row['id']]=row.get('thread_name','')
    ids=[key.lower()] if is_id else [i for i,n in names.items() if n==key]
    if len(ids)!=1 or not re.fullmatch(UUID,ids[0]):
        fail('missing or ambiguous name, specify a single UUID')
    tid=ids[0]
    base=HOME/'sessions'
    paths=list(base.glob('*/*/*/rollout-*-'+tid+'.jsonl'))
    if len(paths)!=1 or not paths[0].resolve().is_relative_to(base) or base.resolve()!=base:
        fail('no unique unarchived primary rollout')
    f=paths[0]
    with f.open('rb') as stream:
        meta=json.loads(stream.readline())
    p=meta.get('payload',{})
    if meta.get('type')!='session_meta' or p.get('id')!=tid or isinstance(p.get('source'),dict):
        fail('thread identity or type mismatch')
    return dict(thread=tid,title=names.get(tid,''),profile='primary'),f

def digest(tid,text):
    return hashlib.sha256((tid+'\0'+text.replace('\r\n','\n').strip()).encode()).hexdigest()

def observe(f,tid,token,since,reply=False,offset=0):
    found=None
    with f.open('rb') as stream:
        if offset and f.stat().st_size>=offset:
            stream.seek(offset)
        for row in records(stream):
            p=row.get('payload') or {}
            if found and row.get('type')=='event_msg' and p.get('type') in ('task_complete','task_started','turn_aborted'):
                break
            if row.get('type')!='response_item' or p.get('type')!='message':
                continue
            role=p.get('role')
            if role not in ('user','assistant'):
                continue
            stamp=row.get('timestamp','')
            if stamp<since:
                continue
            text='\n'.join(c.get('text','') for c in p.get('content',[]) if c.get('type') in ('input_text','output_text','text'))
            if role=='user':
                if found:
                    break
                if digest(tid,text)==token:
                    found=dict(status='received',received_at=stamp)
            elif found and p.get('phase')=='final_answer':
                found.update(status='replied',replied_at=stamp)
                if reply:
                    found['reply']=text
                break
    return found

def stamp(t):
    return datetime.fromtimestamp(t,timezone.utc).isoformat(timespec='milliseconds').replace('+00:00','Z')

def receipt_path(tid,token):
    if not re.fullmatch('[a-f0-9]{64}',token):
        fail('invalid receipt')
    return RECEIPTS/tid/(token+'.json')

def status(f,tid,token,reply=False):
    rec=json.loads(receipt_path(tid,token).read_text(encoding='utf8'))
    if rec['thread']!=tid or rec['receipt']!=token:
        fail('receipt mismatch')
    found=observe(f,tid,rec.get('content_hash',token),rec['since'],reply,rec.get('offset',0))
    if found:
        rec.update(found)
    elif rec['status']=='queued':
        try:
            db=sqlite3.connect((HOME/'queue_1.sqlite').as_uri()+'?mode=ro',uri=True,timeout=1)
            try:
                db.execute('pragma query_only=1')
                queued=db.execute('select 1 from queued_items where thread_id=? and id=?',
                                  (tid,rec['queue_id'])).fetchone()
            finally:
                db.close()
            if not queued:
                rec['status']='left_queue_unconfirmed'
        except sqlite3.Error:
            rec['status']='queue_state_unknown'
    return rec

def submit(f,tid,text,repeat_key=None):
    if not text.strip() or '\0' in text or len(text.encode('utf-16-le'))>24000:
        fail('empty, invalid or oversized message')
    path=cli()
    token=digest(tid,text)
    content_hash=token
    if repeat_key:
        if not re.fullmatch(r'[a-zA-Z0-9_-]{6,80}',repeat_key):
            fail('use a stable, unique request identifier')
        previous=status(f,tid,token)
        if previous['status'] not in ('replied','left_queue_unconfirmed'):
            fail('previous delivery unresolved')
        token=digest(tid,token+'@'+repeat_key)
    dest=receipt_path(tid,token)
    dest.parent.mkdir(parents=True,exist_ok=True)
    if dest.exists():
        return dict(status(f,tid,token),duplicate=True)
    recent=observe(f,tid,content_hash,stamp(time.time()-900)) if not repeat_key else None
    if recent:
        return dict(recent,duplicate=True)
    rec=dict(thread=tid,receipt=token,status='unknown',since=stamp(time.time()),offset=f.stat().st_size)
    if repeat_key:
        rec['content_hash']=content_hash
    try:
        with dest.open('x',encoding='utf8') as h:
            json.dump(rec,h)
    except FileExistsError:
        return dict(status='pending',receipt=token,duplicate=True)
    try:
        run=subprocess.run([str(path),'queue','--thread',tid,'--message='+text],
            stdin=subprocess.DEVNULL,capture_output=True,timeout=35,encoding='utf8',
            errors='replace',cwd=str(Path(__file__).parent),shell=False,
            env=dict(os.environ,CODEX_HOME=str(HOME)))
        m=re.search(r'Queued message ('+UUID+r') for thread '+re.escape(tid)+r'\.',run.stdout)
        if m and run.returncode==0:
            rec.update(status='queued',queue_id=m.group(1))
        else:
            rec.update(exit_code=run.returncode,detail='No verified receipt. Do not resend.')
            for name in ('access is denied','os error 5','no rollout found','not found','permission denied','database is locked','active writer','login required'):
                if name in run.stderr.lower():
                    rec['detail']=name
                    break
    except (OSError,subprocess.TimeoutExpired) as exc:
        rec['detail']=type(exc).__name__
    tmp=dest.with_suffix('.partial')
    tmp.write_text(json.dumps(rec),encoding='utf8')
    os.replace(tmp,dest)
    return status(f,tid,token)

def main():
    a=argparse.ArgumentParser(description='Queue a message in an existing local Codex thread and verify it.')
    a.add_argument('action',choices=['find','send','status','check'])
    a.add_argument('target')
    a.add_argument('value',nargs='?')
    a.add_argument('--reply',action='store_true')
    a.add_argument('--repeat-key')
    a.add_argument('--version',action='version',version='dot-codex-local 1.0.0')
    args=a.parse_args()
    verify_host()
    meta,f=locate(args.target,args.action=='find')
    tid=meta['thread']
    if args.action=='find':
        return dict(meta,cli=cli().name,latest_user=last_user(f))
    if not args.value:
        fail('missing text or receipt')
    if args.action=='send':
        return dict(meta,**{k:v for k,v in submit(f,tid,args.value,args.repeat_key).items() if k!='thread'})
    if args.action=='status':
        return status(f,tid,args.value,args.reply)
    token=digest(tid,args.value)
    if receipt_path(tid,token).exists():
        return status(f,tid,token,args.reply)
    return observe(f,tid,token,stamp(time.time()-86400),args.reply) or dict(status='not_observed')

def last_user(f):
    last=None
    with f.open('rb') as stream:
        for j in records(stream):
            if j.get('type')=='response_item' and j['payload'].get('role')=='user':
                last=j['timestamp']
    return last

if __name__=='__main__':
    try:
        print(json.dumps(main(),ensure_ascii=False))
    except (ValueError,OSError,KeyError,TypeError) as exc:
        print(json.dumps(dict(status='stopped',error=str(exc)),ensure_ascii=False))
        sys.exit(1)

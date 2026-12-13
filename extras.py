import argparse, json, os, shutil, sqlite3, sys, urllib.request
from pathlib import Path


def database():
    # Use INSTACLI_RUNTIME_DIR for isolated runtime state
    runtime_dir = os.environ.get("INSTACLI_RUNTIME_DIR", os.path.expanduser("~/.local/state/instacli"))
    return Path(os.environ.get("INSTACLI_STORE_DIR",runtime_dir)).expanduser().resolve() / 'messages.db'


def store_cmd(a):
    path = database()
    if a.cmd == 'doctor':
        try:
            with urllib.request.urlopen('http://127.0.0.1:9222/json/version', timeout=3) as r:
                chrome = json.load(r).get('Browser')
        except (OSError, ValueError):
            chrome = None
        print(json.dumps(dict(chrome=chrome, store_exists=path.is_file(), ffmpeg=bool(shutil.which('ffmpeg')), ffprobe=bool(shutil.which('ffprobe')))))
        return 0 if chrome else 1
    if a.cmd == 'sync':
        from ig_client import IGClient
        from ig_thread_ref import resolve_thread
        c = IGClient(verbose=False)
        try:
            c.ensure_tab(); tid, _ = resolve_thread(c, a.thread)
            rows, thread = c.thread_messages(tid, limit=a.limit)
            if not thread: raise ValueError('thread não retornada pelo Instagram')
        finally: c.close()
        print(json.dumps({'thread_id':tid,'indexed':save(tid,rows)})); return
    if a.cmd == 'sync-recent':
        # Read up to 5 inbox threads, index up to 20 latest messages each via extras.save
        # No send/mark-seen, prints counts only
        from ig_client import IGClient
        c = IGClient(verbose=False)
        total_threads = 0
        total_messages = 0
        try:
            c.ensure_tab()
            threads = c.list_threads()[:5]  # up to 5 threads
            for th in threads:
                tid = th.get('thread_id')
                if not tid:
                    continue
                rows, thread = c.thread_messages(tid, limit=20)  # up to 20 messages each
                if thread:
                    n = save(tid, rows[:20])
                    total_threads += 1
                    total_messages += n
            print(json.dumps({'threads_indexed': total_threads, 'messages_indexed': total_messages}, ensure_ascii=False))
        finally:
            c.close()
        return
    if not a.query.strip(): raise ValueError('consulta vazia')
    if not path.is_file(): raise ValueError('índice ausente; rode sync THREAD primeiro')
    with sqlite3.connect(path.as_uri() + '?mode=ro', uri=True) as db:
        rows = db.execute('SELECT tid,id,text,ts FROM msg WHERE instr(lower(text),lower(?))>0 AND (? IS NULL OR tid=?) ORDER BY ts DESC,id DESC LIMIT ?', (a.query,a.thread,a.thread,a.limit)).fetchall()
    print(json.dumps([dict(zip(('thread_id','id','text','timestamp_ms'),r)) for r in rows], ensure_ascii=False))


def save(tid, rows):
    path = database()
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    os.close(os.open(path, os.O_CREAT | os.O_RDWR, 0o600))
    records = [(tid, r['id'], r.get('text'), r.get('timestamp_ms')) for r in rows if r.get('id')]
    with sqlite3.connect(path) as db:
        db.execute('CREATE TABLE IF NOT EXISTS msg(tid TEXT,id TEXT,text TEXT,ts INTEGER,PRIMARY KEY(tid,id))')
        db.executemany('INSERT OR REPLACE INTO msg VALUES(?,?,?,?)', records)
    return len(records)


def positive(s):
    n = int(s)
    if not 1 <= n <= 1000: raise argparse.ArgumentTypeError('use 1 a 1000')
    return n


def add(sub):
    from activity_status import command as activity_command
    p = sub.add_parser('activity-status', help='consulta ou altera a visibilidade do status de atividade')
    p.add_argument('action', choices=('status', 'on', 'off'))
    p.set_defaults(func=activity_command)
    sub.add_parser('doctor', help='diagnóstico local de CDP e mídia (JSON)').set_defaults(func=store_cmd)
    p = sub.add_parser('sync', help='indexa uma página da conversa, sem marcar visto')
    p.add_argument('thread')
    p.add_argument('--limit', type=positive, default=20)
    p.set_defaults(func=store_cmd)
    p = sub.add_parser('sync-recent', help='indexa até 5 threads recentes (até 20 msgs cada), sem send/mark-seen, imprime contagens')
    p.set_defaults(func=store_cmd)
    p = sub.add_parser('messages')
    s = p.add_subparsers(required=True)
    q = s.add_parser('search', help='busca offline no índice SQLite')
    q.add_argument('query')
    q.add_argument('--thread')
    q.add_argument('--limit', type=positive, default=20)
    q.set_defaults(func=store_cmd)
    p = sub.add_parser('media', help='extrai mídia por thread e mensagem')
    p.add_argument('thread')
    p.add_argument('message_id')
    p.add_argument('--force', action='store_true')
    p.set_defaults(func=media)
    p = sub.add_parser('send-mim', help='envio compatível com o wrapper do cron')
    p.add_argument('thread')
    p.add_argument('text', nargs='+')
    p.add_argument('--split', nargs='+')
    p.set_defaults(func=mim)


def media(a):
    import ig_media
    if a.force: ig_media._cache_set(str(a.message_id), {'ok': False, 'ts': 0})
    out = ig_media.extract(a.thread, a.message_id, verbose=False)
    print(json.dumps(out, ensure_ascii=False))
    return 0 if out.get('ok') else 1


def mim(a):
    import send_mim
    sys.argv = ['send-mim', a.thread, *a.text] + (['--split', *a.split] if a.split else [])
    return send_mim.main()
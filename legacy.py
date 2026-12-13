#!/usr/bin/env python3
"""
instacli — Instagram CLI for Hermes (equivalent to wacli, but for Instagram)

Talks to Instagram Web via CDP (Chrome on port 9222, user profile).
Why not instagrapi/instagram-private-api: web sessionid is only accepted by
the web GraphQL API; the private (mobile) API revokes the session (403
login_required and Instagram kills the cookie in Chrome). Via web GraphQL
the session survives.

Usage:
  instacli inbox [--limit N] [--json]
  instacli read <thread> [--limit N] [--mark-seen] [--json]
  instacli send <thread> --text "TEXT"
  instacli reply <thread> --message-id ID --text "TEXT"
  instacli session status
  instacli profile <username>

Legacy alias: `ig` (same binary).
"""
import argparse
import json
import sys
import time
from pathlib import Path


from ig_client import IGClient, evaluate
# ig_login_sso functions removed: cookies_now exports all cookies (unsafe)
# find_ig_page, page_state kept for internal use only

ZWSP = "\u200b"


from ig_thread_ref import resolve_thread, from_owner, from_bot


def cmd_inbox(args):
    c = IGClient(verbose=False)
    c.ensure_tab()
    ths = c.list_threads()
    if args.search:
        termo = args.search.lower()
        hits = [t for t in ths
                if termo in (t.get("username") or "").lower()
                or termo in (t["raw"].get("thread_title") or "").lower()]
        ths = hits
    if args.json:
        out = []
        for t in ths[: args.limit]:
            out.append({
                "thread_id": t["thread_id"],
                "username": t.get("username"),
                "title": t["raw"].get("thread_title"),
                "last_activity_ms": t.get("ts_ms"),
                "unread": t.get("unread"),
            })
        print(json.dumps(out, ensure_ascii=False, indent=2))
    else:
        for t in ths[: args.limit]:
            unread = " [UNREAD]" if t.get("unread") else ""
            print(f"{t['thread_id']}  @{t.get('username')} — {t['raw'].get('thread_title')!r}{unread}")
    c.close()


def cmd_read(args):
    c = IGClient(verbose=False)
    c.ensure_tab()
    tid, meta = resolve_thread(c, args.thread)
    msgs, thread = c.thread_messages(tid, limit=args.limit)
    if args.mark_seen:
        try:
            c.cdp.send("Page.navigate", {"url": f"https://www.instagram.com/direct/t/{tid}/"},
                       session_id=c.sid, timeout=60)
            time.sleep(4)
        except Exception:
            pass
    if args.json:
        print(json.dumps({
            "thread_id": tid,
            "username": meta.get("username"),
            "title": thread.get("thread_title"),
            "messages": [{
                "id": m["id"],
                "text": m["text"],
                "from_me": from_owner(m, c.my_fbid),
                "sender": m.get("sender_name"),
                "timestamp_ms": m.get("timestamp_ms"),
                "is_bot": from_bot(m, c.my_fbid),
                "is_media": m.get("is_media"),
            } for m in msgs],
        }, ensure_ascii=False, indent=2))
    else:
        print(f"=== {meta.get('username')} | {thread.get('thread_title')} ===")
        for m in msgs:
            who = "ME" if from_owner(m, c.my_fbid) else (m.get("sender_name") or "?")
            tag = " [BOT]" if from_bot(m, c.my_fbid) else ""
            print(f"  [{who}]{tag}: {m.get('text')}")
    c.close()


def cmd_mark_seen(args):
    """Abre a thread no browser → o web app marca como lida (blue tick)."""
    c = IGClient(verbose=False)
    c.ensure_tab()
    tid, meta = resolve_thread(c, args.thread)
    c.cdp.send("Page.navigate", {"url": f"https://www.instagram.com/direct/t/{tid}/"},
               session_id=c.sid, timeout=60)
    time.sleep(5)
    c.close()
    print(json.dumps({"marked": True, "thread_id": tid,
                      "username": meta.get("username")}, ensure_ascii=False))


def cmd_send(args):
    c = IGClient(verbose=False)
    c.ensure_tab()
    tid, meta = resolve_thread(c, args.thread)
    text = args.text
    if not args.raw:
        text = f"{text}{ZWSP}"     # bot authorship: invisible ZWSP
    c.send_text(tid, text)
    # verifica
    msgs, _ = c.thread_messages(tid, limit=3)
    ok = any((m.get("text") or "").startswith(args.text[:40]) for m in msgs)
    print(json.dumps({"sent": ok, "thread_id": tid, "username": meta.get("username"),
                      "zwsp": not args.raw}, ensure_ascii=False))
    c.close()


def cmd_reply(args):
    raise SystemExit('Quoted reply is not verified by the web backend; no message sent.')


def cmd_profile(args):
    c = IGClient(verbose=False)
    c.ensure_tab()
    c.cdp.send("Page.navigate", {"url": f"https://www.instagram.com/{args.username}/"},
               session_id=c.sid, timeout=60)
    time.sleep(6)
    info = evaluate(c.cdp, c.sid, """
    (() => {
      const t = document.body.innerText;
      return {url: location.href, text: t.slice(0, 700)};
    })()
    """)
    print(json.dumps(info, ensure_ascii=False, indent=2))
    c.close()


def cmd_session(args):
    if args.action == 'login':
        print('Sign in manually in the dedicated Chrome profile.', file=sys.stderr)
        return 1
    # Check availability without collecting browser cookies.
    c = IGClient(verbose=False)
    try:
        c.ensure_tab()
        c.list_threads()
        print(json.dumps({'logged_in': True}))
    finally: c.close()
    return 0


class CDPHelper:
    pass


def main():
    import os
    os.umask(0o077)
    # Hard timeout: o cron não pode travar num comando de browser
    import signal

    def _timeout(signum, frame):
        print(json.dumps({"error": "timeout (180s) na operação IG"}, ensure_ascii=False))
        raise SystemExit(124)

    signal.signal(signal.SIGALRM, _timeout)
    signal.alarm(180)

    p = argparse.ArgumentParser(prog="instacli", description="Instagram CLI for Hermes (estilo wacli)")
    sub = p.add_subparsers(dest="cmd", required=True)

    pi = sub.add_parser("inbox", help="lista threads da DM")
    pi.add_argument("--limit", "-l", type=int, default=20)
    pi.add_argument("--search", help="filtra por username ou título")
    pi.add_argument("--json", "-o", action="store_true")
    pi.set_defaults(func=cmd_inbox)

    pr = sub.add_parser("read", help="lê mensagens de uma thread")
    pr.add_argument("thread")
    pr.add_argument("--limit", "-l", type=int, default=20)
    pr.add_argument("--mark-seen", action="store_true")
    pr.add_argument("--json", "-o", action="store_true")
    pr.set_defaults(func=cmd_read)

    pm = sub.add_parser("mark-seen", help="marca a thread como lida")
    pm.add_argument("thread")
    pm.set_defaults(func=cmd_mark_seen)

    ps = sub.add_parser("send", help="envia mensagem")
    ps.add_argument("thread")
    ps.add_argument("--text", "-t", required=True)
    ps.add_argument("--raw", action="store_true",
                    help="NÃO anexa ZWSP (mensagem do usuário real)")
    ps.set_defaults(func=cmd_send)

    prp = sub.add_parser("reply", help="responde mensagem específica")
    prp.add_argument("thread")
    prp.add_argument("--message-id", required=True)
    prp.add_argument("--text", "-t", required=True)
    prp.add_argument("--bot", action="store_true")
    prp.set_defaults(func=cmd_reply)

    pp = sub.add_parser("profile", help="perfil de um username")
    pp.add_argument("username")
    pp.set_defaults(func=cmd_profile)

    psess = sub.add_parser("session", help="status/login da sessão")
    psess.add_argument("action", choices=["status", "login"])
    psess.set_defaults(func=cmd_session)

    import extras, os
    p.add_argument('--version', action='version', version='instacli 1.0.1')
    p.add_argument('--read-only', action='store_true', help='sem mudanças no Instagram ou no índice local')
    extras.add(sub)
    args = p.parse_args()
    if args.read_only or os.getenv('INSTACLI_READONLY', '').lower() in ('1', 'true', 'yes'):
        if not (args.cmd in ('doctor', 'messages') or (args.cmd == 'activity-status' and args.action == 'status')):
            p.error('modo somente leitura: use doctor, messages search ou activity-status status')
    sys.exit(args.func(args) or 0)


if __name__ == "__main__":
    main()
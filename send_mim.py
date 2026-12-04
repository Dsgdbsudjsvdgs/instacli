#!/usr/bin/env python3
"""
ig-send-mim.py — Instagram send wrapper with ZWSP (mirrors wa-send-mim.sh)
EVERY bot text message passes here → adds invisible ZWSP at end.
Authorship: BOT = ends with ZWSP | USER = clean text.

Uses CDP/GraphQL web client (ig_client) - private API revokes session.

Usage:
  ig-send-mim.py <thread_id|username> "message"          # 1 msg
  ig-send-mim.py <thread_id> "msg1" --split "msg2" "msg3"  # burst
"""
import json
import sys
import time


from ig_client import IGClient

ZWSP = "\u200b"


from ig_thread_ref import resolve_thread as resolve


def main():
    if len(sys.argv) < 3:
        print('Usage: ig-send-mim.py <thread_id|username> "message" [--split "msg2" "msg3"]')
        sys.exit(1)

    target = sys.argv[1]
    if "--split" in sys.argv:
        i = sys.argv.index("--split")
        msgs = [" ".join(sys.argv[2:i]), *sys.argv[i + 1:]]
    else:
        msgs = [" ".join(sys.argv[2:])]

    c = IGClient(verbose=False)
    c.ensure_tab()
    tid, meta = resolve(c, target)
    enviados = []
    for m in msgs:
        texto = f"{m}{ZWSP}"
        c.send_text(tid, texto)
        enviados.append(texto)
        if len(msgs) > 1:
            time.sleep(6)

    # verification: read back
    try:
        lidos, _ = c.thread_messages(tid, limit=4)
        ok = any((x.get("text") or "").endswith(ZWSP) and
                 (x.get("text") or "").startswith(msgs[0][:30]) for x in lidos)
    except Exception:
        ok = None
    c.close()

    print(json.dumps({
        "sent": ok,
        "thread_id": tid,
        "username": meta.get("username"),
        "messages": len(enviados),
        "zwsp": True,
    }, ensure_ascii=False))


if __name__ == "__main__":
    main()
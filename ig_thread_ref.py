"""Conservative thread resolution for DM CLIs."""
def resolve_thread(client, ref):
    key = str(ref).strip().casefold()
    handle = key.startswith('@')
    if handle:
        key = key[1:]
    if not key:
        raise SystemExit('empty thread reference')
    threads = [t for t in client.list_threads() if t.get('thread_id')]
    title = lambda t: ((t.get('raw') or {}).get('thread_title') or '').casefold()
    if not handle and key.isdecimal():
        levels = [[t for t in threads if str(t['thread_id']) == key]]
    else:
        levels = [[t for t in threads if (t.get('username') or '').casefold() == key]]
        if not handle:
            levels.extend(([t for t in threads if title(t) == key],
                           [t for t in threads if key in title(t)]))
    for hits in levels:
        unique = {str(t['thread_id']): t for t in hits}
        if len(unique) > 1:
            raise SystemExit('ambiguous reference; use thread_id: ' + ', '.join(unique))
        if unique:
            t = next(iter(unique.values()))
            return t['thread_id'], t
    raise SystemExit(f'thread not found: {ref}')


def from_owner(message, viewer_id):
    sender = message.get('sender_fbid')
    return bool(sender and viewer_id and str(sender) == str(viewer_id))


def from_bot(message, viewer_id):
    return from_owner(message, viewer_id) and (message.get('text') or '').endswith('\u200b')
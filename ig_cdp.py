#!/usr/bin/env python3
"""
ig_cdp.py — Cliente CDP puro (Python) para Instagram Web.

Por que: o instagrapi (API mobile) NÃO aceita o sessionid web (403 login_required).
Mas o Chrome tem sessão web VÁLIDA — então chamamos a API do IG de dentro
da própria página (fetch same-origin + fingerprint real do browser = passa).

Uso:
    from ig_cdp import ig_fetch, ig_page_eval
    r = ig_fetch("/api/v1/direct_v2/inbox/?visual_message_return_type=unseen")
"""
import fcntl
import json
import os
import time
import urllib.request
import websocket

# Use INSTACLI_RUNTIME_DIR for isolated runtime state
RUNTIME_DIR = os.environ.get("INSTACLI_RUNTIME_DIR", os.path.expanduser("~/.local/state/instacli"))

CDP_HTTP = "http://127.0.0.1:9222"
IG_ORIGIN = "https://www.instagram.com"
IG_HOME = "https://www.instagram.com/"
IG_INBOX = "https://www.instagram.com/direct/inbox/"

STATE_DIR = os.path.join(RUNTIME_DIR, "cdp-state")
TARGET_FILE = os.path.join(STATE_DIR, "cdp_target.json")
TAB_LOCK_FILE = os.path.join(STATE_DIR, "cdp_tab.lock")


class CDP:
    """Cliente CDP mínimo: browser WS + Target/Page/Runtime."""

    def __init__(self, timeout=30):
        with urllib.request.urlopen(f"{CDP_HTTP}/json/version", timeout=5) as r:
            info = json.loads(r.read().decode())
        self.ws_url = info["webSocketDebuggerUrl"]
        self.ws = websocket.create_connection(self.ws_url, timeout=timeout, suppress_origin=True)
        self._id = 0
        self.session_id = None
        self._target_id = None

    def send(self, method, params=None, session_id=None, timeout=30):
        self._id += 1
        msg = {"id": self._id, "method": method, "params": params or {}}
        if session_id:
            msg["sessionId"] = session_id
        self.ws.send(json.dumps(msg))
        deadline = time.time() + timeout
        while time.time() < deadline:
            self.ws.settimeout(max(1, deadline - time.time()))
            try:
                resp = json.loads(self.ws.recv())
            except websocket.WebSocketTimeoutException:
                break
            if resp.get("id") == self._id:
                if "error" in resp:
                    raise RuntimeError(f"{method}: {resp['error']}")
                return resp.get("result", {})
        raise TimeoutError(f"{method} timeout")

    def close(self):
        try:
            self.ws.close()
        except Exception:
            pass


def _acquire_tab_lock():
    """Adquire lock exclusivo para criação/lookup da aba própria."""
    os.makedirs(STATE_DIR, exist_ok=True)
    lock_fd = open(TAB_LOCK_FILE, "w")
    fcntl.flock(lock_fd, fcntl.LOCK_EX)
    return lock_fd


def _release_tab_lock(lock_fd):
    try:
        fcntl.flock(lock_fd, fcntl.LOCK_UN)
    finally:
        lock_fd.close()


def _read_stored_target_id():
    """Lê targetId salvo da nossa aba dedicada."""
    try:
        with open(TARGET_FILE) as f:
            data = json.load(f)
            return data.get("target_id")
    except Exception:
        return None


def _write_stored_target_id(target_id):
    """Salva targetId da nossa aba dedicada."""
    os.makedirs(STATE_DIR, exist_ok=True)
    tmp = TARGET_FILE + ".tmp"
    with open(tmp, "w") as f:
        json.dump({"target_id": target_id, "updated": time.time()}, f)
    os.replace(tmp, TARGET_FILE)


def _get_target_info(target_id):
    """Busca info de um target específico via /json/list."""
    try:
        with urllib.request.urlopen(f"{CDP_HTTP}/json/list", timeout=5) as r:
            targets = json.loads(r.read().decode())
        for t in targets:
            if t.get("id") == target_id:
                return t
    except Exception:
        pass
    return None


def _target_is_alive(target_id):
    """Verifica se o target ainda existe e tem webSocketDebuggerUrl."""
    info = _get_target_info(target_id)
    return info is not None and info.get("webSocketDebuggerUrl") is not None


def _list_page_targets():
    """Return the active page targets from this Chrome instance."""
    try:
        with urllib.request.urlopen(f"{CDP_HTTP}/json/list", timeout=5) as r:
            return [t for t in json.loads(r.read().decode()) if t.get("type") == "page"]
    except Exception:
        return []


def _is_instagram_page(target):
    return "instagram.com" in (target.get("url") or "").lower()


def create_own_tab(cdp):
    """Create one background tab without opening another Chrome window."""
    result = cdp.send("Target.createTarget", {"url": "about:blank", "background": True})
    target_id = result["targetId"]
    session_id = cdp.send("Target.attachToTarget", {"targetId": target_id, "flatten": True})["sessionId"]
    cdp.send("Page.enable", {}, session_id=session_id)
    return target_id, session_id


def get_or_create_own_tab(cdp, navigate_url=IG_INBOX, wait=8):
    """Reuse one Instagram page; close duplicate Instagram tabs only."""
    lock_fd = _acquire_tab_lock()
    try:
        targets = _list_page_targets()
        by_id = {t.get("id"): t for t in targets if t.get("id")}
        stored_id = _read_stored_target_id()
        if stored_id in by_id:
            target_id = stored_id
        else:
            existing = [t for t in targets if _is_instagram_page(t)]
            target_id = existing[0].get("id") if existing else None

        if target_id:
            session_id = cdp.send("Target.attachToTarget", {"targetId": target_id, "flatten": True})["sessionId"]
            cdp.send("Page.enable", {}, session_id=session_id)
        else:
            target_id, session_id = create_own_tab(cdp)
        _write_stored_target_id(target_id)

        for target in targets:
            other_id = target.get("id")
            if other_id and other_id != target_id and _is_instagram_page(target):
                try:
                    cdp.send("Target.closeTarget", {"targetId": other_id})
                except Exception:
                    pass

        current_url = None
        try:
            from ig_cdp import evaluate
            st = evaluate(cdp, session_id, "(() => ({url: location.href}))()")
            current_url = st.get("url") if st else None
        except Exception:
            pass

        if current_url != navigate_url and not (current_url and "instagram.com" in current_url and "direct" in current_url):
            cdp.send("Page.navigate", {"url": navigate_url}, session_id=session_id, timeout=60)
            time.sleep(wait)
            try:
                st = evaluate(cdp, session_id, "(() => ({url: location.href}))()")
                current_url = st.get("url") if st else None
            except Exception:
                pass
        return session_id, current_url or navigate_url
    finally:
        _release_tab_lock(lock_fd)


def evaluate(cdp, session_id, js, timeout=60, await_promise=True):
    """Avalia JS na página e retorna o valor (JSON-serializável)."""
    res = cdp.send(
        "Runtime.evaluate",
        {
            "expression": js,
            "awaitPromise": await_promise,
            "returnByValue": True,
            "userGesture": True,
        },
        session_id=session_id,
        timeout=timeout,
    )
    if res.get("exceptionDetails"):
        raise RuntimeError(json.dumps(res["exceptionDetails"])[:500])
    return res.get("result", {}).get("value")



#!/usr/bin/env python3
"""
ig_client.py — Cliente Instagram Web via CDP (Chrome 9222, user profile).

POR QUE NÃO instagrapi: o sessionid do web não é aceito pela API mobile
(403 login_required). Já a API web (POST /www.instagram.com/api/graphql) aceita,
desde que seja chamada DE DENTRO da página do Chrome (cookies + fingerprint reais).

Arquitetura:
  - Templates de request (lsd/fb_dtsg/__dyn) capturados do app real via CDP Network
  - Replay via fetch in-page
  - Envio via DOM typing (Input.insertText + Enter) — método validado
  - Recuperação: se o replay falhar, re-captura templates navegando o inbox
"""
import json
import os
import sys
import time
import urllib.parse
import urllib.request
import websocket


from ig_cdp import CDP, evaluate, get_or_create_own_tab

# Use INSTACLI_RUNTIME_DIR for isolated runtime state (templates, target cache)
RUNTIME_DIR = os.environ.get("INSTACLI_RUNTIME_DIR", os.path.expanduser("~/.local/state/instacli"))
TEMPLATE_FILE = os.path.join(RUNTIME_DIR, "ig_templates.json")
IG_HOME = "https://www.instagram.com/"
IG_INBOX = "https://www.instagram.com/direct/inbox/"
IG_LOGIN = "https://www.instagram.com/accounts/login/"
GQL_URL = "https://www.instagram.com/api/graphql"


# ───────────────────────── templates ─────────────────────────
def load_templates():
    if os.path.exists(TEMPLATE_FILE):
        try:
            with open(TEMPLATE_FILE) as f:
                return json.load(f)
        except Exception:
            pass
    return {}


def save_templates(t):
    os.makedirs(os.path.dirname(TEMPLATE_FILE), exist_ok=True)
    with open(TEMPLATE_FILE, "w") as f:
        json.dump(t, f)


def capture_templates(cdp, sid, seconds=18):
    """Captura o body real dos requests GraphQL que o app web faz."""
    cdp.send("Network.enable", {}, session_id=sid)
    cdp.send("Page.enable", {}, session_id=sid)
    cdp.send("Page.navigate", {"url": IG_INBOX}, session_id=sid, timeout=60)

    tpl = load_templates()
    deadline = time.time() + seconds
    while time.time() < deadline:
        cdp.ws.settimeout(max(1, deadline - time.time()))
        try:
            msg = json.loads(cdp.ws.recv())
        except Exception:
            continue
        if msg.get("method") != "Network.requestWillBeSent":
            continue
        rq = msg["params"]["request"]
        if "instagram.com/api/graphql" not in rq["url"]:
            continue
        pd = rq.get("postData", "")
        if not pd:
            continue
        q = urllib.parse.parse_qs(pd)
        fn = q.get("fb_api_req_friendly_name", [""])[0]
        if fn in ("PolarisDirectInboxQuery", "IGDThreadDetailQuery"):
            tpl[fn] = pd
    save_templates(tpl)
    return tpl


# ───────────────────────── sessão ─────────────────────────
# _cookies() REMOVED: broad cookie export is unsafe for public release.
# Use in-page fetch with credentials:'include' instead (see gql()).


class IGClient:
    def __init__(self, verbose=True):
        self.cdp = CDP(timeout=45)
        self.sid = None
        self.verbose = verbose
        self.tpl = load_templates()
        # Viewer identity populated from thread_messages() response (no hardcoded IDs)
        self.my_fbid = None
        self.my_igid = None

    def log(self, *a):
        if self.verbose:
            print("[ig]", *a)

    # ---------- aba ---------- (usa aba própria dedicada)
    def ensure_tab(self, url=IG_INBOX, wait=8):
        """Garante a aba PRÓPRIA do cron (nunca mexe na aba do dono)."""
        self.sid, current_url = get_or_create_own_tab(self.cdp, navigate_url=url, wait=wait)

        st = self.state()
        if "/accounts/login" in st.get("url", ""):
            self.log("sessão expirada — Chrome profile must have a saved Instagram session")
            # No auto-click of specific profiles in public release
            raise RuntimeError("Instagram não está logado no Chrome (configure a sessão no profile do usuário)")

        # Se após login a URL não for a desejada, navega
        if st.get("url", "") != url and "direct/inbox" not in st.get("url", ""):
            self.cdp.send("Page.navigate", {"url": url}, session_id=self.sid, timeout=60)
            time.sleep(wait)
            st = self.state()

        if "/accounts/login" in st.get("url", ""):
            raise RuntimeError("Instagram não está logado no Chrome (profile do usuário)")
        return st

    def state(self):
        return evaluate(self.cdp, self.sid, """
        (() => ({url: location.href, title: document.title,
                 text: (document.body ? document.body.innerText : '').slice(0, 400)}))()
        """)

    # ---------- graphql ----------
    def gql(self, friendly_name, variables=None, patch=None, timeout=60):
        """Replay do GraphQL. variables=None → usa as capturadas verbatim (importante:
        PolarisDirectInboxQuery exige device_id_for_iris_subscription)."""
        tpl = self.tpl.get(friendly_name)
        if not tpl:
            self.refresh_templates()
            tpl = self.tpl.get(friendly_name)
        if not tpl:
            raise RuntimeError(f"sem template para {friendly_name}")

        def build(tpl):
            q = urllib.parse.parse_qs(tpl)
            base = json.loads(q["variables"][0]) if q.get("variables") else {}
            if variables:
                base.update(variables)
            if patch:
                base.update(patch)
            q["variables"] = [json.dumps(base, separators=(",", ":"))]
            q["fb_api_req_friendly_name"] = [friendly_name]
            return urllib.parse.urlencode(q, doseq=True)

        def call(body):
            js = """
            (async () => {
              const r = await fetch(%s, {method:'POST', credentials:'include',
                headers:{'Content-Type':'application/x-www-form-urlencoded',
                         'X-IG-App-ID':'936619743392459','X-Requested-With':'XMLHttpRequest'},
                body:%s});
              const t = await r.text(); let j=null; try{j=JSON.parse(t);}catch(e){}
              return {status:r.status, json:j, head:j?null:t.slice(0,300)};
            })()
            """ % (json.dumps(GQL_URL), json.dumps(body))
            return evaluate(self.cdp, self.sid, js, timeout=timeout)

        res = call(build(tpl))
        if res.get("status") != 200 or not res.get("json"):
            self.log(f"GQL {friendly_name} falhou ({res.get('status')}) → recapturando templates")
            self.refresh_templates()
            res = call(build(self.tpl[friendly_name]))
        return res

    def refresh_templates(self):
        self.log("capturando templates frescos...")
        self.cdp.send("Network.enable", {}, session_id=self.sid)
        self.tpl = capture_templates(self.cdp, self.sid)
        return self.tpl

    # ---------- leituras ----------
    def list_threads(self):
        res = self.gql("PolarisDirectInboxQuery")
        j = res.get("json") or {}
        mb = (j.get("data") or {}).get("get_slide_mailbox_for_iris_subscription") or {}
        edges = (mb.get("threads_by_folder") or {}).get("edges")
        if not isinstance(edges,list): raise RuntimeError("Inbox unavailable; check session or GraphQL schema")
        out = []
        for e in edges:
            th = (e.get("node") or {}).get("as_ig_direct_thread") or {}
            users = th.get("users") or []
            out.append({
                "thread_id": th.get("id"),
                "username": users[0].get("username") if users else None,
                "user_id": users[0].get("pk") if users else None,
                "full_name": users[0].get("full_name") if users else None,
                "ts_ms": th.get("last_activity_timestamp_ms"),
                "unread": th.get("unread_count") or th.get("is_unread") or 0,
                "subtype": th.get("thread_subtype"),
                "raw": th,
            })
        return out

    def thread_messages(self, thread_id, limit=20):
        res = self.gql("IGDThreadDetailQuery", patch={
            "min_uq_seq_id": None,
            "thread_fbid": thread_id,
            "__relay_internal__pv__IGDInitialMessagePageCountrelayprovider": limit,
        })
        j = res.get("json") or {}
        th = (j.get("data") or {}).get("get_slide_thread_nullable") or {}
        thread = th.get("as_ig_direct_thread") or th
        msgs = thread.get("slide_messages") or thread.get("messages") or {}
        edges = msgs.get("edges") if isinstance(msgs, dict) else (msgs or [])
        out = []
        for e in edges:
            n = e.get("node") or e
            content = n.get("content") or {}
            ctype = content.get("__typename", "")
            text = n.get("text_body")
            if text is None:
                text = content.get("text_body")
            if text is None and content.get("text_fragments"):
                text = " ".join(f.get("plaintext", "") for f in content["text_fragments"])
            sender = n.get("sender") or {}
            out.append({
                "id": n.get("message_id") or n.get("id"),
                "text": text,
                "sender_fbid": n.get("sender_fbid"),
                "sender_igid": sender.get("igid"),
                "sender_name": sender.get("name"),
                "timestamp_ms": n.get("timestamp_ms"),
                "content_type": n.get("content_type") or ctype,
                "is_media": "XMA" in ctype,
                "is_admin": "Admin" in ctype,
            })
        # viewer fbid (para autoria: "foi o usuário logado?")
        viewer = thread.get("viewer") or {}
        self.my_fbid = viewer.get("interop_messaging_user_fbid") or self.my_fbid
        self.my_igid = viewer.get("id") or self.my_igid
        return out, thread

    # ---------- envio (DOM typing) ----------
    def _type_sequencial(self, text):
        """Digita caractere a caractere via eventos de tecla reais.

        O IG web só mostra o balão "digitando..." quando o compositor recebe
        eventos de teclado (insertText sozinho pode não disparar o indicador).
        Fallback: se o compositor continuar vazio, usa insertText.
        """
        for ch in text:
            self.cdp.send("Input.dispatchKeyEvent",
                          {"type": "keyDown", "text": ch, "unmodifiedText": ch,
                           "key": ch, "windowsVirtualKeyCode": 0},
                          session_id=self.sid, timeout=10)
            self.cdp.send("Input.dispatchKeyEvent",
                          {"type": "keyUp", "key": ch, "windowsVirtualKeyCode": 0},
                          session_id=self.sid, timeout=10)
            time.sleep(0.08)

    def send_text(self, thread_id, text, verify=True):
        url = f"https://www.instagram.com/direct/t/{thread_id}/"
        self.cdp.send("Page.navigate", {"url": url}, session_id=self.sid, timeout=60)
        time.sleep(5)
        # espera composer
        for _ in range(10):
            ok = evaluate(self.cdp, self.sid, """
            (() => { const c=document.querySelector('div[role="textbox"][contenteditable="true"]');
                     if(c){c.focus(); return true;} return false; })()
            """)
            if ok:
                break
            time.sleep(1.5)
        else:
            raise RuntimeError("composer não apareceu")

        time.sleep(0.8)
        self._type_sequencial(text)
        # confere o que foi digitado; se não colou, usa insertText
        got = evaluate(self.cdp, self.sid, """
        (() => { const c=document.querySelector('div[role="textbox"][contenteditable="true"]');
                 return c ? (c.innerText||'') : null; })()
        """)
        if not got or not got.strip():
            self.cdp.send("Input.insertText", {"text": text}, session_id=self.sid, timeout=20)
            time.sleep(0.6)
        time.sleep(0.6)
        self.cdp.send("Input.dispatchKeyEvent",
                      {"type": "keyDown", "key": "Enter", "code": "Enter",
                       "windowsVirtualKeyCode": 13, "nativeVirtualKeyCode": 13},
                      session_id=self.sid, timeout=20)
        self.cdp.send("Input.dispatchKeyEvent",
                      {"type": "keyUp", "key": "Enter", "code": "Enter",
                       "windowsVirtualKeyCode": 13, "nativeVirtualKeyCode": 13},
                      session_id=self.sid, timeout=20)
        time.sleep(2.5)
        # FALLBACK: no IG web atual o Enter NÃO submete (composer fica com o texto).
        # O botão "Enviar" (aria-label) é o que realmente envia. Se o composer
        # ainda tiver conteúdo, clica no botão.
        comp = evaluate(self.cdp, self.sid, """
        (() => { const c=document.querySelector('div[role="textbox"][contenteditable="true"]');
                 return c ? (c.innerText||'').trim() : null; })()
        """)
        if comp:
            clicked = evaluate(self.cdp, self.sid, """
            (() => {
              const b=[...document.querySelectorAll('div[role="button"],button')]
                .find(e=>/^(Enviar|Send)$/i.test((e.getAttribute('aria-label')||'').trim()));
              if(!b) return false; b.click(); return true;
            })()
            """)
            if clicked:
                time.sleep(3.0)
        if verify:
            return evaluate(self.cdp, self.sid, """
            (() => {
              const c = document.querySelector('div[role="textbox"][contenteditable="true"]');
              return {composerVazio: c ? (c.innerText||'').trim().length <= 1 : null,
                      textoPresente: document.body.innerText.includes(%s)};
            })()
            """ % json.dumps(text[:60]))
        return {"ok": True}

    def close(self):
        self.cdp.close()



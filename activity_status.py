"""Manage Instagram Web's own activity-visibility setting via an isolated tab."""
import json
import time

from ig_cdp import CDP, create_own_tab, evaluate

URL = 'https://www.instagram.com/accounts/activity_status/'

# Fail closed if Instagram changes the page or displays a different control.
READ = r'''(() => {
  const switches = [...document.querySelectorAll('input[type="checkbox"][role="switch"]')];
  const text = document.body ? document.body.innerText : '';
  const label = /mostrar status da atividade|show activity status/i.test(text);
  return {url: location.href, count: switches.length, label,
          checked: switches.length === 1 ? switches[0].checked : null};
})()'''
CLICK = "document.querySelector('input[type=checkbox][role=switch]').click(); true"


def read_state(cdp, sid, timeout=20):
    deadline = time.monotonic() + timeout
    while True:
        state = evaluate(cdp, sid, READ)
        if state and state.get('url', '').split('?')[0] == URL and state.get('count') == 1 and state.get('label') and isinstance(state.get('checked'), bool):
            return state['checked']
        if time.monotonic() >= deadline:
            raise RuntimeError('Activity status control unavailable or ambiguous; check login, language and Instagram page')
        time.sleep(0.5)


def run(action):
    cdp = CDP(timeout=45)
    target = None
    try:
        target, sid = create_own_tab(cdp)
        cdp.send('Page.navigate', {'url': URL}, session_id=sid, timeout=60)
        before = read_state(cdp, sid)
        desired = {'on': True, 'off': False}.get(action)
        if desired is not None and before != desired:
            evaluate(cdp, sid, CLICK)
            time.sleep(3)
            # A fresh navigation verifies server persistence, not just optimistic UI.
            cdp.send('Page.navigate', {'url': URL}, session_id=sid, timeout=60)
            time.sleep(2)
            after = read_state(cdp, sid)
            if after != desired:
                raise RuntimeError('Instagram did not persist the requested setting; inspect the account before retrying')
        else:
            after = before
        return {'activity_status': 'on' if after else 'off', 'changed': before != after}
    finally:
        if target:
            try:
                cdp.send('Target.closeTarget', {'targetId': target})
            except Exception:
                pass
        cdp.close()


def command(args):
    print(json.dumps(run(args.action)))

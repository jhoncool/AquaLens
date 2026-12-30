"""Local Resolve Free 21.2 adapter. Runs only inside our pinned MCP subprocess."""
from pathlib import Path
import json
import os
import re
import secrets
import subprocess
import sys
import time

from resolve_pilot import __version__, resolve_app
from resolve_pilot.bridge import console
from resolve_pilot.ui_automation import ax, keys

if __version__ != '0.7.0':
    raise RuntimeError("Unsupported Resolve Pilot version")

# The identity is established by a locally generated name on first launch, then
# checked by Resolve project ID before every edit. Never select an existing project.
STORE = Path(sys.prefix) / 'aqualens-project.json'
PATTERN = r'AquaLens Auto [0-9a-f]{10}'


def state():
    if not STORE.is_file():
        return {}
    data = json.loads(STORE.read_text())
    if not re.fullmatch(PATTERN, data['name']):
        raise RuntimeError('Unexpected project identity')
    return data


def save(data):
    tmp = STORE.with_suffix('.new')
    with tmp.open('x') as f:
        json.dump(data, f)
    tmp.replace(STORE)


def windows():
    pid = console._resolve_pid()
    if not pid or not ax.available():
        return []
    app = ax.application(pid)
    # On a background launch the Project Manager can be visible only as
    # AXFocusedWindow, with an empty AXWindows list and no AXMainWindow.
    # Reading the app's own focus does not activate it or move keyboard focus.
    visible = list(app.get('AXWindows') or [])
    for attribute in ('AXMainWindow', 'AXFocusedWindow'):
        window = app.get(attribute)
        if window is not None:
            visible.append(window)
    return visible


def wait_for(fn, timeout=10):
    deadline = time.monotonic()+timeout
    while time.monotonic() < deadline:
        try:
            result = fn()
            if result:
                return result
        except ax.AXError:
            pass
        time.sleep(.15)
    raise RuntimeError('Resolve did not reach the expected state')


def find(node, role, titles=(), depth=8):
    if node.get('AXRole') == role and (not titles or any(
            node.get(k) in titles for k in ('AXTitle', 'AXDescription'))):
        return node
    if depth > 0:
        for child in node.get('AXChildren') or []:
            found = find(child, role, titles, depth-1)
            if found:
                return found
    return None


def titled(name):
    return any(w.get('AXTitle') == name for w in windows())


def manager():
    return next((w for w in windows() if 'Project Manager' in (w.get('AXTitle') or '')), None)


def new_workspace():
    popup = manager()
    if popup is None:
        raise RuntimeError('No Project Manager')
    button = find(popup, 'AXButton', ('New Project', 'New Project…', 'New Project...'))
    if not button:
        raise RuntimeError('New Project unavailable')
    button.perform('AXPress')
    def form():
        for w in windows():
            if 'Project' not in (w.get('AXTitle') or '') or 'Manager' in w.get('AXTitle'):
                continue
            field = find(w, 'AXTextField')
            create = find(w, 'AXButton', ('Create',))
            if field and create:
                return field, create
    field, create = wait_for(form)
    name = 'AquaLens Auto '+secrets.token_hex(5)
    field.set('AXValue', name)
    if field.get('AXValue') != name:
        raise RuntimeError('Project name not accepted')
    create.perform('AXPress')
    wait_for(lambda: titled(name), 35)
    save(dict(name=name))
    return name


def ready(refocus=False):
    pid = console._resolve_pid()
    project = state()
    if not ax.available() or not pid or not project:
        return False
    if console.is_resolve(console._frontmost()):
        return False
    found = console._quiet._console()
    if not found:
        return False
    win, field, _ = found
    # AXMainWindow can be nil when the console owns Resolve's focus. Refuse
    # any different visible project. Lua separately asserts the UUID and name.
    for w in windows():
        if w.get('AXModal') or (w.get('AXSubrole') == 'AXStandardWindow'
                                and w.get('AXTitle') not in (None, '', project['name'])):
            return False
    if win.get('AXMinimized') or field.get('AXValue'):
        return False
    if refocus and not field.get('AXFocused'):
        # Switching timelines can select a pane *inside* Resolve. Keep the cached
        # console handle and restore the empty field only within the inactive app.
        win.perform('AXRaise')
        field.set('AXFocused', True)
        time.sleep(.12)
    return bool(field.get('AXFocused'))


def screen_locked():
    # When the desktop is locked, AX can return application placeholders in
    # place of all windows. Do not launch Resolve or try to open its console.
    result = subprocess.run(['/usr/sbin/ioreg','-n','Root','-d1'], capture_output=True, timeout=5)
    return b'"CGSSessionScreenIsLocked"=Yes' in result.stdout


def connect(start=False):
    if screen_locked():
        raise RuntimeError('Mac is locked')
    if not ax.available():
        raise RuntimeError('Accessibility permission unavailable')
    if ready():
        return 'warm'
    if not start:
        raise RuntimeError('No ready background console')
    current = console._resolve_pid()
    prior = console._frontmost()
    if not prior or console.is_resolve(prior):
        raise RuntimeError('Resolve is in use')
    project = state()
    try:
        if not current:
            app = next((p for p in resolve_app.MAC_RESOLVE_APPS if p.exists()), None)
            if not app:
                raise RuntimeError('No Resolve installation')
            subprocess.run(['/usr/bin/open', '-g', str(app)], check=True, timeout=20)
            def launched():
                if console.is_resolve(console._frontmost()):
                    console._activate(prior, settle_seconds=.32)
                return manager() or (project and titled(project['name']))
            wait_for(launched, 85)
        if manager() and not current:
            new_workspace()
        elif not project or not titled(project['name']):
            raise RuntimeError('A different project is open')
        time.sleep(.65)
        if not console._quiet._console():
            if not console._quiet.open_window():
                raise RuntimeError('No console')
        handle = console._quiet._console()
        if handle and handle[1].get('AXValue'):
            raise RuntimeError('Resolve console input occupied')
    finally:
        if console.is_resolve(console._frontmost()):
            console._activate(prior)
    wait_for(lambda: ready(True), 4)
    return 'started' if not current else 'attached'


def deny(*args, **kwargs):
    raise console.ConsoleError('No foreground fallback in AquaLens')


def press(text, own_key=False):
    # The standard plug-in may raise a window or resend a dropped Return.
    # We send once, only to the already focused empty Lua field of our project.
    if own_key or not ready():
        deny()
    win, entry, _ = console._quiet._console()
    if win.get('AXMinimized') or not entry.get('AXFocused') or entry.get('AXValue'):
        deny()
    try:
        entry.set('AXValue', text)
        if (entry.get('AXValue') != text or not entry.get('AXFocused')
                or not keys.press_return(console._quiet.pid)):
            deny()
    except Exception:
        if entry.get('AXValue') == text:
            entry.set('AXValue', '')
        raise
    return True


def execute(body, timeout=120):
    if screen_locked() or not ready(True):
        raise RuntimeError('Resolve console not available')
    target = state()
    code = ('local pm=resolve:GetProjectManager();local p=assert(pm:GetCurrentProject());'
            'assert(p:GetName()==' + console.lua_string(target['name']) + ');')
    if target.get('id'):
        code += 'assert(p:GetUniqueId()=='+console.lua_string(target['id'])+');'
    # Only the stdio server imports this module. Fail closed instead of using
    # Pilot's alternate UI paths if the console, focus or reply goes away.
    console._press = press
    console._probe = lambda: 'OK' if console._resolve_pid() else 'NOTRUNNING'
    console._read = console._type = console._wipe = console._front.forward = deny
    console._close_window = console._restore_window = deny
    result = console.exec_lua(code+body, timeout=timeout)
    if not result.ok or result.result_truncated:
        raise RuntimeError(str(result.error or 'Incomplete Resolve reply')[:320])
    if not ready(True):
        raise RuntimeError('Resolve changed the console focus after execution')
    return result.result


def start_session(start):
    mode = connect(start)
    data = execute('return {id=p:GetUniqueId(),name=p:GetName(),version=resolve:GetVersionString(),'
                   'count=p:GetTimelineCount(),rendering=p:IsRenderingInProgress(),'
                   'prores=(p:GetRenderCodecs("mov") or {})["Apple ProRes 422 LT"]}')
    if not data.get('id') or data.get('rendering'):
        raise RuntimeError('Project unavailable')
    known = state()
    if not known.get('id'):
        if data['count'] != 0:
            raise RuntimeError('Project is not empty')
        save(dict(name=data['name'], id=data['id']))
    return dict(data, mode=mode)

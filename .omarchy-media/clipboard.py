import base64
import hashlib
import json
import time
import websocket
import shlex
import uuid


def _receive(ws, expected, timeout=45):
    deadline = time.monotonic() + timeout
    chunks = None
    declared = None
    while time.monotonic() < deadline:
        try:
            message = ws.recv()
        except websocket.WebSocketTimeoutException:
            continue
        if not isinstance(message, str):
            continue
        value = None
        if message.startswith('clipboard,'):
            value = base64.b64decode(message.split(',', 1)[1], validate=True)
        elif message.startswith('clipboard_binary,text/plain,'):
            value = base64.b64decode(message.split(',', 2)[2], validate=True)
        elif message.startswith('clipboard_start,'):
            _, mime, size = message.split(',', 2)
            assert mime == 'text/plain', mime
            chunks = bytearray()
            declared = int(size)
        elif message.startswith('clipboard_data,'):
            assert chunks is not None
            chunks.extend(base64.b64decode(message.split(',', 1)[1], validate=True))
        elif message == 'clipboard_finish':
            assert chunks is not None and len(chunks) == declared
            value = bytes(chunks)
            chunks = None
        if value == expected:
            return
    raise AssertionError('Expected guest clipboard content did not arrive over WSS')


def _send(ws, payload, multipart=False):
    if multipart:
        ident = 'backend-clipboard'
        ws.send(f'cws,{ident},{len(payload)}')
        for offset in range(0, len(payload), 8191):
            ws.send(f'cwd,{ident},' + base64.b64encode(payload[offset:offset + 8191]).decode())
        ws.send(f'cwe,{ident}')
    else:
        ws.send('cw,' + base64.b64encode(payload).decode())
    ws.send('cr')
    _receive(ws, payload)


def _offer(ctx, payload, owners):
    name = 'omarchy-clipboard-backend-' + uuid.uuid4().hex
    path = ctx.guest_dir + '/' + name
    ctx.guest('cat > ' + shlex.quote(path), input=payload)
    command = 'exec wl-copy --foreground --type text/plain < ' + shlex.quote(path)
    ctx.guest('systemd-run --user --quiet --collect --service-type=exec --unit=' + name +
              ' /bin/sh -c ' + shlex.quote(command))
    owners.append(name)


def run(ctx):
    exact = 'clipboard-check-Ω-42'.encode()
    extended = ('café 東京 🙂\t trailing spaces  \r\n' * 1600).encode()
    owners = []
    ws = ctx.ws()
    reconnect = None
    try:
        ws.send('SETTINGS,' + json.dumps({'displayId': 'primary', 'encoder': 'jpeg', 'use_cpu': True,
            'framerate': 8, 'initialClientWidth': 1280, 'initialClientHeight': 720,
            'enable_binary_clipboard': False, 'keyboardLayout': 'us'}))
        ws.send('STOP_VIDEO')
        ws.send('STOP_AUDIO')
        _send(ws, exact)
        assert ctx.guest('timeout 5 wl-paste --no-newline --type text/plain') == exact
        # Keep a real foreground Wayland selection owner alive in its own unit.
        # A detached wl-copy child in a completed transient service gets killed.
        marker = b'guest-owned clipboard transition'
        _offer(ctx, marker, owners)
        ws.send('REQUEST_CLIPBOARD')
        _receive(ws, marker)
        _offer(ctx, exact, owners)
        ws.send('REQUEST_CLIPBOARD')
        _receive(ws, exact)
        _send(ws, extended, multipart=True)
        assert ctx.guest('timeout 5 wl-paste --no-newline --type text/plain') == extended
        outgoing = b'guest multipart\n' + extended
        _offer(ctx, outgoing, owners)
        ws.send('REQUEST_CLIPBOARD')
        _receive(ws, outgoing)
        ws.close(timeout=1)
        ws = None
        assert ctx.guest('timeout 5 wl-paste --no-newline --type text/plain') == outgoing
        reconnect = ctx.ws()
        reconnect.send('cr')
        _receive(reconnect, outgoing)
        return {'status': 'passed', 'host_to_guest_exact': exact.decode(), 'guest_to_host_exact': exact.decode(),
            'actual_guest_consumer': 'wl-paste on stock Wayland session',
            'actual_guest_producer': 'wl-copy on stock Wayland session',
            'multipart_inbound_bytes': len(extended), 'multipart_outbound_bytes': len(outgoing),
            'multipart_outbound_sha256': hashlib.sha256(outgoing).hexdigest(),
            'unicode_crlf_tabs_trailing_spaces_preserved': True,
            'disconnect_preserves_guest_clipboard': True, 'reconnect_reads_current_guest_clipboard': True,
            'browser_clipboard_permissions': 'not exercised'}
    finally:
        if ws is not None:
            ws.close(timeout=1)
        if reconnect is not None:
            reconnect.close(timeout=1)
        for name in owners:
            if ctx.guest('systemctl --user show --property=LoadState --value ' + name).strip() != b'not-found':
                ctx.guest('systemctl --user stop ' + name)

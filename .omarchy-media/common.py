import base64
import json
from pathlib import Path
import shlex
import ssl
import subprocess
import tempfile
import time
import websocket


class Context:
    def __init__(self, container, origin, username, password_file):
        self.container = container
        self.origin = origin.rstrip('/')
        password = Path(password_file).read_bytes().decode('utf-8')
        if password.endswith('\r\n'):
            password = password[:-2]
        elif password.endswith('\n'):
            password = password[:-1]
        assert password and '\n' not in password and '\r' not in password and '\0' not in password
        self._auth = 'Basic ' + base64.b64encode((username + ':' + password).encode()).decode()
        self._temporary = tempfile.TemporaryDirectory(prefix='omarchy-media-')
        self.temp = Path(self._temporary.name)
        self.guest_dir = None
        self.ca = self.temp / 'root.crt'
        self.processes = []

    def prepare(self):
        end = time.monotonic() + 660
        previous = None
        while time.monotonic() < end:
            result = subprocess.run(['docker', 'exec', self.container, 'cat', '/run/omarchy/web/status.json'], stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=15)
            if result.returncode:
                time.sleep(2)
                continue
            status = json.loads(result.stdout)
            if status != previous:
                print(json.dumps(status), flush=True)
                previous = status
            assert status['phase'] != 'failed', status
            if status['phase'] == 'ready':
                break
            time.sleep(3)
        else:
            raise TimeoutError('Guest did not reach live readiness')
        subprocess.run(['docker', 'cp', self.container + ':/storage/tls/caddy/pki/authorities/local/root.crt', str(self.ca)], check=True, timeout=20)
        self.guest_dir = self.guest('mktemp -d /tmp/omarchy-media.XXXXXX').decode().strip()
        assert self.guest_dir.startswith('/tmp/omarchy-media.')

    def _command(self, command):
        remote = ('uid=$(id -u); export XDG_RUNTIME_DIR=/run/user/$uid DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/$uid/bus; '
                  'exec systemd-run --user --quiet --wait --pipe --collect --service-type=exec /bin/bash -e -o pipefail -c ' + shlex.quote(command))
        return ['docker', 'exec', '-i', self.container, 'bash', '-c',
                'source /run/omarchy/settings.sh; source /opt/omarchy/src/ssh.sh; ssh_guest "$1"', 'bash', remote]

    def guest(self, command, input=None, timeout=30):
        result = subprocess.run(self._command(command), input=input, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=timeout)
        if result.returncode:
            raise RuntimeError('Guest command failed: ' + result.stderr.decode('utf-8', errors='replace'))
        return result.stdout

    def spawn_guest(self, command):
        process = subprocess.Popen(self._command(command), stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        self.processes.append(process)
        return process

    def ws(self):
        connection = websocket.create_connection(self.origin.replace('https:', 'wss:', 1) + '/desktop/api/websockets',
            origin=self.origin, header=['Authorization: ' + self._auth],
            sslopt={'ca_certs': str(self.ca), 'cert_reqs': ssl.CERT_REQUIRED, 'check_hostname': True}, timeout=10)
        connection.settimeout(1)
        return connection

    def close(self):
        for process in self.processes:
            if process.poll() is None:
                process.terminate()
                try:
                    process.communicate(timeout=5)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.communicate()
        if self.guest_dir:
            self.guest('rm -rf -- ' + shlex.quote(self.guest_dir))
        self._temporary.cleanup()

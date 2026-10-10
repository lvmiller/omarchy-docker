import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import socket
import ssl
import subprocess
import sys
import tempfile
import threading
import time
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from installer import ARTIFACTS, acquire, repair
from state import StateError, atomic_json, initialize, storage_claim, transition

PAYLOAD = bytes(range(256)) * 256
DIGEST = hashlib.sha256(PAYLOAD).hexdigest()


class InstallerHandler(BaseHTTPRequestHandler):
    def log_message(self, *_args):
        pass

    def do_GET(self):
        server = self.server
        range_header = self.headers.get("Range")
        server.requests.append((self.path, range_header))
        number = len(server.requests)
        mode = server.mode
        if mode == "missing" or (mode == "transient" and number == 1) or mode == "unavailable":
            code = 404 if mode == "missing" else 503
            self.send_response(code)
            self.end_headers()
            return
        if mode == "redirect-http":
            self.send_response(302)
            self.send_header("Location", "http://localhost:1/installer.iso")
            self.end_headers()
            return
        if mode == "stall":
            self.send_response(200)
            self.send_header("Content-Length", str(len(PAYLOAD)))
            self.end_headers()
            time.sleep(3)
            return
        if range_header and mode == "refuse-range":
            self.send_response(416)
            self.send_header("Content-Range", f"bytes */{len(PAYLOAD)}")
            self.end_headers()
            return
        data = b"x" * len(PAYLOAD) if mode == "corrupt" else PAYLOAD
        offset = int(range_header.removeprefix("bytes=").removesuffix("-")) if range_header else 0
        if mode == "ignore-range":
            offset = 0
        if offset >= len(data):
            self.send_response(416)
            self.send_header("Content-Range", f"bytes */{len(data)}")
            self.end_headers()
            return
        ranged = bool(range_header) and mode != "ignore-range"
        self.send_response(206 if ranged else 200)
        if ranged:
            start = offset + 1 if mode == "wrong-range" else offset
            self.send_header("Content-Range", f"bytes {start}-{len(data) - 1}/{len(data)}")
        self.send_header("Content-Length", str(len(data) - offset))
        self.end_headers()
        try:
            if mode == "interrupt" and number == 1:
                self.wfile.write(data[offset:offset + 16384])
                self.wfile.flush()
                self.connection.shutdown(socket.SHUT_RDWR)
                self.connection.close()
            else:
                self.wfile.write(data[offset:])
        except (BrokenPipeError, ConnectionResetError, ssl.SSLError):
            pass


class InstallerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.certificates = tempfile.TemporaryDirectory()
        root = Path(cls.certificates.name)
        cls.certificate = root / "localhost.crt"
        key = root / "localhost.key"
        subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes",
                        "-days", "1", "-subj", "/CN=localhost",
                        "-addext", "subjectAltName=DNS:localhost",
                        "-keyout", str(key), "-out", str(cls.certificate)],
                       check=True, capture_output=True)
        cls.tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        cls.tls.load_cert_chain(cls.certificate, key)

    @classmethod
    def tearDownClass(cls):
        cls.certificates.cleanup()

    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.storage = self.root / "storage"
        self.storage.mkdir()
        self.cache = self.root / "cache"
        self.cache.mkdir()
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), InstallerHandler)
        self.server.daemon_threads = True
        self.server.socket = self.tls.wrap_socket(self.server.socket, server_side=True)
        self.server.requests = []
        self.server.mode = "normal"
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self.close_server)
        self.iso = {"version": "fixture", "sha256": DIGEST,
                    "url": f"https://localhost:{self.server.server_port}/installer.iso"}
        self.manifest = {"iso": self.iso}
        initialize(self.storage, self.iso, "omarchy", "UTC", "us")
        self.install = self.storage / "omarchy/install"
        self.install.mkdir()
        self.final, self.partial, self.metadata = [self.install / name for name in ARTIFACTS]

    def close_server(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()

    def acquire(self, **kwargs):
        options = {"cache": self.cache, "ca_file": self.certificate,
                   "attempts": 3, "overall_seconds": 10, "retry_delay": 0}
        options.update(kwargs)
        with storage_claim(self.storage):
            return acquire(self.storage, self.manifest, **options)

    def bind_partial(self, data):
        self.partial.write_bytes(data)
        atomic_json(self.metadata, {"schema_version": 1, "url": self.iso["url"],
                                  "sha256": DIGEST, "iso_version": self.iso["version"]})

    def assert_promoted(self):
        self.assertEqual(self.final.read_bytes(), PAYLOAD)
        self.assertFalse(self.partial.exists())
        self.assertFalse(self.metadata.exists())
        checkpoint = json.loads((self.storage / "omarchy/state.json").read_text())
        self.assertEqual(checkpoint["phase"], "download")
        self.assertFalse((self.storage / "data.qcow2").exists())

    def test_https_cache_miss_promotes_only_verified_bytes(self):
        self.acquire()
        self.assert_promoted()
        self.assertEqual(len(self.server.requests), 1)

    def test_explicit_trust_required(self):
        with self.assertRaisesRegex(StateError, "certificate trust"):
            self.acquire(ca_file=None)
        self.assertFalse(self.final.exists())
        self.assertEqual(self.server.requests, [])

    def test_https_cannot_redirect_to_plain_http(self):
        self.server.mode = "redirect-http"
        with self.assertRaises(StateError):
            self.acquire()
        self.assertFalse(self.final.exists())
        self.assertEqual(len(self.server.requests), 1)

    def test_interrupted_transfer_resumes_at_received_length(self):
        self.server.mode = "interrupt"
        self.acquire()
        self.assert_promoted()
        self.assertEqual(self.server.requests[1][1], "bytes=16384-")

    def test_interrupted_run_preserves_bound_partial_for_next_run(self):
        self.server.mode = "interrupt"
        with self.assertRaisesRegex(StateError, "bounded retries"):
            self.acquire(attempts=1)
        self.assertEqual(self.partial.read_bytes(), PAYLOAD[:16384])
        self.assertEqual(json.loads(self.metadata.read_text())["url"], self.iso["url"])
        self.acquire()
        self.assert_promoted()
        self.assertEqual(self.server.requests[1][1], "bytes=16384-")

    def test_complete_partial_promotes_without_network(self):
        self.bind_partial(PAYLOAD)
        self.acquire()
        self.assert_promoted()
        self.assertEqual(self.server.requests, [])

    def test_ignored_range_restarts_without_appending(self):
        self.bind_partial(PAYLOAD[:1024])
        self.server.mode = "ignore-range"
        self.acquire()
        self.assert_promoted()
        self.assertEqual([request[1] for request in self.server.requests], ["bytes=1024-", None])

    def test_refused_range_restarts_without_appending(self):
        self.bind_partial(PAYLOAD[:1024])
        self.server.mode = "refuse-range"
        self.acquire()
        self.assert_promoted()
        self.assertEqual([request[1] for request in self.server.requests], ["bytes=1024-", None])

    def test_wrong_range_cannot_promote_wrong_bytes(self):
        self.bind_partial(PAYLOAD[:1024])
        self.server.mode = "wrong-range"
        # curl may reject the response and restart from zero. Either result must
        # retain full digest authority; a successful retry contains exactly PAYLOAD.
        try:
            self.acquire()
        except StateError:
            self.assertFalse(self.final.exists())
        else:
            self.assert_promoted()

    def test_corrupt_download_stops_before_promotion(self):
        self.server.mode = "corrupt"
        with self.assertRaisesRegex(StateError, "wrong SHA-256"):
            self.acquire()
        self.assertFalse(self.final.exists())
        self.assertTrue(self.metadata.exists())
        self.assertEqual(len(self.server.requests), 1)

    def test_bad_final_requires_explicit_repair(self):
        self.final.write_bytes(b"bad final")
        with self.assertRaisesRegex(StateError, "installer.py repair"):
            self.acquire()
        self.assertEqual(self.final.read_bytes(), b"bad final")
        self.assertEqual(self.server.requests, [])

    def test_valid_final_needs_no_transfer(self):
        self.final.write_bytes(PAYLOAD)
        self.acquire()
        self.assertEqual(self.server.requests, [])

    def test_missing_partial_binding_requires_repair(self):
        self.partial.write_bytes(PAYLOAD[:1024])
        with self.assertRaisesRegex(StateError, "no manifest binding"):
            self.acquire()
        self.assertEqual(self.partial.read_bytes(), PAYLOAD[:1024])
        self.assertEqual(self.server.requests, [])

    def test_partial_url_and_digest_drift_fail_closed(self):
        for field, value in (("url", self.iso["url"] + "?changed"), ("sha256", "a" * 64)):
            with self.subTest(field=field):
                self.bind_partial(PAYLOAD[:1024])
                metadata = json.loads(self.metadata.read_text())
                metadata[field] = value
                atomic_json(self.metadata, metadata)
                with self.assertRaisesRegex(StateError, "another manifest"):
                    self.acquire()
                self.assertEqual(self.partial.read_bytes(), PAYLOAD[:1024])
        self.assertEqual(self.server.requests, [])

    def test_checkpoint_pin_and_version_drift_fail_before_mutation(self):
        for field, value in (("sha256", "a" * 64), ("version", "another")):
            with self.subTest(field=field):
                manifest = {"iso": dict(self.iso, **{field: value})}
                with storage_claim(self.storage):
                    with self.assertRaisesRegex(StateError, "differs from the download checkpoint"):
                        acquire(self.storage, manifest, cache=self.cache)
                self.assertEqual(list(self.install.iterdir()), [])
        self.assertEqual(self.server.requests, [])

    def test_cached_bytes_are_copied_not_linked_or_mutated(self):
        cached = self.cache / (DIGEST + ".iso")
        cached.write_bytes(PAYLOAD)
        cached.chmod(0o444)
        original = cached.stat()
        self.acquire()
        self.assert_promoted()
        self.assertEqual(cached.read_bytes(), PAYLOAD)
        self.assertEqual(cached.stat().st_mtime_ns, original.st_mtime_ns)
        self.assertNotEqual(self.final.stat().st_ino, cached.stat().st_ino)
        self.assertEqual(self.server.requests, [])

    def test_corrupt_cache_is_explicit_and_not_replaced_by_download(self):
        cached = self.cache / (DIGEST + ".iso")
        cached.write_bytes(b"bad cache")
        with self.assertRaisesRegex(StateError, "Cached installer has the wrong SHA-256"):
            self.acquire()
        self.assertEqual(cached.read_bytes(), b"bad cache")
        self.assertFalse(self.final.exists())
        self.assertEqual(self.server.requests, [])

    def test_cache_symlink_is_rejected(self):
        target = self.root / "target.iso"
        target.write_bytes(PAYLOAD)
        (self.cache / (DIGEST + ".iso")).symlink_to(target)
        with self.assertRaisesRegex(StateError, "regular files"):
            self.acquire()
        self.assertEqual(target.read_bytes(), PAYLOAD)
        self.assertFalse(self.final.exists())

    def test_cache_directory_entry_is_rejected(self):
        (self.cache / (DIGEST + ".iso")).mkdir()
        with self.assertRaisesRegex(StateError, "regular files"):
            self.acquire()
        self.assertEqual(self.server.requests, [])

    def test_missing_cache_directory_falls_back_to_https(self):
        self.cache.rmdir()
        self.acquire()
        self.assert_promoted()

    def test_transient_http_is_retried_but_404_is_not(self):
        self.server.mode = "transient"
        self.acquire()
        self.assert_promoted()
        self.assertEqual(len(self.server.requests), 2)
        repair(self.storage)
        self.server.requests.clear()
        self.server.mode = "missing"
        with self.assertRaisesRegex(StateError, "HTTP 404"):
            self.acquire()
        self.assertEqual(len(self.server.requests), 1)

    def test_retry_count_is_bounded(self):
        self.server.mode = "unavailable"
        with self.assertRaisesRegex(StateError, "bounded retries"):
            self.acquire(attempts=2)
        self.assertEqual(len(self.server.requests), 2)
        self.assertFalse(self.final.exists())

    def test_overall_deadline_bounds_stalled_transfer(self):
        self.server.mode = "stall"
        start = time.monotonic()
        with self.assertRaisesRegex(StateError, "overall deadline"):
            self.acquire(overall_seconds=0.25)
        self.assertLess(time.monotonic() - start, 2)
        self.assertFalse(self.final.exists())

    def test_stall_timeout_is_bounded_without_retry_all_errors(self):
        self.server.mode = "stall"
        start = time.monotonic()
        with self.assertRaisesRegex(StateError, "bounded retries"):
            self.acquire(stall_seconds=1, attempts=1, overall_seconds=8)
        self.assertLess(time.monotonic() - start, 5)
        self.assertEqual(len(self.server.requests), 1)
        self.assertFalse(self.final.exists())

    def test_repair_removes_only_artifacts_preserving_checkpoint_identity_and_lock(self):
        self.bind_partial(b"partial")
        self.final.write_bytes(b"bad final")
        unrelated = self.install / "keep.me"
        unrelated.write_bytes(b"not installer")
        paths = [self.storage / "omarchy" / name for name in ("state.json", "identity.json")]
        before = [path.read_bytes() for path in paths]
        with storage_claim(self.storage):
            lock_inode = (self.storage / "omarchy/instance.lock").stat().st_ino
        repair(self.storage)
        self.assertEqual([path.read_bytes() for path in paths], before)
        self.assertEqual((self.storage / "omarchy/instance.lock").stat().st_ino, lock_inode)
        self.assertEqual(unrelated.read_bytes(), b"not installer")
        self.assertTrue(all(not (self.install / name).exists() for name in ARTIFACTS))

    def test_repair_requires_exclusive_claim(self):
        self.final.write_bytes(b"bad final")
        with storage_claim(self.storage):
            with self.assertRaisesRegex(StateError, "already claimed"):
                repair(self.storage)
        self.assertEqual(self.final.read_bytes(), b"bad final")

    def test_repair_rejects_existing_disk_and_later_phase(self):
        self.final.write_bytes(b"bad final")
        disk = self.storage / "data.qcow2"
        disk.write_bytes(b"guest disk")
        with self.assertRaises(StateError):
            repair(self.storage)
        self.assertEqual(disk.read_bytes(), b"guest disk")
        disk.unlink()
        transition(self.storage, "install")
        with self.assertRaises(StateError):
            repair(self.storage)
        self.assertEqual(self.final.read_bytes(), b"bad final")

    def test_repair_and_acquisition_reject_artifact_symlinks(self):
        target = self.root / "untouched"
        target.write_bytes(b"unrelated")
        self.final.symlink_to(target)
        for operation in (self.acquire, lambda: repair(self.storage)):
            with self.assertRaisesRegex(StateError, "regular files"):
                operation()
        self.assertEqual(target.read_bytes(), b"unrelated")

    def test_repair_rejects_symlinked_install_directory(self):
        self.install.rmdir()
        elsewhere = self.root / "elsewhere"
        elsewhere.mkdir()
        (elsewhere / "omarchy.iso").write_bytes(b"unrelated")
        self.install.symlink_to(elsewhere, target_is_directory=True)
        with self.assertRaisesRegex(StateError, "directories"):
            repair(self.storage)
        self.assertEqual((elsewhere / "omarchy.iso").read_bytes(), b"unrelated")


if __name__ == "__main__":
    unittest.main()

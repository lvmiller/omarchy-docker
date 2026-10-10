"""Throwaway Selkies 2.0.0 WSS -> H.264 -> kernel V4L2 consumer probe.

No browser, camera permissions, physical track, or indicator is exercised.
Pinned references:
https://github.com/selkies-project/selkies/blob/2.0.0/src/selkies/webcam.py
https://github.com/selkies-project/selkies/blob/2.0.0/src/selkies/websockets_mode.py
https://github.com/selkies-project/selkies/blob/2.0.0/addons/selkies-web-core/selkies-ws-core.js

The uplink is [0x06, codec=1, flags=1, H.264 Annex-B access unit].
Flags bit 0 is keyframe, bits 1..2 clockwise quarter turns, bit 3 horizontal
flip. This probe uses upright, unflipped, independently decodable keyframes.
There is NO STOP_WEBCAM message: stopWebcamCapture() stops the sender only.
The process-wide VirtualCamera intentionally survives stops and disconnects.
"""

import io
import json
import re
import shlex
import struct
import subprocess
import threading
import time
from collections import Counter

from PIL import Image, ImageStat
from websocket import WebSocketTimeoutException


WIDTH, HEIGHT = 1280, 720
SOURCE_SIZE = (320, 180)
# Four spatially distinguishable quadrants, disjoint between reconnect sessions.
PATTERNS = (
    ((235, 20, 20), (20, 220, 20), (20, 20, 235), (235, 220, 20)),
    ((20, 20, 235), (235, 220, 20), (235, 20, 20), (20, 220, 20)),
    ((20, 220, 220), (220, 20, 220), (225, 225, 225), (235, 110, 20)),
    ((235, 110, 20), (225, 225, 225), (220, 20, 220), (20, 220, 220)),
)
PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"


def _require(condition, message):
    if not condition:
        raise AssertionError(message)


def _fixtures(ctx):
    packets = []
    for index, colors in enumerate(PATTERNS):
        image = Image.new("RGB", SOURCE_SIZE)
        w, h = SOURCE_SIZE
        for (x, y), color in zip(((0, 0), (w // 2, 0), (0, h // 2), (w // 2, h // 2)), colors):
            image.paste(color, (x, y, x + w // 2, y + h // 2))
        encoded = subprocess.run(
            ["ffmpeg", "-hide_banner", "-loglevel", "error", "-f", "rawvideo",
             "-pixel_format", "rgb24", "-video_size", f"{w}x{h}", "-framerate", "8",
             "-i", "pipe:0", "-frames:v", "1", "-an", "-c:v", "libx264",
             "-preset", "ultrafast", "-tune", "zerolatency", "-threads", "1",
             "-pix_fmt", "yuv420p", "-crf", "10", "-g", "1",
             "-x264-params", "annexb=1:repeat-headers=1:aud=1", "-f", "h264", "pipe:1"],
            input=image.tobytes(), stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            timeout=20, check=False,
        )
        _require(encoded.returncode == 0, "Host ffmpeg could not encode H.264 fixture")
        units = re.split(b"\x00\x00(?:\x00)?\x01", encoded.stdout)
        types = {unit[0] & 31 for unit in units if unit}
        _require({5, 7, 8}.issubset(types), "Fixture lacks IDR/SPS/PPS Annex-B NAL units")
        (ctx.temp / f"webcam-pattern-{index}.h264").write_bytes(encoded.stdout)
        packets.append(b"\x06\x01\x01" + encoded.stdout)
    return packets


class _Uplink:
    def __init__(self, ws, packets):
        self.ws = ws
        self.packets = packets
        self.stop_event = threading.Event()
        self.receive_stop = threading.Event()
        self.sender = None
        self.sent = 0
        self.errors = []
        self.controls = Counter()
        self.receiver = threading.Thread(target=self._receive, daemon=True)
        self.receiver.start()

    def _receive(self):
        deadline = time.monotonic() + 100
        while not self.receive_stop.is_set() and time.monotonic() < deadline:
            try:
                message = self.ws.recv()
                if message == "":
                    if not self.receive_stop.is_set():
                        self.errors.append("WebSocket closed before requested disconnect")
                    return
                if message in ("WEBCAM_DISABLED", "WEBCAM_KEYFRAME"):
                    self.controls[message] += 1
                    if message == "WEBCAM_DISABLED":
                        self.errors.append("Server explicitly rejected webcam uplink")
            except WebSocketTimeoutException:
                continue
            except Exception as exc:
                if not self.receive_stop.is_set():
                    self.errors.append("WebSocket receiver failed: " + type(exc).__name__)
                return

    def start(self, indices):
        _require(self.sender is None or not self.sender.is_alive(), "Uplink already running")
        self.stop_event.clear()

        def send():
            started = time.monotonic()
            deadline = started + 20
            while not self.stop_event.is_set() and time.monotonic() < deadline:
                index = indices[int(time.monotonic() - started) % len(indices)]
                try:
                    self.ws.send_binary(self.packets[index])
                    self.sent += 1
                except Exception as exc:
                    self.errors.append("WebSocket sender failed: " + type(exc).__name__)
                    return
                self.stop_event.wait(0.125)

        self.sender = threading.Thread(target=send, daemon=True)
        self.sender.start()

    def stop(self, final_pattern=None):
        self.stop_event.set()
        if self.sender is not None:
            self.sender.join(3)
            _require(not self.sender.is_alive(), "Uplink sender did not terminate within 3 seconds")
        if final_pattern is not None:
            # A known terminal picture, then the same sender cessation as the UI toggle.
            for _ in range(8):
                self.ws.send_binary(self.packets[final_pattern])
                self.sent += 1
                time.sleep(0.125)

    def check(self):
        _require(not self.errors, "; ".join(self.errors))

    def close(self):
        self.stop_event.set()
        self.receive_stop.set()
        try:
            self.ws.close(timeout=1)
        finally:
            if self.sender is not None:
                self.sender.join(3)
            self.receiver.join(3)
        _require(self.sender is None or not self.sender.is_alive(), "Sender survived socket close")
        _require(not self.receiver.is_alive(), "Receiver survived socket close")


def _png_frames(data, frames=None):
    position = 0
    if frames is None:
        frames = []
    while position < len(data):
        if len(data) - position < 8:
            break  # timeout may cut only the final PNG
        _require(data[position:position + 8] == PNG_SIGNATURE, "Recorder output is not a PNG stream")
        start = position
        position += 8
        while position + 12 <= len(data):
            length = struct.unpack_from(">I", data, position)[0]
            end = position + 12 + length
            if end > len(data):
                return frames
            chunk_type = data[position + 4:position + 8]
            position = end
            if chunk_type == b"IEND":
                with Image.open(io.BytesIO(data[start:end])) as image:
                    dimensions = list(image.size)
                    image = image.convert("RGB")
                    means = []
                    for x, y in ((WIDTH // 4, HEIGHT // 4), (3 * WIDTH // 4, HEIGHT // 4),
                                 (WIDTH // 4, 3 * HEIGHT // 4), (3 * WIDTH // 4, 3 * HEIGHT // 4)):
                        means.append(ImageStat.Stat(image.crop((x - 20, y - 20, x + 20, y + 20))).mean)
                    errors = [max(abs(a - b) for got, want in zip(means, pattern)
                                  for a, b in zip(got, want)) for pattern in PATTERNS]
                    nearest = min(range(len(errors)), key=errors.__getitem__)
                    label = nearest if errors[nearest] <= 25 else "unexpected"
                    if max(value for mean in means for value in mean) <= 25:
                        label = "black"
                    frames.append({"index": len(frames), "pattern": label, "dimensions": dimensions,
                                   "max_color_error": round(errors[nearest], 2),
                                   "quadrant_rgb": [[round(v, 1) for v in mean] for mean in means]})
                break
        else:
            break
    return frames


def _capture(ctx, label, seconds, evidence):
    """Retain decoded consumer samples and timestamps even when assertions fail."""
    code = """import json,os,re,subprocess,sys,time
env=dict(os.environ)
env.pop('LD_PRELOAD',None)
args=['ffmpeg','-nostdin','-hide_banner','-loglevel','info',
      '-use_wallclock_as_timestamps','1','-f','v4l2','-i','/dev/video10',
      '-t',sys.argv[1],'-an','-vf','showinfo','-fps_mode','passthrough','-c:v','png',
      '-threads','1','-compression_level','1','-f','image2pipe','pipe:1']
started=time.monotonic()
p=subprocess.Popen(args,stdout=subprocess.PIPE,stderr=subprocess.PIPE,env=env)
deadline=False
try:
    try:
        out,err=p.communicate(timeout=8)
    except subprocess.TimeoutExpired:
        deadline=True
        p.terminate()
        try:
            out,err=p.communicate(timeout=2)
        except subprocess.TimeoutExpired:
            p.kill()
            out,err=p.communicate(timeout=2)
    sys.stdout.buffer.write(out)
    stamps=[float(value) for value in re.findall(rb'\\bn:\\s*\\d+\\s+pts:\\s*-?\\d+\\s+pts_time:([\\d.eE+-]+)',err)]
    print('OMARCHY_CAPTURE_RESULT='+json.dumps({'exit':p.returncode,'deadline':deadline,
          'elapsed_seconds':round(time.monotonic()-started,3),'frame_pts_seconds':stamps}),file=sys.stderr)
finally:
    if p.poll() is None:
        p.kill()
        p.communicate(timeout=2)
"""
    started = time.monotonic()
    process = ctx.spawn_guest("python3 -c " + shlex.quote(code) + " " + str(seconds))
    try:
        stdout, stderr = process.communicate(timeout=18)
        (ctx.temp / f"webcam-{label}.pngstream").write_bytes(stdout)
        evidence["capture_elapsed_seconds"] = round(time.monotonic() - started, 3)
        evidence["supervisor_exit"] = process.returncode
        frames = []
        evidence["consumed_frames"] = frames
        try:
            _png_frames(stdout, frames)
        finally:
            evidence.update({"frames": len(frames),
                             "pattern_counts": {str(k): v for k, v in Counter(f["pattern"] for f in frames).items()}})
        records = [line.split("=", 1)[1] for line in stderr.decode("utf-8", "replace").splitlines()
                   if line.startswith("OMARCHY_CAPTURE_RESULT=")]
        _require(len(records) == 1, "Missing actual V4L2 reader deadline evidence")
        result = json.loads(records[0])
        evidence.update({"recorder_exit": result["exit"],
                         "reader_deadline_reached": result["deadline"], "reader_deadline_seconds": 8,
                         "reader_elapsed_seconds": result["elapsed_seconds"],
                         "frame_pts_seconds": result["frame_pts_seconds"]})
        for index, frame in enumerate(frames):
            if index < len(result["frame_pts_seconds"]):
                frame["pts_seconds"] = result["frame_pts_seconds"][index]
        _require(process.returncode == 0, f"Guest V4L2 recorder supervisor failed (exit {process.returncode})")
        _require(all(frame["dimensions"] == [WIDTH, HEIGHT] for frame in frames),
                 f"{label}: actual consumer geometry is not {WIDTH}x{HEIGHT}")
        return frames
    finally:
        if process.poll() is None:
            process.terminate()
            try:
                process.communicate(timeout=3)
            except subprocess.TimeoutExpired:
                process.kill()
                process.communicate(timeout=3)
        for pipe in (process.stdin, process.stdout, process.stderr):
            if pipe is not None:
                pipe.close()


def _active(ctx, uplink, label, patterns, evidence):
    # Let the kernel timeout expire without a reader. Fresh producer input must
    # supersede that pending timeout before a newly attached consumer sees it.
    idle_started = time.monotonic()
    time.sleep(1.5)
    evidence["idle_without_reader_seconds"] = round(time.monotonic() - idle_started, 3)
    started = time.monotonic()
    uplink.start(patterns)
    time.sleep(1)
    evidence["sender_warmup_seconds"] = round(time.monotonic() - started, 3)
    frames = _capture(ctx, label, 4, evidence)
    evidence["uplink_frames_sent"] = uplink.sent
    evidence["server_camera_controls"] = dict(uplink.controls)
    uplink.check()
    labels = [f["pattern"] for f in frames]
    _require(not evidence["reader_deadline_reached"] and evidence["recorder_exit"] == 0,
             f"{label}: active V4L2 capture hit its deadline")
    _require(len(frames) >= 8, f"{label}: fewer than eight actual consumer frames")
    _require(all(value in patterns for value in labels), f"{label}: unexpected or stale pattern in consumer")
    _require(all(labels.count(value) >= 3 for value in patterns), f"{label}: both expected pictures did not arrive")
    transitions = sum(a != b for a, b in zip(labels, labels[1:]))
    _require(transitions >= 2, f"{label}: changing uplink did not produce at least two image changes")
    evidence.update({"transitions": transitions, "dimensions": [WIDTH, HEIGHT],
                     "max_color_error": max(f["max_color_error"] for f in frames),
                     "first_quadrant_samples": frames[0]["quadrant_rgb"]})
    return evidence


def _idle(ctx, label, evidence):
    started = time.monotonic()
    time.sleep(1.5)  # one-second production timeout plus bounded drain grace
    evidence["idle_grace_seconds"] = round(time.monotonic() - started, 3)
    frames = _capture(ctx, label, 2.5, evidence)
    labels = [f["pattern"] for f in frames]
    _require(not evidence["reader_deadline_reached"] and evidence["recorder_exit"] == 0,
             f"{label}: idle V4L2 capture did not complete cleanly")
    _require(len(frames) >= 2, f"{label}: expected ongoing null frames after timeout")
    _require(all(value == "black" for value in labels),
             f"{label}: camera retained image content or produced non-black timeout frames: {labels}")
    evidence["observed_idle_behavior"] = "blank_black_frames"
    evidence["privacy_timeout_ms"] = 1000
    evidence["device_teardown_expected"] = False
    return evidence


def run(ctx):
    evidence = {
        "status": "failed", "scope": "synthetic_backend_only", "device": "/dev/video10",
        "physical_camera_permissions_tracks_indicators": "unverified",
        "protocol": {"opcode": 6, "codec": "H.264 Annex-B", "codec_id": 1, "flags": 1,
                     "stop_control": "cease uplink; no webcam stop wire command in Selkies 2.0.0"},
        "stages": {},
    }
    uplink = None
    stage = "encode_fixtures"
    try:
        packets = _fixtures(ctx)
        stage = "initial_connection"
        uplink = _Uplink(ctx.ws(), packets)
        # The handler accepts webcam frames before SETTINGS; no desktop/audio capture is started.
        uplink.start((0, 1))
        time.sleep(1)
        device = ctx.guest("env -u LD_PRELOAD v4l2-ctl --device=/dev/video10 --all", timeout=8).decode("utf-8", "replace")
        _require("1280/720" in device or re.search(r"Width/Height\s*:\s*1280\s*/\s*720", device),
                 "Kernel V4L2 format is not 1280x720")
        _require("BrowserWebcam" in device, "V4L2 consumer did not identify BrowserWebcam")
        (ctx.temp / "webcam-v4l2-all.txt").write_text(device, encoding="utf-8")
        evidence["kernel_device_identity"] = "BrowserWebcam"
        pixel_format = re.search(r"Pixel Format\s*:\s*'([^']+)'", device)
        evidence["kernel_pixel_format"] = pixel_format.group(1) if pixel_format else None
        _require(evidence["kernel_pixel_format"] == "YU12", "Kernel camera is not pinned to I420/YU12")
        uplink.stop()
        stage = "initial_changing_frames"
        _active(ctx, uplink, stage, (0, 1), evidence["stages"].setdefault(stage, {}))
        stage = "explicit_sender_stop"
        uplink.stop(final_pattern=1)
        sent = uplink.sent
        _idle(ctx, stage, evidence["stages"].setdefault(stage, {}))
        uplink.check()
        _require(uplink.sent == sent, "Explicitly stopped sender continued transmitting")
        evidence["stages"][stage]["socket_remained_open"] = True
        stage = "same_socket_restart"
        _active(ctx, uplink, stage, (0, 1), evidence["stages"].setdefault(stage, {}))
        stage = "disconnect"
        uplink.close()
        _idle(ctx, stage, evidence["stages"].setdefault(stage, {}))
        evidence["stages"][stage]["uplink_frames_sent"] = uplink.sent
        evidence["stages"][stage]["server_camera_controls"] = dict(uplink.controls)
        uplink = None
        stage = "reconnect_new_patterns"
        uplink = _Uplink(ctx.ws(), packets)
        _active(ctx, uplink, stage, (2, 3), evidence["stages"].setdefault(stage, {}))
        evidence["stages"][stage]["previous_session_patterns_absent"] = True
        uplink.stop()
        uplink.check()
        evidence["status"] = "passed"
    except AssertionError as exc:
        evidence["failure"] = {"stage": stage, "message": str(exc)}
    except Exception as exc:
        # Auth/transport exceptions may contain request headers; never serialize them.
        evidence["failure"] = {"stage": stage, "exception_type": type(exc).__name__}
    finally:
        if uplink is not None:
            try:
                uplink.close()
            except Exception as exc:
                evidence["status"] = "failed"
                evidence["cleanup_failure"] = type(exc).__name__
    return evidence

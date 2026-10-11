"""Synthetic Selkies 2.0.0 backend audio checks, not browser/device acceptance.

Protocol references (tag 2.0.0): selkies-web-core/selkies-ws-core.js
extractOpusFrames, micEncodeWorkerCode, stopMicrophoneCapture; server
websockets_mode.py START_AUDIO/STOP_AUDIO and per-socket finally;
audio_control.py ensure_virtual_microphone. pcmflux 2.1.0 AudioPlayback
DECODES OPUS: the Python server's comments calling 0x02 payloads PCM are stale.
"""

from array import array
import io
import json
import math
import shlex
import struct
import subprocess
import sys
import threading
import time
import wave

import websocket


RATE = 48000
MIC_RATE = 24000
PLAY_HZ = 733
MIC_HZ = 997
MIC_NAMES = {"SelkiesVirtualMic", "output.SelkiesVirtualMic"}

class CleanupError(RuntimeError):
    """Multiple owned-resource cleanup failures on Python 3.10+."""

    def __init__(self, message, errors):
        self.errors = tuple(errors)
        super().__init__(f"{message} ({len(self.errors)} failure(s))")



def require(condition, message):
    if not condition:
        raise AssertionError(message)


def guest_python(ctx, code, *args, input=None, timeout=30):
    command = "python3 -c " + shlex.quote(code)
    command += "".join(" " + shlex.quote(str(arg)) for arg in args)
    return ctx.guest(command, input=input, timeout=timeout)


def listing(ctx, kind):
    return json.loads(ctx.guest("pactl --format=json list " + kind, timeout=10))


def module_ids(ctx):
    # This guest's pactl JSON omits module indexes; its short output retains them.
    rows = ctx.guest("pactl list short modules", timeout=10).decode().splitlines()
    return {int(row.partition("\t")[0]) for row in rows
            if "\t" in row and row.partition("\t")[0].isdecimal()}


def default(ctx, kind):
    return ctx.guest("pactl get-default-" + kind, timeout=10).decode().strip()


def pcm_tone(rate, frequency, seconds):
    values = array("h", (int(10000 * math.sin(2 * math.pi * frequency * i / rate))
                         for i in range(int(rate * seconds))))
    if sys.byteorder != "little":
        values.byteswap()
    return values.tobytes()


def analyze(raw, frequency, rate=RATE):
    require(len(raw) % 2 == 0, "Audio consumer returned a truncated s16le sample")
    samples = array("h")
    samples.frombytes(raw)
    if sys.byteorder != "little":
        samples.byteswap()
    require(len(samples) >= rate // 2,
            f"Audio consumer captured only {len(samples)} samples; need >= {rate // 2}")
    block_size = rate // 4
    coefficient = 2 * math.cos(2 * math.pi * frequency / rate)
    windows = []
    for offset in range(0, len(samples) - block_size + 1, block_size):
        s1 = s2 = energy = 0.0
        for sample in samples[offset:offset + block_size]:
            s0 = sample + coefficient * s1 - s2
            s2, s1 = s1, s0
            energy += sample * sample
        rms = math.sqrt(energy / block_size)
        power = max(0, s1 * s1 + s2 * s2 - coefficient * s1 * s2)
        tone_rms = math.sqrt(2 * power) / block_size
        windows.append((rms, tone_rms / rms if rms else 0.0))
    good = [(rms, ratio) for rms, ratio in windows if rms > 150 and ratio > 0.6]
    return {"samples": len(samples), "rate_hz": rate, "expected_hz": frequency,
            "windows": len(windows), "tone_windows": len(good),
            "max_rms_s16": round(max(x[0] for x in windows), 2),
            "max_tone_rms_ratio": round(max(x[1] for x in windows), 4)}


def assert_tone(raw, frequency, label):
    result = analyze(raw, frequency)
    require(result["tone_windows"] >= 3,
            f"{label}: expected {frequency} Hz absent from consumer PCM: {result}")
    return result


def assert_quiet(raw, label):
    result = analyze(raw, MIC_HZ)
    require(result["max_rms_s16"] < 50,
            f"{label}: guest microphone still injects audible PCM: {result}")
    return result


def ffmpeg(arguments, data):
    result = subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", *arguments],
                            input=data, capture_output=True, timeout=25)
    require(result.returncode == 0,
            "Host ffmpeg media conversion failed: " + result.stderr.decode(errors="replace")[-1500:])
    return result.stdout


def ogg_packets(data):
    """Extract real ffmpeg Opus packets, respecting continued Ogg segments."""
    position = 0
    pending = bytearray()
    packets = []
    while position < len(data):
        require(data[position:position + 4] == b"OggS" and position + 27 <= len(data),
                "ffmpeg did not produce a complete Ogg stream")
        n = data[position + 26]
        lacing = data[position + 27:position + 27 + n]
        require(len(lacing) == n, "Truncated Ogg segment table")
        position += 27 + n
        for size in lacing:
            require(position + size <= len(data), "Truncated Ogg packet payload")
            pending.extend(data[position:position + size])
            position += size
            if size < 255:
                packets.append(bytes(pending))
                pending.clear()
    require(not pending and len(packets) > 2 and packets[0].startswith(b"OpusHead")
            and packets[1].startswith(b"OpusTags"), "Missing complete Opus header/packets")
    return packets[2:]


def opus_samples(packet):
    """RFC 6716 TOC duration, in the Ogg Opus 48 kHz granule clock."""
    require(bool(packet), "Empty Opus packet from remoting server")
    toc = packet[0]
    if toc & 0x80:
        size = (RATE << ((toc >> 3) & 3)) // 400
    elif toc & 0x60 == 0x60:
        size = RATE // (50 if toc & 8 else 100)
    else:
        code = (toc >> 3) & 3
        size = RATE * 60 // 1000 if code == 3 else (RATE << code) // 100
    code = toc & 3
    require(code != 3 or len(packet) >= 2, "Truncated variable-frame Opus packet")
    count = 1 if code == 0 else (packet[1] & 63 if code == 3 else 2)
    require(0 < count * size <= 5760, "Invalid Opus packet duration")
    return count * size


def ogg_page(packet, sequence, granule, flags):
    lacing = bytes([255] * (len(packet) // 255) + [len(packet) % 255])
    require(len(lacing) <= 255, "Opus packet exceeds single Ogg page capacity")
    page = bytearray(b"OggS" + bytes([0, flags]) + struct.pack("<QII", granule, 0x41554449, sequence)
                     + b"\0\0\0\0" + bytes([len(lacing)]) + lacing + packet)
    crc = 0
    for value in page:
        crc ^= value << 24
        for _ in range(8):
            crc = ((crc << 1) ^ (0x04C11DB7 if crc & 0x80000000 else 0)) & 0xffffffff
    struct.pack_into("<I", page, 22, crc)
    return page


def decode_opus(packets, channels):
    require(channels in (1, 2), f"Probe requires mono/stereo Opus; server advertised {channels} channels")
    require(len(packets) >= 20, f"Only {len(packets)} real downlink Opus packets received")
    head = b"OpusHead" + struct.pack("<BBHIhB", 1, channels, 0, RATE, 0, 0)
    tags = b"OpusTags" + struct.pack("<II", 0, 0)
    data = bytearray(ogg_page(head, 0, 0, 2) + ogg_page(tags, 1, 0, 0))
    granule = 0
    for index, packet in enumerate(packets):
        granule += opus_samples(packet)
        data.extend(ogg_page(packet, index + 2, granule, 4 if index == len(packets) - 1 else 0))
    return ffmpeg(["-f", "ogg", "-i", "pipe:0", "-f", "s16le", "-ar", str(RATE),
                   "-ac", "1", "pipe:1"], data)


class Worker:
    def __init__(self, function):
        self.errors = []
        self.stop = threading.Event()

        def body():
            try:
                function(self.stop)
            except Exception as error:
                self.errors.append(error)

        self.thread = threading.Thread(target=body, daemon=True)
        self.thread.start()

    def finish(self, timeout=20):
        self.stop.set()
        self.thread.join(timeout)
        require(not self.thread.is_alive(), "Owned audio worker failed to stop within deadline")
        if self.errors:
            raise RuntimeError("Owned audio worker failed") from self.errors[0]


def mic_sender(ws, packets):
    def send(stop):
        started = time.monotonic()
        due = started
        index = 0
        while not stop.is_set() and time.monotonic() - started < 90:
            packet = packets[index % len(packets)]
            ws.send_binary(b"\x02" + packet)
            index += 1
            due += opus_samples(packet) / RATE
            stop.wait(max(0, due - time.monotonic()))
    return Worker(send)


def receive(ws, seconds, wanted=None):
    """Bounded receive; only expected socket timeouts are ignored."""
    deadline = time.monotonic() + seconds
    audio = []
    settings = None
    # A mic sender may use this same socket concurrently. Keep one stable
    # bounded timeout instead of shrinking its send timeout near our deadline.
    ws.settimeout(1)
    while time.monotonic() < deadline:
        try:
            value = ws.recv()
        except websocket.WebSocketTimeoutException:
            continue
        require(value != "", "Authenticated remoting WebSocket unexpectedly closed")
        if isinstance(value, bytes):
            if value[:1] == b"\x01":
                require(len(value) > 2 and value[1] == 0,
                        "Expected plain [0x01,0x00]+Opus after audioRedundancy=false")
                audio.append(value[2:])
        else:
            require(not value.startswith(("KILL ", "AUDIO_DISABLED", "MICROPHONE_DISABLED")),
                    "Remoting audio refused: " + value[:200])
            if value.startswith("{"):
                obj = json.loads(value)
                if obj.get("type") == "server_settings":
                    settings = obj["settings"]
                    if wanted == "server_settings":
                        return audio, settings
            if wanted is not None and value == wanted:
                return audio, settings
    require(wanted is None, f"Remoting did not acknowledge {wanted!r} within {seconds}s")
    return audio, settings


def record(ctx, source, seconds=2):
    # Run the real guest consumer under a supervisor which always reaps it.
    # Recording bytes cross management SSH only AFTER the WSS backend injection.
    code = """import subprocess,sys
args=['parec','--device='+sys.argv[1],'--format=s16le','--rate=48000','--channels=1','--raw','--latency-msec=50','--client-name=omarchy-backend-audio-probe']
p=subprocess.Popen(args,stdout=subprocess.PIPE,stderr=subprocess.PIPE)
try:
    try:
        out,err=p.communicate(timeout=float(sys.argv[2]))
    except subprocess.TimeoutExpired:
        p.terminate()
        out,err=p.communicate(timeout=3)
    if p.returncode not in (0,-15):
        raise RuntimeError('parec failed: '+err.decode(errors='replace'))
    sys.stdout.buffer.write(out)
finally:
    if p.poll() is None:
        p.kill()
        p.communicate(timeout=3)
"""
    return guest_python(ctx, code, source, seconds, timeout=seconds + 10)


def wait_microphone(ctx, ws, seconds=12):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        nodes = [node for node in listing(ctx, "sources") if node["name"] in MIC_NAMES]
        if nodes:
            return nodes[0]
        receive(ws, 0.2)
    raise AssertionError("WSS microphone stimulus never provisioned recordable SelkiesVirtualMic")


def playback_check(ctx, ws, fixture, channels, phase, mic_source=None):
    """Consume actual default-routed playback, optionally proving duplex PCM."""
    sink = default(ctx, "sink")
    ws.send("START_AUDIO")
    receive(ws, 45, "AUDIO_STARTED")
    # Do not pin --device: that would hide a broken system default after mic
    # setup. This is exactly how an ordinary guest playback application routes.
    play_code = "import subprocess,sys; subprocess.run(['paplay',sys.argv[1]],check=True,timeout=12)"
    player = reader = None
    mic_pcm = []
    try:
        player = Worker(lambda stop: guest_python(ctx, play_code, fixture, timeout=16))
        if mic_source is not None:
            reader = Worker(lambda stop: mic_pcm.append(record(ctx, mic_source)))
        packets, _ = receive(ws, 4)
        ws.send("STOP_AUDIO")
        receive(ws, 10, "AUDIO_STOPPED")
        stopped_packets, _ = receive(ws, 1)
        require(not stopped_packets, f"{phase}: STOP_AUDIO acknowledged but audio packets continued")
        player.finish()
        player = None
        signal = assert_tone(decode_opus(packets, channels), PLAY_HZ,
                             f"{phase}: guest current default sink -> WSS -> decoded audio")
        result = {"phase": phase, "default_sink": sink, "explicit_playback_device_override": False,
                  "channels": channels, "packets_decoded": len(packets), "signal": signal,
                  "stop_acknowledged": True, "packets_after_stop": 0}
        if reader is not None:
            reader.finish()
            reader = None
            result["concurrent_microphone_signal"] = assert_tone(
                mic_pcm[0], MIC_HZ, f"{phase}: guest mic consumer during downlink playback")
        return result
    finally:
        failures = []
        for worker in (reader, player):
            if worker is not None:
                try:
                    worker.finish()
                except Exception as error:
                    failures.append(error)
        if failures:
            raise CleanupError(f"{phase}: audio consumer cleanup failed", failures) from failures[0]


def run(ctx):
    """Prove real guest->WSS Opus and WSS->guest microphone consumer paths."""
    original_sink = default(ctx, "sink")
    original_source = default(ctx, "source")
    before_sources = listing(ctx, "sources")
    before_inputs = {node["index"] for node in listing(ctx, "sink-inputs")}
    before_modules = module_ids(ctx)
    fixture = str(ctx.guest_dir) + "/audio-playback-synthetic.wav"
    ws = sender = None
    try:
        # Fixture is materialized inside the actual guest, not injected into its
        # monitor or decoded by a replacement audio backend.
        wav = io.BytesIO()
        with wave.open(wav, "wb") as stream:
            stream.setnchannels(1)
            stream.setsampwidth(2)
            stream.setframerate(RATE)
            stream.writeframes(pcm_tone(RATE, PLAY_HZ, 8))
        guest_python(ctx, "import pathlib,sys; pathlib.Path(sys.argv[1]).write_bytes(sys.stdin.buffer.read())",
                     fixture, input=wav.getvalue())
        ws = ctx.ws()
        _, advertised = receive(ws, 10, "server_settings")
        require(advertised is not None, "Missing Selkies server_settings audio negotiation")
        channels = int(advertised["audio_channels"]["value"])
        ws.send("SETTINGS," + json.dumps({"displayId": "primary", "audioRedundancy": False}))
        ws.send("STOP_VIDEO")
        initial_playback = playback_check(ctx, ws, fixture, channels, "before microphone setup")
        playback = {"stimulus": "synthetic 733 Hz, mono s16le WAV played by guest paplay",
                    "wire": "[0x01,0x00]+Opus, RED disabled by negotiation",
                    "initial": initial_playback}

        encoded = ffmpeg(["-f", "s16le", "-ar", str(MIC_RATE), "-ac", "1", "-i", "pipe:0",
                          "-c:a", "libopus", "-application", "lowdelay", "-frame_duration", "20",
                          "-b:a", "32000", "-f", "ogg", "pipe:1"], pcm_tone(MIC_RATE, MIC_HZ, 4))
        uplink = ogg_packets(encoded)
        # Capture must already be running when creating the mic's input sink:
        # this exercises retirement/recreation of PipeWire's auto_null monitor
        # and AudioControl.route_pcmflux, not just a fresh post-setup capture.
        ws.send("START_AUDIO")
        receive(ws, 20, "AUDIO_STARTED")
        sender = mic_sender(ws, uplink)
        source = wait_microphone(ctx, ws)
        time.sleep(1)
        mic_signal = assert_tone(record(ctx, source["name"]), MIC_HZ,
                                 "Synthetic PCM -> Opus WSS microphone -> guest parec")
        playback["while_microphone_active"] = playback_check(
            ctx, ws, fixture, channels, "while microphone active", mic_source=source["name"])
        require(sender.thread.is_alive(), "Microphone sender deadline expired during duplex check")
        inputs = listing(ctx, "sink-inputs")
        input_sink = next(node for node in listing(ctx, "sinks") if node["name"] == "input")
        owned_inputs = {node["index"] for node in inputs
                        if node["index"] not in before_inputs and node["sink"] == input_sink["index"]}
        require(owned_inputs, "Guest recorded tone, but no new real playback stream feeds virtual mic sink")
        owns_source = source["name"] not in {node["name"] for node in before_sources}
        owner_module = source.get("owner_module")
        if owns_source:
            require(owner_module is not None and owner_module not in before_modules,
                    "New virtual microphone has no attributable owned module")
        sender.finish()
        sender = None
        time.sleep(1.5)
        stopped_signal = assert_quiet(record(ctx, source["name"]), "Sender stopped (client toggle-off semantics)")
        # This release has NO stop-microphone wire command. Toggle off ceases
        # sends, retaining the idle playback stream until socket disconnect.
        sender = mic_sender(ws, uplink)
        time.sleep(0.75)
        resumed_signal = assert_tone(record(ctx, source["name"]), MIC_HZ,
                                     "Microphone resume without reconnect")
        sender.finish()
        sender = None
        ws.close(timeout=2)
        ws = None
        deadline = time.monotonic() + 12
        while True:
            remaining_inputs = {node["index"] for node in listing(ctx, "sink-inputs")}
            remaining_modules = module_ids(ctx)
            remaining_sources = {node["name"] for node in listing(ctx, "sources")}
            streams_gone = owned_inputs.isdisjoint(remaining_inputs)
            module_ok = (owner_module not in remaining_modules and source["name"] not in remaining_sources
                         if owns_source else source["name"] in remaining_sources)
            if streams_gone and module_ok:
                break
            require(time.monotonic() < deadline,
                    "Disconnect leaked microphone playback streams or violated virtual-source module ownership: "
                    f"streams_gone={streams_gone}, module_ok={module_ok}, owns_source={owns_source}")
            time.sleep(0.25)
        disconnected_signal = assert_quiet(record(ctx, "input.monitor"), "Disconnected microphone sink monitor")
        # Reconnect a real client after the mic-owning socket tore down. Leave
        # the system defaults untouched; a stale/missing capture monitor must
        # surface as missing 733 Hz consumer audio rather than be repaired here.
        ws = ctx.ws()
        _, reconnect_settings = receive(ws, 10, "server_settings")
        reconnect_channels = int(reconnect_settings["audio_channels"]["value"])
        ws.send("SETTINGS," + json.dumps({"displayId": "primary", "audioRedundancy": False}))
        ws.send("STOP_VIDEO")
        playback["after_microphone_disconnect_reconnect"] = playback_check(
            ctx, ws, fixture, reconnect_channels, "after microphone disconnect and client reconnect")
        microphone = {"stimulus": "synthetic 997 Hz mono s16le at 24000 Hz, encoded to Opus at 32 kbps",
                      "wire": "[0x02]+Opus (not raw PCM)", "consumer": "guest parec 48000 Hz mono s16le",
                      "source": source["name"], "signal": mic_signal, "stopped_signal": stopped_signal,
                      "resumed_signal": resumed_signal, "disconnected_signal": disconnected_signal,
                      "owned_playback_streams_removed": len(owned_inputs),
                      "virtual_source_created_by_connection": owns_source,
                      "owned_source_module_removed": owns_source,
                      "existing_source_preserved": not owns_source,
                      "stop_semantics": "cease uplink packets; idle playback retained until disconnect"}
        return {"playback": playback, "microphone": microphone,
                "limits": ["Synthetic backend stimuli only; no physical microphone, speaker, or browser exercised.",
                           "Browser permissions, capture-track release, acoustic quality and browser playback remain unverified.",
                           "Selkies intentionally retains the idle input null sink after connection teardown."]}
    finally:
        # Attempt all owned cleanup and expose failures, never swallow them.
        cleanup_errors = []
        for worker in (sender,):
            if worker is not None:
                try:
                    worker.finish()
                except Exception as error:
                    cleanup_errors.append(error)
        if ws is not None:
            try:
                ws.close(timeout=2)
            except Exception as error:
                cleanup_errors.append(error)
        try:
            guest_python(ctx, "import pathlib,sys; pathlib.Path(sys.argv[1]).unlink(missing_ok=True)", fixture)
            # Restore only existing original nodes: PipeWire may retire auto_null
            # when Selkies provisions its real virtual nodes.
            for kind, name in (("sink", original_sink), ("source", original_source)):
                if name in {node["name"] for node in listing(ctx, kind + "s")}:
                    ctx.guest("pactl set-default-" + kind + " " + shlex.quote(name), timeout=10)
        except Exception as error:
            cleanup_errors.append(error)
        if cleanup_errors:
            raise CleanupError("Audio probe cleanup failed", cleanup_errors) from cleanup_errors[0]

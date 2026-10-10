import importlib.util
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]


def load_module(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


try:
    probe = load_module("camera_probe", ROOT / ".omarchy-media/webcam.py")
except ModuleNotFoundError as exc:
    if exc.name not in ("PIL", "websocket"):
        raise
    probe = None


@unittest.skipIf(probe is None, "Camera probe requires Pillow and websocket-client")
class CameraProbeTests(unittest.TestCase):
    def png(self, colors, size=(1280, 720)):
        image = probe.Image.new("RGB", size)
        width, height = size
        for (x, y), color in zip(((0, 0), (width // 2, 0), (0, height // 2),
                                  (width // 2, height // 2)), colors):
            image.paste(color, (x, y, x + width // 2, y + height // 2))
        stream = io.BytesIO()
        image.save(stream, format="PNG")
        return stream.getvalue()

    def test_patterns_and_black_remain_distinct(self):
        data = b"".join(self.png(colors) for colors in probe.PATTERNS)
        data += self.png(((0, 0, 0),) * 4)
        # A zero-filled YUV420 timeout frame is green, not RGB black.
        data += self.png(((0, 135, 0),) * 4)
        frames = probe._png_frames(data)
        self.assertEqual([frame["pattern"] for frame in frames],
                         [0, 1, 2, 3, "black", "unexpected"])
        self.assertTrue(all(frame["dimensions"] == [1280, 720] for frame in frames))

    def test_partial_last_png_preserves_consumed_frames(self):
        image = self.png(probe.PATTERNS[0])
        frames = probe._png_frames(image + image[:40])
        self.assertEqual(len(frames), 1)
        self.assertEqual(frames[0]["pattern"], 0)

    def test_corrupt_suffix_keeps_preceding_consumed_frames(self):
        frames = []
        with self.assertRaisesRegex(AssertionError, "not a PNG stream"):
            probe._png_frames(self.png(probe.PATTERNS[0]) + b"invalid suffix", frames)
        self.assertEqual(frames[0]["pattern"], 0)

    def test_recorder_failure_keeps_samples_and_never_serializes_stderr(self):
        for metadata in (None, {"exit": 1, "deadline": False, "elapsed_seconds": 0.25,
                                "frame_pts_seconds": [0.125]}):
            with self.subTest(metadata=metadata), tempfile.TemporaryDirectory() as temporary:
                evidence = {}
                stderr = b"Authorization: must-not-be-reported\n"
                if metadata is not None:
                    stderr += ("OMARCHY_CAPTURE_RESULT=" + json.dumps(metadata)).encode()
                process = Mock(returncode=1, stdin=None, stdout=None, stderr=None)
                process.communicate.return_value = (self.png(probe.PATTERNS[0]), stderr)
                process.poll.return_value = 1
                ctx = Mock(temp=Path(temporary))
                ctx.spawn_guest.return_value = process
                with self.assertRaises(AssertionError) as caught:
                    probe._capture(ctx, "failure", 4, evidence)
                self.assertEqual(evidence["consumed_frames"][0]["pattern"], 0)
                self.assertEqual(evidence["pattern_counts"], {"0": 1})
                self.assertNotIn("Authorization", str(caught.exception) + json.dumps(evidence))
                if metadata is not None:
                    self.assertEqual(evidence["consumed_frames"][0]["pts_seconds"], 0.125)

    def capture(self, labels):
        frames = [{"pattern": label, "dimensions": [1280, 720],
                   "max_color_error": 0, "quadrant_rgb": [[0, 0, 0]] * 4,
                   "pts_seconds": index / 8} for index, label in enumerate(labels)]

        def capture(ctx, label, seconds, evidence):
            evidence.update({"consumed_frames": frames, "frames": len(frames),
                             "reader_deadline_reached": False, "recorder_exit": 0})
            return frames
        return capture

    def test_active_failure_retains_all_samples_without_accepting_null(self):
        evidence = {}
        uplink = Mock(sent=32, controls={})
        labels = ["black", 0, 0, 1, 1, 0, 0, 1, 1]
        with patch.object(probe.time, "sleep"), patch.object(probe, "_capture", self.capture(labels)):
            with self.assertRaisesRegex(AssertionError, "unexpected or stale"):
                probe._active(None, uplink, "initial_changing_frames", (0, 1), evidence)
        self.assertEqual([frame["pattern"] for frame in evidence["consumed_frames"]], labels)
        self.assertIn("sender_warmup_seconds", evidence)

    def test_restart_and_reconnect_require_current_patterns(self):
        for stage, patterns, labels in (
            ("same_socket_restart", (0, 1), [0] * 9),
            ("reconnect_new_patterns", (2, 3), [0, 1] * 5),
        ):
            with self.subTest(stage=stage):
                with patch.object(probe.time, "sleep"), patch.object(probe, "_capture", self.capture(labels)):
                    with self.assertRaises(AssertionError):
                        probe._active(None, Mock(sent=32, controls={}), stage, patterns, {})

    def test_idle_failure_preserves_retained_image_evidence(self):
        evidence = {}
        with patch.object(probe.time, "sleep"), patch.object(probe, "_capture", self.capture([1, 1])):
            with self.assertRaisesRegex(AssertionError, "retained image"):
                probe._idle(None, "disconnect", evidence)
        self.assertEqual(evidence["frames"], 2)
        self.assertEqual(evidence["consumed_frames"][0]["pattern"], 1)
        self.assertIn("idle_grace_seconds", evidence)

    def test_idle_requires_ongoing_black_frames(self):
        with patch.object(probe.time, "sleep"), patch.object(probe, "_capture", self.capture(["black"] * 3)):
            evidence = probe._idle(None, "explicit_sender_stop", {})
        self.assertEqual(evidence["privacy_timeout_ms"], 1000)
        self.assertEqual(evidence["observed_idle_behavior"], "blank_black_frames")


if __name__ == "__main__":
    unittest.main()

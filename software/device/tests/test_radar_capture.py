import csv
import io
import json
import os
import queue
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from nhush.radar.capture import FRAME_HEADER, Profile, Recording, frame_sequence, read_frames
from nhush.radar.dreamhat import first_chirp

PAYLOAD_BYTES = 36_864


def frame(sequence):
    return FRAME_HEADER.pack(0, sequence, PAYLOAD_BYTES) + bytes(PAYLOAD_BYTES)


class ReplayRadar:
    error = None

    def __init__(self, frames=(), on_start=None, final_frame=None):
        self.frame_buffer = queue.SimpleQueue()
        self.frames = frames
        self.on_start = on_start
        self.final_frame = final_frame
        self.closed = False

    def start_capture(self):
        for index, raw in enumerate(self.frames):
            self.frame_buffer.put((raw, 1_000 + index))
        if self.on_start:
            self.on_start()

    def close(self):
        self.closed = True
        if self.final_frame is not None:
            self.frame_buffer.put((self.final_frame, 2_000))


class ShortWrite(io.BytesIO):
    name = "test output"

    def write(self, data):
        if self.tell():
            return super().write(data[:5])
        return super().write(data)


class CaptureTests(unittest.TestCase):
    def setUp(self):
        output = tempfile.TemporaryDirectory()
        self.addCleanup(output.cleanup)
        self.output = Path(output.name)
        self.stop = threading.Event()
        self.profile = Profile(self.output, self.output / "registers.txt", {}, 128, PAYLOAD_BYTES)
        self.recording = Recording(self.output, self.profile)

    def run_radar(self, radar):
        self.recording.run(self.stop, lambda _: radar)
        self.assertTrue(radar.closed)
        return json.loads((self.recording.path / "metadata.json").read_text(encoding="utf-8"))

    def test_stop_drains_queue_and_counts_missing_sequences(self):
        raws = [frame(sequence) for sequence in (0xFFFFFFFE, 1, 1, 0, 2)]
        metadata = self.run_radar(ReplayRadar(raws[:-1], self.stop.set, final_frame=raws[-1]))
        saved = self.recording.path / "frames.bin"
        self.assertEqual(saved.read_bytes(), b"".join(raws))
        with saved.open("rb") as stream:
            self.assertEqual(list(read_frames(stream, PAYLOAD_BYTES)), raws)
        with (self.recording.path / "timestamps.csv").open(newline="") as stream:
            rows = list(csv.DictReader(stream))
        self.assertEqual(len(rows), 5)
        self.assertEqual(rows[0], {"sequence": "4294967294", "host_received_unix_ns": "1000"})
        self.assertEqual(rows[-1], {"sequence": "2", "host_received_unix_ns": "2000"})
        self.assertEqual(metadata["missing_sequence_frames"], 2)
        self.assertEqual(metadata["status"], "complete")
        self.assertNotEqual(Recording(self.output, self.profile).path, self.recording.path)

    def test_malformed_frame_fails_session_and_preserves_valid_frames(self):
        invalid_version = FRAME_HEADER.pack(1, 1, PAYLOAD_BYTES) + bytes(PAYLOAD_BYTES)
        for malformed in (b"short", frame(1)[:-1], invalid_version):
            with self.subTest(malformed_size=len(malformed)):
                with self.assertRaisesRegex(ValueError, "Malformed frame"):
                    frame_sequence(malformed, PAYLOAD_BYTES)
        metadata = self.run_radar(ReplayRadar([frame(0), frame(1)[:-1], frame(2)]))
        self.assertEqual(metadata["status"], "failed")
        self.assertIn("Malformed frame 1", metadata["errors"][0])
        self.assertEqual((self.recording.path / "frames.bin").read_bytes(), frame(0) + frame(2))

    def test_partial_frame_write_keeps_previous_frame(self):
        radar = ReplayRadar([frame(0), frame(1), frame(2)])
        frames = ShortWrite()
        self.recording.record_stream(radar, self.stop, frames, io.BytesIO())
        self.assertTrue(radar.closed)
        self.assertIn("Disk write failed", self.recording.errors[0])
        self.assertEqual(frames.getvalue(), frame(0))
        self.assertEqual(self.recording.progress.frames, 1)

    def test_partial_timestamp_write_keeps_completed_raw_frame(self):
        frames, timestamps = io.BytesIO(), ShortWrite()
        self.recording.record_stream(ReplayRadar([frame(0), frame(1)]), self.stop, frames, timestamps)
        self.assertIn("Disk write failed", self.recording.errors[0])
        self.assertEqual(frames.getvalue(), frame(0) + frame(1))
        self.assertEqual(timestamps.getvalue(), b"0,1000\n")
        self.assertEqual(self.recording.timestamp_rows, 1)

    def test_stalled_acquisition_fails_session(self):
        with patch("nhush.radar.capture.STALL_SECONDS", 0):
            metadata = self.run_radar(ReplayRadar())
        self.assertEqual(metadata["status"], "failed")
        self.assertIn("Acquisition stalled", metadata["errors"][0])

    @unittest.skipUnless(os.environ.get("NHUSH_DREAMRF_DIR"), "Set NHUSH_DREAMRF_DIR to test archive samples")
    def test_dreamrf_archive_recordings(self):
        profile = Profile.load(Path(os.environ["NHUSH_DREAMRF_DIR"]))
        data_dir = profile.vendor_dir / "example_4_offline_proc" / "data"
        samples = [
            ("mmw_spi_20241119_081114_994.bin", 19),
            ("mmw_spi_20241123_115502_207.bin", 213),
        ]
        for name, count in samples:
            with self.subTest(name=name):
                original = data_dir / name
                with original.open("rb") as stream:
                    raws = list(read_frames(stream, profile.payload_bytes))
                self.assertEqual(len(raws), count)
                self.assertEqual(
                    [frame_sequence(raw, profile.payload_bytes) for raw in raws], list(range(count))
                )
                if count == 19:
                    adc = first_chirp(memoryview(raws[0])[FRAME_HEADER.size:], profile.samples_per_chirp)
                    self.assertEqual(adc.shape, (3, 128))
                    self.assertEqual(adc[:, :4].tolist(), [
                        [0x80C, 0x7DB, 0x7C3, 0x7CC],
                        [0x83C, 0x852, 0x857, 0x85F],
                        [0x7F2, 0x7F8, 0x804, 0x812],
                    ])
                self.stop.clear()
                self.recording = Recording(self.output, profile)
                metadata = self.run_radar(ReplayRadar(raws, self.stop.set))
                self.assertEqual(metadata["status"], "complete")
                self.assertEqual(metadata["frames_recorded"], count)
                self.assertEqual((self.recording.path / "frames.bin").read_bytes(), original.read_bytes())

"""Record raw DreamHAT+ frames and display the latest ADC waveform."""

import argparse
import json
import logging
import os
import queue
import struct
import sys
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from .dreamhat import FIFO_BURST_SAMPLES, FIFO_IRQ_SAMPLES, SPI_SPEED_HZ, open_radar

PROFILE_NAME = "config_3rx_3m"
FRAME_HEADER = struct.Struct("<III")
STALL_SECONDS = 2


@dataclass(frozen=True)
class Profile:
    vendor_dir: Path
    registers: Path
    settings: dict
    samples_per_chirp: int
    payload_bytes: int

    @classmethod
    def load(cls, vendor_dir):
        vendor_dir = vendor_dir.expanduser().resolve()
        driver = vendor_dir / "utility" / "BGT60TR13C.py"
        if not driver.is_file():
            raise FileNotFoundError(f"Expected {driver}. Pass the extracted MMW-HAT-Release directory.")
        config = vendor_dir / "radar_config" / PROFILE_NAME
        registers = config / "BGT60TR13C_export_registers_20241101-104319.txt"
        if not registers.is_file():
            raise FileNotFoundError(f"Missing radar registers file: {registers}")
        settings = json.loads(
            (config / "BGT60TR13C_settings_20241101-104314.json").read_text(encoding="utf-8")
        )
        try:
            frame, = settings["sequence"]
            loop, = frame["sequence"]
            chirp, = loop["sequence"]
            chirps, samples, rx_mask = loop["num_repetitions"], chirp["num_samples"], chirp["rx_mask"]
            if (chirps, samples, rx_mask) != (64, 128, 7) or any(
                type(value) is not int for value in (chirps, samples, rx_mask)
            ):
                raise ValueError("expected 64 chirps, 128 samples, and three receivers")
            if not 0 < frame["repetition_time_s"] < STALL_SECONDS:
                raise ValueError("invalid frame repetition time")
        except (KeyError, TypeError, ValueError) as exc:
            raise ValueError(f"Invalid {PROFILE_NAME} settings: {exc}") from exc
        return cls(vendor_dir, registers, settings, samples, chirps * samples * rx_mask.bit_count() * 3 // 2)


def frame_sequence(raw, payload_bytes):
    if len(raw) < FRAME_HEADER.size:
        raise ValueError("Malformed frame: incomplete DreamRF header")
    version, sequence, length = FRAME_HEADER.unpack_from(raw)
    if version != 0 or length != payload_bytes or len(raw) != FRAME_HEADER.size + length:
        raise ValueError(f"Malformed frame {sequence}: version={version}, "
                         f"header payload={length}, received={len(raw) - FRAME_HEADER.size}, "
                         f"expected={payload_bytes} bytes")
    return sequence


def read_frames(stream, payload_bytes):
    """Yield validated, unchanged DreamRF frames from a binary recording."""
    while raw := stream.read(FRAME_HEADER.size + payload_bytes):
        frame_sequence(raw, payload_bytes)
        yield raw


def write_all(stream, data):
    offset = stream.tell()
    try:
        if stream.write(data) != len(data):
            raise OSError("short write")
    except OSError as exc:
        try:
            stream.truncate(offset)
        except OSError as rollback:
            raise OSError(f"{stream.name}: {exc}. Could not truncate partial write: {rollback}") from exc
        raise OSError(f"{stream.name}: {exc}") from exc


@dataclass(frozen=True)
class Progress:
    latest: memoryview | None = None
    frames: int = 0
    gaps: int = 0


class Recording:
    def __init__(self, output_dir, profile):
        self.started = datetime.now(timezone.utc)
        self.path = output_dir / self.started.strftime("%Y%m%dT%H%M%S.%fZ")
        self.path.mkdir(parents=True)
        self.profile = profile
        self.progress = Progress()
        self.timestamp_rows = 0
        self.previous_sequence = None
        self.errors = []
        self.disk_failed = False

    def write_metadata(self, status):
        metadata = {
            "status": status,
            "started_at_utc": self.started.isoformat(),
            "finished_at_utc": None if status == "recording" else datetime.now(timezone.utc).isoformat(),
            "profile": PROFILE_NAME,
            "radar_settings": self.profile.settings,
            "registers_file": self.profile.registers.name,
            "expected_chip": "BGT60TR13C",
            "spi_speed_hz": SPI_SPEED_HZ,
            "fifo_irq_samples": FIFO_IRQ_SAMPLES,
            "fifo_burst_samples": FIFO_BURST_SAMPLES,
            "frame_version": 0,
            "payload_bytes": self.profile.payload_bytes,
            "frames_recorded": self.progress.frames,
            "timestamp_rows": self.timestamp_rows,
            "missing_sequence_frames": self.progress.gaps,
            "errors": self.errors,
        }
        temp = self.path / "metadata.json.tmp"
        temp.write_text(json.dumps(metadata, indent=2) + "\n", encoding="utf-8")
        temp.replace(self.path / "metadata.json")

    def append(self, received, frames, timestamps):
        raw, received_ns = received
        try:
            sequence = frame_sequence(raw, self.profile.payload_bytes)
        except ValueError as exc:
            self.errors.append(str(exc))
            return

        try:
            write_all(frames, raw)
            gaps = self.progress.gaps
            if self.previous_sequence is None:
                self.previous_sequence = sequence
            else:
                delta = (sequence - self.previous_sequence) % (1 << 32)
                if 0 < delta < (1 << 31):
                    gaps += delta - 1
                    self.previous_sequence = sequence
            payload = memoryview(raw)[FRAME_HEADER.size:]
            self.progress = Progress(payload, self.progress.frames + 1, gaps)
            write_all(timestamps, f"{sequence},{received_ns}\n".encode("ascii"))
            self.timestamp_rows += 1
        except OSError as exc:
            self.disk_failed = True
            self.errors.append(f"Disk write failed: {exc}")

    def record_stream(self, radar, stop, frames, timestamps):
        try:
            if not stop.is_set():
                radar.start_capture()
            last_frame = time.monotonic()
            while not (stop.is_set() or self.errors or radar.error):
                try:
                    received = radar.frame_buffer.get(timeout=0.1)
                except queue.Empty:
                    if time.monotonic() - last_frame >= STALL_SECONDS:
                        raise TimeoutError(f"Acquisition stalled for {STALL_SECONDS} seconds")
                else:
                    last_frame = time.monotonic()
                    self.append(received, frames, timestamps)
        except Exception as exc:
            self.errors.append(f"Radar acquisition failed: {exc}")
        finally:
            try:
                radar.close()
            except Exception as exc:
                self.errors.append(f"Radar shutdown failed: {exc}")

        if radar.error:
            self.errors.append(f"Radar acquisition failed: {radar.error}")
        while not self.disk_failed:
            try:
                received = radar.frame_buffer.get_nowait()
            except queue.Empty:
                break
            self.append(received, frames, timestamps)

    def run(self, stop, source_factory=open_radar):
        try:
            self.write_metadata("recording")
            with (
                (self.path / "frames.bin").open("wb", buffering=0) as frames,
                (self.path / "timestamps.csv").open("wb", buffering=0) as timestamps,
            ):
                write_all(timestamps, b"sequence,host_received_unix_ns\n")
                if not stop.is_set():
                    try:
                        radar = source_factory(self.profile)
                    except Exception as exc:
                        self.errors.append(f"Radar initialization failed: {exc}")
                    else:
                        self.record_stream(radar, stop, frames, timestamps)
                for stream in (frames, timestamps):
                    try:
                        os.fsync(stream.fileno())
                    except OSError as exc:
                        self.errors.append(f"Disk sync failed for {stream.name}: {exc}")
        except Exception as exc:
            self.errors.append(f"Recording failed: {exc}")
        finally:
            try:
                self.write_metadata("failed" if self.errors else "complete")
            except OSError as exc:
                self.errors.append(f"Could not finalize session metadata: {exc}")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--vendor-dir", type=Path, required=True, help="Extracted MMW-HAT-Release directory")
    parser.add_argument("--output-dir", type=Path, default=Path.home() / "nhush-recordings",
                        help="Session parent directory (default: ~/nhush-recordings)")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")

    try:
        from .viewer import run_viewer
    except ImportError as exc:
        parser.exit(1, f"Could not start the viewer. Install the README dependencies. {exc}\n")
    try:
        profile = Profile.load(args.vendor_dir)
        recording = Recording(args.output_dir.expanduser().resolve(), profile)
    except (OSError, ValueError) as exc:
        parser.exit(1, f"Capture failed: {exc}\n")

    print(f"Recording to {recording.path}", flush=True)
    stop = threading.Event()
    worker = threading.Thread(target=recording.run, args=(stop,), name="radar-recorder")
    run_viewer(recording, worker, stop)

    for error in recording.errors:
        print(error, file=sys.stderr)
    print(f"Saved {recording.progress.frames} frames. "
          f"Observed missing frames: {recording.progress.gaps}.")
    return int(bool(recording.errors))


if __name__ == "__main__":
    raise SystemExit(main())

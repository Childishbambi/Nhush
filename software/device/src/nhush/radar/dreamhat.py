"""Acquisition through the pinned DreamRF driver."""

import queue
import sys
import threading
import time
from contextlib import ExitStack

SPI_SPEED_HZ = 50_000_000
FIFO_IRQ_SAMPLES = 4096
FIFO_BURST_SAMPLES = 2048
MAX_PENDING_FRAMES = 128


def first_chirp(payload, samples_per_chirp):
    """Unpack the first chirp into three arrays in receiver order."""
    import numpy as np

    samples = samples_per_chirp * 3
    packed = np.frombuffer(payload, dtype=np.uint8, count=samples * 3 // 2)
    high, middle, low = packed.reshape(-1, 3).T
    adc = np.empty(samples, dtype=np.uint16)
    adc[0::2] = (high.astype(np.uint16) << 4) | (middle >> 4)
    adc[1::2] = ((middle.astype(np.uint16) & 15) << 8) | low
    return adc.reshape(samples_per_chirp, 3).T


class ReceivedFrames(queue.SimpleQueue):
    def put(self, frame, block=True, timeout=None):
        super().put((frame, time.time_ns()))
        if self.qsize() > MAX_PENDING_FRAMES:
            raise RuntimeError("Disk writer fell behind the radar frame queue")


class StopCollection(Exception):
    pass


def open_radar(profile):
    sys.path.insert(0, str(profile.vendor_dir))
    try:
        from utility.BGT60TR13C import BGT60TR13C, RET_VAL_OK
    finally:
        sys.path.pop(0)

    class CaptureDriver(BGT60TR13C):
        # These overrides target the pinned driver's private FIFO loop and resources.
        def __init__(self):
            self.started = False
            self.ready = threading.Event()
            self.error = None
            try:
                super().__init__(spi_speed=SPI_SPEED_HZ)
                self.frame_buffer = ReceivedFrames()
                if self.check_chip_id() != RET_VAL_OK:
                    raise OSError("SPI chip ID check failed: expected BGT60TR13C")
                self.load_register_config_file(profile.registers)
                self.set_fifo_parameters(
                    profile.payload_bytes // 3 * 2, FIFO_IRQ_SAMPLES, FIFO_BURST_SAMPLES
                )
            except Exception:
                self.close()
                raise

        def start_capture(self):
            self.started = True
            if self.start() != RET_VAL_OK:
                raise OSError("SPI radar start failed")
            self.ready.set()

        def _BGT60TR13C__data_collection(self):
            self.ready.wait()
            try:
                super()._BGT60TR13C__data_collection()
            except StopCollection:
                pass
            except Exception as exc:
                self.error = exc

        def _BGT60TR13C__get_fifo_data(self, num_samples):
            if self._BGT60TR13C__data_collection_stop_event.is_set():
                raise StopCollection
            try:
                data = super()._BGT60TR13C__get_fifo_data(num_samples)
            except OSError as exc:
                raise OSError(f"SPI FIFO read failed: {exc}") from exc
            if data is None or len(data) != num_samples // 2 * 3:
                raise OSError("SPI FIFO read failed: radar status error or incomplete burst")
            return data

        def close(self):
            with ExitStack() as resources:
                for name in ("spi", "rst", "irq"):
                    resource = getattr(self, f"_BGT60TR13C__{name}", None)
                    if resource is not None:
                        resources.callback(resource.close)
                if self.started:
                    self._BGT60TR13C__data_collection_stop_event.set()
                    self.ready.set()
                    worker = self._BGT60TR13C__data_collection_thread
                    if worker is not None:
                        worker.join()
                    try:
                        if self.stop() != RET_VAL_OK:
                            raise OSError("SPI radar stop failed")
                    except Exception:
                        self.hard_reset()
                        raise

        def __del__(self):
            # The recorder owns shutdown, including cleanup after a partial initialization.
            pass

    return CaptureDriver()

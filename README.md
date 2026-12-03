# Nhush Lamp

Nhush is a contactless stress-responsive lamp in development. A DreamHAT+ mmWave radar connects to a Raspberry Pi 5. The planned Pi application extracts heartbeat timing and heart rate variability (HRV) features, runs a stress model, and adjusts warm and cool LEDs through a driver.

## Architecture

```mermaid
flowchart TD
    H["DreamHAT+ radar"] <-->|"SPI through GPIO header"| P["Raspberry Pi 5"]
    PS["USB-C power supply"] --> P
    P -->|"Brightness and colour commands"| D["LED driver circuit"]
    LP["LED power supply"] --> D
    D --> W["Warm and cool LEDs"]
    P <-->|"Wi-Fi or Ethernet"| C["Development laptop"]
```

The Pi header supplies power to the DreamHAT+. The LED driver supplies current to the LEDs from the proposed separate LED power supply. LED components, driver, and power requirements are open. Radar-derived beat intervals and HRV still need validation against synchronized ECG.

## DreamHAT+ raw capture

Install 64-bit Raspberry Pi OS Desktop on the Pi 5 and attach the DreamHAT+ with the Pi powered off. Connect a monitor and open a terminal on the Pi desktop. Enable SPI in `sudo raspi-config` under **Interface Options → SPI**, reboot, and check that `ls /dev/spidev0.0` finds the device. [Raspberry Pi setup](https://www.raspberrypi.com/documentation/computers/getting-started.html) · [SPI settings](https://www.raspberrypi.com/documentation/computers/configuration.html#spi)

```bash
sudo apt update
sudo apt install curl unzip python3-spidev python3-gpiozero python3-lgpio \
  python3-numpy python3-pyqt6 python3-pyqtgraph
```

Download and unpack the pinned DreamRF archive. [DreamRF driver archive](https://github.com/DreamRF/mm-wave-DreamHat-radar/blob/016185e5bc8a4b809991c9bc219fc03c208976e7/MMW-HAT.zip)

```bash
mkdir -p "$HOME/nhush-vendor"
curl -fL https://raw.githubusercontent.com/DreamRF/mm-wave-DreamHat-radar/016185e5bc8a4b809991c9bc219fc03c208976e7/MMW-HAT.zip \
  -o "$HOME/nhush-vendor/MMW-HAT.zip"
unzip -n "$HOME/nhush-vendor/MMW-HAT.zip" -d "$HOME/nhush-vendor"
```

From the root of this repository, run the capture command as your desktop user.

```bash
export NHUSH_DREAMRF_DIR="$HOME/nhush-vendor/MMW-HAT/MMW-HAT-Release"
export PYTHONPATH="$PWD/software/device/src"
GPIOZERO_PIN_FACTORY=lgpio python3 -m nhush.radar.capture --vendor-dir "$NHUSH_DREAMRF_DIR"
```

The command checks the BGT60TR13C chip ID before starting `config_3rx_3m`. The viewer plots the latest recorded frame's first chirp as ADC counts by sample index for RX1, RX2, and RX3. Close the viewer or press Ctrl+C in the terminal to stop the sensor and drain queued frames. Acquisition and disk errors are printed in the terminal and included in session metadata when the disk permits it.

Each run creates a UTC-stamped session in `~/nhush-recordings`. Use `--output-dir /path/to/recordings` to choose another location. Budget **about 1.33 GB per hour** for raw frames at the default profile of roughly 10 frames per second.

| File | Contents |
| --- | --- |
| `frames.bin` | Original DreamRF bytes. Each frame has a 12-byte header with unsigned little-endian version, sequence, and payload length, followed by 36,864 bytes of packed ADC samples. |
| `timestamps.csv` | Frame sequence and host Unix receipt time in nanoseconds, measured when the driver queues the frame. Sensor sample times are relative to the radar's configured chirp and sample timing. |
| `metadata.json` | Radar settings, start/end times, recording status, counts, and errors. The missing-frame count covers forward gaps between recorded sequences. The driver assigns those sequences as it assembles frames. A timestamp write failure can leave a complete raw frame without a CSV row. |

### Verify a recording

Run tests with the environment above to replay both DreamRF sample recordings and check failure handling.

```bash
python3 -m unittest discover -s software/device/tests -v
```

On the Pi 5, record for 60 seconds with the monitor active. Check that all three traces update and that the frame and missing-frame counts are visible. Stop the session, replace the path below with the printed recording path, and read the recording back.

```bash
python3 - /path/to/session <<'PY'
import csv
import json
import sys
from pathlib import Path
from nhush.radar.capture import read_frames

session = Path(sys.argv[1])
metadata = json.loads((session / "metadata.json").read_text())
with (session / "frames.bin").open("rb") as frames:
    frame_count = sum(1 for _ in read_frames(frames, metadata["payload_bytes"]))
with (session / "timestamps.csv").open(newline="") as timestamps:
    timestamp_count = sum(1 for _ in csv.DictReader(timestamps))
assert metadata["status"] == "complete", metadata["errors"]
assert frame_count == timestamp_count == metadata["frames_recorded"] > 0
print(frame_count, "frames. Observed missing frames:", metadata["missing_sequence_frames"])
PY
```

Start capture again and check that it prints a new session path.

## Repository layout

Empty directories use `.gitkeep` so they appear in Git.

```text
.
├── README.md
├── .gitignore
├── hardware/
│   ├── electronics/
│   │   └── lamp_controller/
│   │       ├── libraries/
│   │       ├── bom/
│   │       └── manufacturing/
│   │           └── rev_a/
│   └── mechanical/
│       ├── exports/
│       ├── printing/
│       └── drawings/
├── software/
│   ├── device/
│   │   ├── configs/
│   │   ├── src/
│   │   │   └── nhush/
│   │   │       ├── radar/
│   │   │       ├── signal_processing/
│   │   │       ├── inference/
│   │   │       └── lighting/
│   │   ├── deploy/
│   │   └── tests/
│   ├── training/
│   │   ├── configs/
│   │   ├── notebooks/
│   │   ├── src/
│   │   └── tests/
│   └── shared/
│       └── src/
│           └── nhush_features/
├── interfaces/
├── models/
├── data/
│   └── examples/
└── docs/
    └── images/
```

| Location | Intended contents |
| --- | --- |
| `hardware/electronics/lamp_controller/` | KiCad project, schematic, and PCB. Keep custom libraries, the bill of materials, and manufacturing files with the design. |
| `hardware/mechanical/` | Versioned Onshape source links, STEP exports, print-ready files, and drawings. |
| `software/device/` | Pi-side radar acquisition, signal processing, inference, and light control. |
| `software/training/` | Model training and evaluation. |
| `software/shared/` | Feature calculations used by both the Pi application and training. |
| `interfaces/` | Agreed recording format and feature and prediction schemas. |
| `models/` | Exported models, matching preprocessing parameters, and version manifests. |
| `data/examples/` | Small, labeled fixtures. Keep bulk recordings outside Git. |
| `docs/` | Wiring, assembly, and validation notes. |

Aric owns electronics, device software, and chassis CAD. The AI teammate owns model training. Ownership of radar signal processing and HRV extraction is open.

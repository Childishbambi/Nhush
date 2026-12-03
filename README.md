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

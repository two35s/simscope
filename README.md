# SIMScope

**Read-only USB modem and SIM forensic acquisition toolkit**  
*Primary target: native macOS (Intel), user-space libusb, no kernel extension*

---

## Overview

SIMScope is a read-only toolkit for USB modem inspection and SIM/USIM forensic acquisition. It uses user-space libusb on macOS, so it does not need a kernel extension or root access for USB inspection. All commands run from one CLI: `simctl`.

**Key capabilities:**

| Feature | Command |
|---------|---------|
| USB discovery and descriptor inspection | `simctl usb inspect` / `simctl usb watch` |
| Huawei ZeroCD mode switch | `simctl usb switch --dry-run` / `--confirm` |
| Modem AT and APDU capability probes | `simctl modem probe` / `simctl modem apdu-probe` |
| SIM/USIM file acquisition | `simctl sim read-efs` |
| Forensic bundles, verification, reports | `simctl forensics acquire` / `verify` / `report` / `parse-ef` |

**Hardware status (read this first):**

| Area | Status | Notes |
|------|--------|-------|
| USB inspection (`12d1:1446` and `12d1:1003`) | Working | Verified on a real Huawei dongle on macOS. |
| ZeroCD switch (`12d1:1446` -> `12d1:1003`) | Works, slow | The switch message and CD eject work. Re-enumeration takes 30 to 60 seconds. The default wait is 60 seconds. |
| Full SIM acquisition from the dongle | **Blocked** | On the tested Huawei `12d1:1003`, the AT channel gives no reply. No SIM data is read from real hardware. |
| Mock SIM acquisition and forensics | Working | Deterministic fake SIM. Good for testing and training. |
| Direct PC/SC smart card readers | **Not supported** | There is no PC/SC backend. |

> **Important:** Do not present mock data as real SIM evidence. The `source_mode` field in the bundle records `mock` or `hardware`.

---

## Requirements

- Python 3.10 or newer.
- macOS Intel for the native mode-switch helper. USB inspection and mock modes also work on other systems with pyusb.
- **libusb** (for example `brew install libusb`).
- **OpenSSL 3 or newer** for Ed25519 signing. macOS `/usr/bin/openssl` is LibreSSL and does not support this. SIMScope searches common Homebrew paths and `PATH`. You can also set `SIMSCOPE_OPENSSL=/path/to/openssl`.
- **Xcode command line tools** only if you need to rebuild the native helper in `simscope/native/bin/`.

---

## Installation

Using a virtual environment is recommended:

```bash
git clone https://github.com/two35s/simscope.git
cd simscope
python3 -m venv .venv
./.venv/bin/pip install -e '.[dev]'
```

Verify the install:

```bash
./.venv/bin/simctl --help
```

If `simctl` is installed on your `PATH`, you can use `simctl` instead of `./.venv/bin/simctl` in the examples below.

The native mode-switch helpers are prebuilt in `simscope/native/bin/`. To rebuild them:

```bash
./scripts/build-capture-helper.sh
```

---

## Quick Start

Try the tool without hardware, using the mock SIM:

```bash
# Read all SIM files from the fake SIM
./.venv/bin/simctl sim read-efs --mock

# Read with JSON output
./.venv/bin/simctl sim read-efs --mock --json

# Acquire a full signed forensic bundle from the fake SIM
./.venv/bin/simctl forensics acquire --out ./my_bundle --mock --case-id CASE-001

# Verify the bundle
./.venv/bin/simctl forensics verify ./my_bundle

# Re-render the HTML report from the bundle
./.venv/bin/simctl forensics report ./my_bundle

# Decode raw SIM file bytes offline
./.venv/bin/simctl forensics parse-ef EF_LOCI A1B2C3D41300511A2B0A00
```

With a Huawei dongle attached:

```bash
./.venv/bin/simctl usb inspect
./.venv/bin/simctl usb switch --dry-run
sudo -v
./.venv/bin/simctl usb switch --confirm
./.venv/bin/simctl usb inspect
./.venv/bin/simctl sim read-efs --json   # currently blocked on the tested dongle
```

---

## Commands

### USB discovery and inspection

```bash
simctl usb inspect [--vid 0x12d1] [--json]
```

Find matching USB devices and read their descriptors, strings, and identification. This is read-only.

```bash
simctl usb watch [--vid 0x12d1] [--interval 1]
```

Report connect, disconnect, reconnect, and product-ID change events until Ctrl-C.

```bash
simctl usb switch --dry-run
simctl usb switch --confirm [--timeout 60] [--event-log PATH]
```

Switch Huawei `12d1:1446` ZeroCD to modem mode with the fixed usb_modeswitch message (`HuaweiNewMode=1`). `--dry-run` prints the plan and changes nothing. `--confirm` checks authorization, ejects the virtual CD, sends the fixed 31-byte message through the native helper, waits for a target product ID, inspects the new device, and writes a JSONL event.

- Only the helper is elevated. SIMScope asks for the macOS admin prompt when needed.
- Default timeout is 60 seconds. The dongle can take 30 to 60 seconds to re-enumerate.
- The default event log is `~/.simscope/hardware-events.jsonl`.
- The switch only accepts the known profile. It does not send arbitrary bytes.

### Read-only modem probes

```bash
simctl modem probe [--vid 0x12d1] [--json]
```

Run `AT`, `ATI`, `AT+CPIN?`, `AT+CIMI`, and `AT+CCID`. Identity values are redacted in the output.

```bash
simctl modem apdu-probe [--vid 0x12d1] [--json]
```

Check if `AT+CSIM` and `AT+CRSM` are available and if the device has a USB CCID interface. It does not read SIM files or write to the SIM.

### SIM/USIM file acquisition

```bash
simctl sim read-efs [--vid 0x12d1] [--mock] [--json]
```

Read and decode standard SIM/USIM Elementary Files with read-only `AT+CRSM`. Use `--mock` to read the built-in fake SIM without hardware.

Supported files (19 in total):

| App | Files |
|-----|-------|
| MF | `EF_ICCID` (with Luhn check) |
| SIM | `EF_IMSI`, `EF_SPN`, `EF_LOCI`, `EF_PSLOCI`, `EF_PLMNsel`, `EF_PLMNwAcT`, `EF_FPLMN`, `EF_SST`, `EF_AD`, `EF_PHASE`, `EF_ACC` |
| USIM | `EF_UST`, `EF_PBR` |
| TELECOM | `EF_MSISDN`, `EF_ADN`, `EF_EXT1`, `EF_LND`, `EF_SMS` (active and deleted records) |

Files that are absent on the card are reported as errors per file; they do not stop the read.

The mock SIM has 14 of the 19 files. It has dummy data only.

### Forensic bundles and reports

```bash
simctl forensics acquire --out <dir> \
  [--case-id CASE-001] [--examiner NAME] [--notes TEXT] \
  [--vid 0x12d1] [--unredacted] [--signing-key PATH] [--mock] [--json]
```

Acquire a read-only forensic bundle. Without `--mock`, it also captures USB descriptors and modem AT probe data.

Bundle layout:

| Path | Content |
|------|---------|
| `raw/` | Raw file captures, one JSON file per EF; `usb_device.json` and `modem_at.json` on hardware runs |
| `parsed/ef_decoded.json` | Decoded SIM files, identity, contacts, SMS, and residual SMS candidates |
| `acquisition.jsonl` | Chain-of-custody event log with UTC timestamps |
| `report.json` | Structured summary and findings |
| `report.html` | Self-contained HTML report. Sensitive identifiers are masked by default |
| `manifest.json` | SHA-256 hashes and sizes for every artifact |
| `manifest.json.sig` | Detached Ed25519 signature over `manifest.json` |

- Directories are written with mode `0700` and files with `0600`.
- `raw/` always keeps the full data. `--unredacted` only changes the HTML report.
- Signing keys are created in `~/.simscope/keys/` if they do not exist. They are outside the bundle. Use `--signing-key` for a different private key.

```bash
simctl forensics verify <bundle_dir> [--public-key PATH] [--json]
```

Check SHA-256 hashes, file sizes, missing files, extra files, and the Ed25519 signature. Exit code is 1 on failure.

```bash
simctl forensics report <bundle_dir> [--out report.html] [--unredacted]
```

Render or re-export the HTML report from an existing bundle.

```bash
simctl forensics parse-ef <ef_name_or_id> <hex_data> [--record-len N]
```

Decode raw SIM Elementary File hex bytes offline. Accepts an EF name such as `EF_ICCID`, `EF_SMS`, or `EF_LOCI`, or a hex file ID such as `2FE2`.

---

## Safety Rules

SIMScope is designed to be read-only:

- It never writes to the SIM. It does not send PIN or PUK values and does not run SIM authentication.
- It only uses allowlisted AT commands and read-only `AT+CRSM` / `AT+CSIM` requests.
- It never sends arbitrary AT commands or arbitrary bytes to the USB device.
- The mode switch is limited to one validated Huawei profile and fixed message.
- USB inspection only reads descriptors.

---

## Testing

```bash
./.venv/bin/pytest -q
```

**Result:** 85 passed, 3 warnings. The real hardware test is read-only and skips when no Huawei device is attached. All other tests use fakes and the mock SIM.

---

## Troubleshooting

| Problem | What to do |
|---------|------------|
| `simctl` not found | Use `./.venv/bin/simctl`, or activate the virtual environment. |
| `no OpenSSL 3+ binary found` | Install OpenSSL with Homebrew, or set `SIMSCOPE_OPENSSL` to an OpenSSL 3+ binary. |
| `usb inspect` finds no device | Check the cable and run `simctl usb inspect --vid 0x12d1`. On ZeroCD mode the dongle is `12d1:1446`. |
| `usb switch --confirm` fails at `wait` | The dongle may take up to 60 seconds. Use `--timeout 90` and run `simctl usb inspect` after it returns. |
| `simctl sim read-efs` fails or times out | The AT channel on this dongle does not answer. See the hardware status above. Use `--mock` for testing. |
| `verify` fails | Check the reported missing, mismatched, or unexpected files, and check that the matching public key is used. |

---

## References

- [Forensic Audit](reports/SIMSCOPE-FORENSIC-AUDIT.md) — independent quality audit
- [Architecture Plan](docs/MACOS-MIGRATION-PLAN.md) — architecture and migration notes
- [Hardware Reconnaissance](reports/HARDWARE-RECONNAISSANCE.md) — early hardware findings
- [Phase 5 Hardware Validation](reports/PHASE-5-HARDWARE-VALIDATION.md) — real dongle validation and AT limitation

---

*SIMScope — read-only forensic toolkit, macOS first.*

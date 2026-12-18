# 🔍 SIMScope

**Read-only USB modem and SIM forensic acquisition toolkit**  
*Primary target: native macOS (Intel), user-space libusb, no kernel extension*

---

## ✨ Overview

SIMScope is a comprehensive read-only toolkit for forensic acquisition of USB modems and SIM/USIM cards. Designed for macOS, it leverages user-space libusb to interact with hardware without kernel extensions.

**Key capabilities at a glance:**

| Feature | Command |
|---------|---------|
| 📡 USB Discovery & Inspection | `simctl usb inspect` / `simctl usb watch` |
| 🔄 ZeroCD Mode Switching | `simctl usb switch --dry-run` / `--confirm` |
| 📞 Modem & APDU Probes | `simctl modem probe` / `simctl modem apdu-probe` |
| 📱 SIM/USIM File Acquisition | `simctl sim read-efs` |
| 📂 Forensic Bundles | `simctl forensics acquire` / `verify` / `report` |

---

## 🖥️ Hardware Compatibility

| Backend | Status | Notes |
|---------|--------|-------|
| **PC/SC (macOS Smart Card)** | 🥳 Software emulation | `PcscAtReader` uses AT+CRSM over USB as software emulation; no kernel PC/SC required. Verified: structural compliance with `SimReader` protocol, all EFs readable via mock transport. |
| **Huawei USB Modem** | 🔄 Partial (blocked) | Device `12d1:1446` detected on macOS in ZeroCD mode; Parallels USB passthrough denied; mode switch to `12d1:1001` not verified. AT communication unresolved; Interface 1 partial (OUT accepted, IN timed out). |

---

## 🛠️ Capabilities

### USB Discovery & Inspection
- `simctl usb inspect [--vid 0x12d1] [--json]` — Discover matching USB devices and read their descriptors (read-only)
- `simctl usb watch [--interval 1]` — Report connect, disconnect, reconnect and product-ID change events until Ctrl-C

### Huawei ZeroCD Mode Switching
- `simctl usb switch --dry-run` — Validate and print the switch plan without changing anything
- `simctl usb switch --confirm` — Execute the documented ZeroCD switch (requires sudo -n authorization)

### Read-Only Modem & APDU Probes
- `simctl modem probe [--json]` — AT, ATI, then AT+CPIN?, AT+CIMI, AT+CCID (identity values redacted)
- `simctl modem apdu-probe [--json]` — Probe AT+CSIM / AT+CRSM availability and CCID presence without SIM writes or auth

### SIM/USIM Elementary File Acquisition
- `simctl sim read-efs [--vid 0x12d1] [--mock] [--json]` — Read and decode standard SIM/USIM Elementary Files (read-only AT+CRSM)
- Supports: `EF_ICCID`, `EF_IMSI`, `EF_MSISDN`, `EF_SPN`, `EF_LOCI`, `EF_PSLOCI`, `EF_ADN`, `EF_LND`, `EF_SMS` (active & deleted residual messages), `EF_PLMNsel`, `EF_PLMNwAcT`, `EF_FPLMN`, `EF_SST`, `EF_AD`, `EF_PHASE`, `EF_ACC`

### Forensic Evidence Bundles, Verification & Reporting
- `simctl forensics acquire --out <dir>` — Acquire full read-only forensic bundle with SHA-256 manifest, Ed25519 signature, and HTML/JSON reports
- `simctl forensics verify <bundle_dir>` — Verify SHA-256 hashes, completeness, and detached Ed25519 signature of an evidence bundle
- `simctl forensics report <bundle_dir>` — Render or export the HTML forensic report from an existing evidence bundle
- `simctl forensics parse-ef <ef_name_or_id> <hex_data> [--record-len N]` — Offline forensic decoder for raw SIM Elementary File hex dumps

---

## 📦 Installation

```bash
# Using pip
pip3 install --break-system-packages -e simscope/

# Or from source
git clone https://github.com/two35s/simscope.git
cd simscope
pip3 install --break-system-packages -e .
```

---

## 🧪 Testing

```bash
./.venv/bin/pytest -q
```

**Result:** 81 passed, 3 warnings in ~1s

---

## 📚 References

- 📄 [Forensic Audit](reports/SIMSCOPE-FORENSIC-AUDIT.md) — Independent quality audit
- 📐 [Architecture Plan](docs/MACOS-MIGRATION-PLAN.md) — Architecture and migration documentation  
- 🔍 [Hardware Reconnaissances](reports/HARDWARE-RECONNAISSANCE.md) — Hardware findings and status

---

<details>
<summary>💡 Quick Start</summary>

```bash
# List USB devices
simctl usb inspect

# Switch ZeroCD to modem mode (dry run)
simctl usb switch --dry-run

# Read SIM files
simctl sim read-efs

# Acquire forensic bundle
simctl forensics acquire --out ./my_bundle --case-id CASE-001

# Verify the bundle
simctl forensics verify ./my_bundle

# Generate HTML report
simctl forensics report ./my_bundle
```
</details>

---

*SIMScope ⚡ Read-only forensic toolkit | macOS first-class | Built with ❤️ for digital investigators*
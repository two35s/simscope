# SIMScope Phase 5: Real-Hardware Forensic Validation Report

**Date:** 2026-12-17  
**Host:** Native Intel x86_64 macOS 15.8.3 (Build `24H241`, Darwin 24.6.0), user-space `libusb` via `pyusb` (no kernel extension)  
**Hardware Under Test:** Huawei Mobile USB Dongle (`0x12d1:0x1446` -> `0x12d1:0x14ac` -> `0x12d1:0x1003`)

---

## 1. Executive Summary

Real-hardware validation was executed against the physically attached Huawei USB dongle on native Intel macOS:
- **USB Discovery & Descriptor Inspection (`12d1:1446` ZeroCD and `12d1:1003` Modem)**: **Hardware Verified**.
- **ZeroCD Mode Switching (`12d1:1446` -> `12d1:1003`)**: **Hardware Tested** — the native `usb_capture_switch` helper ejected `/dev/disk2` and transmitted the 31-byte `HuaweiNewMode=1` CBW (`send_ok=True`). The device re-enumerated past the 20s wait window (observed transiently as `12d1:14ac` in `system_profiler` and then settled at `12d1:1003`). Note that `0x1003` is not currently in `HUAWEI_ZEROCD_PROFILE.target_product_ids` in `simscope/usb/switch.py`.
- **AT / APDU / SIM Acquisition (`12d1:1003`)**: **Unavailable / Stopped Safely** — neither `/dev/cu.*` serial nodes nor a USB CCID (`0x0B`) interface are exposed on macOS, and user-space `libusb` bulk transfers on both vendor-specific (`0xff/0xff/0xff`) interfaces did not yield an AT response (`[Errno 60]` timeout on Interface 0 OUT `0x01`; `AT\r` accepted on Interface 1 OUT `0x02` but IN `0x82` timed out; `SET_CONTROL_LINE_STATE` stalled with `[Errno 32] Pipe error`).

Per Phase 5 discipline, execution stopped safely at the unavailable AT/APDU transport layer. **No SIM Elementary Files (`EF_ICCID`, `EF_IMSI`, `EF_ADN`, `EF_SMS`, etc.) were read from physical hardware, and no mock results are reported as hardware results.**

---

## 2. Pre-Acquisition Hardware Checks (Actual Observed Evidence)

### 2.1 Pre-Switch ZeroCD Inspection (`simctl usb inspect --vid 0x12d1`)
- **Device:** `12d1:1446`, bus `020`, port `2`, addr `6`, high speed (480 Mbps)
- **Strings:** `HUAWEI Technology` / `HUAWEI Mobile`, serial: `none`
- **Identification:** `HUAWEI USB modem (ZeroCD) (mode: zerocd)`
- **Interfaces:** Configuration 1 (500 mA), 2 × Mass Storage (`08/06/50`), bulk 512 endpoints (`0x81`/`0x01`, `0x02`/`0x82`)
- **Virtual CD:** `/dev/disk2` mounted at `/Volumes/Internet Mobile`

### 2.2 Mode Switch Execution (`simctl usb switch --confirm`)
- **Ejected:** `/dev/disk2`
- **Helper (`usb_capture_switch`):** `result=message_sent`, `stage=send`, `send_ok=True`, `bytes_transferred=31`
- **Wait stage:** Timed out at 20s (`stage='wait'`). Subsequent `system_profiler SPUSBDataType` observed `12d1:14ac`, and `ioreg`/`pyusb` then observed the settled modem PID **`12d1:1003`** (bus `20`, addr `4`).

### 2.3 Post-Switch Modem Inspection (`simctl usb inspect --vid 0x12d1`)
- **Device:** `12d1:1003`, bus `020`, port `2`, addr `4`, high speed
- **Configuration 1:** 500 mA, attributes `0xe0`, 2 interfaces:
  - `interface 0 alt 0`: class `0xff` (Vendor-specific) subclass `0xff` protocol `0xff` — `0x81 IN bulk 512`, `0x01 OUT bulk 512`
  - `interface 1 alt 0`: class `0xff` (Vendor-specific) subclass `0xff` protocol `0xff` — `0x82 IN bulk 512`, `0x02 OUT bulk 512`
- **macOS Serial Nodes (`/dev/cu.*`, `/dev/tty.*`):** None created for Huawei (only Bluetooth ports present).
- **USB CCID (`0x0B`) Interfaces:** None (`direct_apdu.available = False`).

### 2.4 AT & APDU Transport Probes on `12d1:1003`
- **Interface 0 (`0x81` IN / `0x01` OUT):** `simctl modem probe` and `simctl modem apdu-probe` failed on `AT` with `bulk OUT write failed: [Errno 60] Operation timed out` (even after `clear_halt`). `SET_CONTROL_LINE_STATE` (`0x21/0x22`) returned `[Errno 32] Pipe error`.
- **Interface 1 (`0x82` IN / `0x02` OUT):** `bulk OUT` (`0x02`) succeeded (`write: 3` bytes for `AT\r`), `SET_CONTROL_LINE_STATE` (`0x21/0x22`) returned `[Errno 32] Pipe error`, and `bulk IN` (`0x82`) timed out with no data returned (`timeout waiting for response to AT`).
- **PIN / Write Safety:** No PIN, PUK, SIM write, update, delete, or authentication commands were sent.

---

## 3. SIM Acquisition, Phonebook & SMS Validation Status

| Component | Implemented | Unit Tested | Mock Tested | Standards Fixture Tested | Hardware Tested | Hardware Verified |
|---|---|---|---|---|---|---|
| USB Discovery & Descriptors (`12d1:1446`, `12d1:1003`) | Yes | Yes | Yes | N/A | **Yes** | **Yes** |
| ZeroCD Mode Switch (`12d1:1446` -> `12d1:1003`) | Yes | Yes | Yes | N/A | **Yes** | Partial (`0x1003` outside 20s/PID list) |
| Read-Only AT / CRSM / CSIM Allowlist | Yes | Yes | Yes | Yes | **Yes** (blocked at transport) | No (modem AT port unresponsive) |
| Initial SIM EFs (`EF_ICCID`, `EF_IMSI`, `EF_AD`, `EF_SST`/`UST`, `EF_SPN`) | Yes | Yes | Yes | Yes | **No** (stopped safely) | **No** |
| Phonebook (`EF_ADN`, `EF_PBR`, `EF_EXT1`) | Yes | Yes | Yes | Yes | **No** (stopped safely) | **No** |
| SMS & Residual SMS Candidates (`EF_SMS`) | Yes | Yes | Yes | Yes | **No** (stopped safely) | **No** |
| Forensic Bundles, SHA-256 & Ed25519 Verify + 6 Tamper Checks | Yes | Yes | Yes | Yes | **No** (mock-verified only) | **No** |

---

## 4. Errors, Limitations & Next Steps

1. **Missing Target PID `0x1003` & Re-enumeration Delay:** `HUAWEI_ZEROCD_PROFILE.target_product_ids` in `simscope/usb/switch.py` does not include `0x1003`, and the dongle took >20s to settle from `12d1:1446` -> `12d1:14ac` -> `12d1:1003`.
2. **Huawei `12d1:1003` User-Space Serial Protocol on macOS:** Without a Huawei macOS serial kext or a vendor-specific USB initialization sequence for `12d1:1003` (`0xff/0xff/0xff` interfaces), bulk IN `0x82` returns no AT response and `SET_CONTROL_LINE_STATE` stalls. A dedicated PC/SC CCID smartcard reader (with standard USB class `0x0B`) or a CDC-ACM modem exposing `/dev/cu.*` is recommended for native macOS SIM acquisition.

---

## 5. Test Results

Command: `./.venv/bin/pytest -q` (run with Huawei `12d1:1003` attached)  
Result: **57 passed, 0 skipped**

- `tests/test_libusb_hardware.py::test_real_huawei_device_read_only_inspection`: **PASSED** against real `12d1:1003` hardware.
- `tests/test_forensics.py`: **PASSED**, including all 6 tamper-detection scenarios (modified raw file, modified decoded file, missing file, unexpected file, modified manifest, and corrupted/missing Ed25519 signature) against the mock forensic bundle.
- `tests/test_at.py`, `tests/test_at_allowlist.py`, `tests/test_descriptors.py`, `tests/test_engine.py`, `tests/test_switch.py`, `tests/test_sim_decoders.py`, `tests/test_sim_reader.py`, `tests/test_standards_fixtures.py`: **PASSED**.

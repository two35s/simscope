# SIMScope Phase 5.1 — Huawei USB Serial Transport Report

**Date:** 2026-12-17  
**Target Hardware:** Huawei Mobile (`0x12d1:0x1446` ZeroCD → `0x12d1:0x14ac` transient → `0x12d1:0x1003` settled)  
**Host:** Native Intel x86_64 macOS 15.8.3 (Darwin 24.6.0), user-space `libusb` 1.0.30 (no kernel extension)

---

## 1. Modem State Classification & Transition Fixes

Implemented in `simscope/usb/switch.py` and `simscope/usb/engine.py`:
- **`0x1003` Target Recognition:** Added `0x1003` (`HUAWEI_PRODUCT_E220`) to `HUAWEI_ZEROCD_PROFILE.target_product_ids` (now 17 documented PIDs; arbitrary Huawei PIDs remain rejected).
- **Descriptor Fingerprint (`identify()`):** `12d1:1003` is identified as `HUAWEI USB modem (E220/1003) (mode: modem)` only when its configuration exposes two `0xFF/0xFF/0xFF` interfaces, each with bulk IN and bulk OUT endpoints.
- **Already-Switched Guard:** `ModeSwitcher.plan()` checks whether a documented target PID is already present on the bus and raises `SwitchError("device is already in switched modem mode (12d1:1003); ZeroCD switch is not needed")`, preventing repeated ZeroCD switching. Verified on live hardware (`simctl usb switch --dry-run`).

---

## 2. Linux USB Serial Driver Research (`option.c` / `usb-wwan.c`)

Reviewed upstream Linux kernel `drivers/usb/serial/option.c`, `usb-wwan.c`, and `usb-wwan.h`:
- **Device Registration:** `12d1:1003` is registered as `HUAWEI_PRODUCT_E220` via `USB_DEVICE_AND_INTERFACE_INFO(HUAWEI_VENDOR_ID, HUAWEI_PRODUCT_E220, 0xff, 0xff, 0xff)`.
- **Interface & Endpoint Mapping:** Each `FF/FF/FF` interface pairs one Bulk IN and one Bulk OUT endpoint (`0x81`/`0x01` on Interface 0; `0x82`/`0x02` on Interface 1).
- **Receive URB Architecture (`usb_wwan_open()`):** Before transmitting, `usb-wwan` allocates and submits **`N_IN_URB = 4`** concurrent asynchronous bulk-IN URBs (`IN_BUFLEN = 4096`) per port and re-submits each URB in its completion callback.
- **Control Line Setup (`usb_wwan_send_setup()`):** Sends CDC ACM `SET_CONTROL_LINE_STATE` (`0x21, 0x22`) only on interfaces permitted by the driver's `sendsetup` bitmask; sending it to non-CDC `FF/FF/FF` interfaces on this device stalls with `[Errno 32] Pipe error`.

*(Task 3 Linux baseline note: Parallels USB passthrough to the Ubuntu VM remains blocked by macOS authorization as documented in `reports/HARDWARE-RECONNAISSANCE.md`, so a live Linux `/dev/ttyUSB*` baseline could not be captured on this host.)*

---

## 3. Native macOS Async `libusb` Transport Implementation

Implemented `AsyncLibusbAtTransport` in `simscope/modem/libusb_serial.py`:
- Opens `12d1:1003` via `libusb-1.0.dylib` (`ctypes`).
- Claims the target interface (`libusb_claim_interface`) and selects alternate setting `0` (`libusb_set_interface_alt_setting`).
- Pre-submits **4 concurrent asynchronous 4096-byte bulk-IN transfers** (`timeout=0`) and starts a dedicated `libusb_handle_events_timeout_completed` thread **before** any bulk-OUT write.
- Sends AT commands via `libusb_bulk_transfer` on bulk OUT (`is_allowed_at_command` enforced).
- Does **not** send CDC ACM `SET_CONTROL_LINE_STATE` to `FF/FF/FF` interfaces and does **not** send undocumented vendor control requests.
- Cancels transfers, joins the event thread, frees transfers, and releases interfaces cleanly on exit.

---

## 4. Actual Hardware AT & SIM Probe Evidence (`12d1:1003`)

Tested live against `12d1:1003` (bus `20`, port `2`, addr `4`) on both interfaces using `AsyncLibusbAtTransport` (`timeout_ms=1500`):

| Interface | Endpoints | Command | Bulk OUT Result | Bulk IN Result |
|---|---|---|---|---|
| **Interface 1** | `0x82` IN / `0x02` OUT | `AT` | `rc=0`, `3` bytes written | `timeout waiting for response to AT` (`0` bytes) |
| **Interface 1** | `0x82` IN / `0x02` OUT | `ATI` | `rc=0`, `4` bytes written | `timeout waiting for response to ATI` (`0` bytes) |
| **Interface 1** | `0x82` IN / `0x02` OUT | `AT+CPIN?` | `rc=0`, `9` bytes written | `timeout waiting for response to AT+CPIN?` (`0` bytes) |
| **Interface 0** | `0x81` IN / `0x01` OUT | `AT` | `rc=-7` (`LIBUSB_ERROR_TIMEOUT`, `0` bytes) | `0` bytes |
| **Interface 0** | `0x81` IN / `0x01` OUT | `ATI` | `rc=-7` (`LIBUSB_ERROR_TIMEOUT`, `0` bytes) | `0` bytes |
| **Interface 0** | `0x81` IN / `0x01` OUT | `AT+CPIN?` | `rc=-7` (`LIBUSB_ERROR_TIMEOUT`, `0` bytes) | `0` bytes |

### SIM / APDU Capability Findings
- Because `AT\r` did not return `OK` on either Interface 0 or Interface 1, **no SIM acquisition (`AT+CSIM`, `AT+CRSM`, `EF_ICCID`, `EF_IMSI`) was performed or claimed** on physical hardware.
- No PIN, PUK, write, update, delete, or authentication commands were sent.

---

## 5. Automated Test Results

Command: `./.venv/bin/pytest -q` (run with `12d1:1003` attached)  
Result: **59 passed, 0 skipped**

- Includes `tests/test_switch.py::test_1446_to_1003_transition_and_already_switched_guard` (unit/mock).
- Includes `tests/test_engine.py::test_identify_12d1_1003_modem_profile` (unit).
- Includes `tests/test_libusb_hardware.py::test_real_huawei_device_read_only_inspection` (**PASSED** against real `12d1:1003` hardware).

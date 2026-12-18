# SIMScope — macOS Migration Plan

Date: 2026-12-17
Target: native macOS on the Intel x86_64 Mac (no Parallels, Ubuntu, or Linux dependency)
Current phase: **Phases 1–4 implemented (USB, ZeroCD switch, read-only AT/CRSM/SIM decoding, signed forensic bundles); audited in `reports/SIMSCOPE-FORENSIC-AUDIT.md` (physical SIM/AT hardware pass pending)**

## 1. Repository audit

Before this change, `~/simscope` contained only `reports/HARDWARE-RECONNAISSANCE.md` and a local `.venv`. There was no application source, no mock transport, no tests, and no git repository. Nothing existing needed to be preserved beyond the report. To satisfy the intent of keeping hardware-free tests, Phase 1 introduces a minimal `UsbBackend` protocol plus a fake backend used by the automated tests. The report is kept as-is with a status update pointing here.

## 2. Constraints

- Native macOS, user-space only: no kernel extension, no root, no Parallels or Linux.
- libusb via `pyusb` is the macOS USB hardware layer (`/usr/local/opt/libusb` 1.0.30, `pyusb` 1.3.1, `.venv` Python 3.15.1).
- Read-only until explicitly proven otherwise: Phase 1 issues only `GET_DESCRIPTOR` control reads and libusb enumeration. No `SET_CONFIGURATION`, reset, detach, mass-storage SCSI command, or mode-switch request.
- Never write SIM contents, guess PIN/PUK, or submit PINs.
- Never present unverified AT/APDU/SIM capabilities as working.

## 3. Phase 1 — macOS USB engine (implemented)

Package layout:

| File | Role |
|---|---|
| `simscope/usb/models.py` | Frozen dataclasses: `DeviceSummary`, `DeviceDescriptor`, `ConfigurationInfo`, `InterfaceInfo`, `EndpointInfo`, `DeviceInfo`, `Identification`, `UsbEvent`. |
| `simscope/usb/descriptors.py` | Pure parsers for raw device and configuration descriptors (tested against bytes captured from real hardware). |
| `simscope/usb/backend.py` | `UsbBackend` protocol: `list_devices(vendor_id)`, `inspect(summary)`. |
| `simscope/usb/libusb_backend.py` | pyusb implementation: enumeration, `GET_DESCRIPTOR` reads for device/configuration/string descriptors. |
| `simscope/usb/engine.py` | Discovery, rule-based identification, reconnect/mode-change detection (`poll()` / `watch()`). |
| `simscope/cli.py` | `simctl usb inspect [--vid 0x12d1] [--json]`, `simctl usb watch [--interval]`. |
| `tests/` | Descriptor, engine/state-machine, and optional real-hardware read-only tests. |

### Verified on the real device

Ran on the Intel Mac with the dongle attached, non-root, no kext:

- Discovery: `12d1:1446` found via libusb at bus 020, port 2, address 4, high speed.
- Identification: `HUAWEI`, mode `zerocd`, product strings `HUAWEI Technology` / `HUAWEI Mobile`, no serial string.
- Read-only control transfers succeeded: device descriptor (18 bytes), configuration descriptor (55 bytes), string descriptor language ID `0x0409`, manufacturer/product/config strings.
- Interfaces: 2 × Mass Storage (class `0x08`, subclass `0x06`, protocol `0x50`), each with one bulk IN and one bulk OUT endpoint, max packet 512, config 1 at 500 mA.
- `simctl usb inspect`, `--json`, and initial `simctl usb watch` output verified; 9 tests pass, including the real-hardware read-only test.

### Not yet proven in Phase 1

- Reconnect detection was unit-tested against a fake backend and verified only for the initial `connected` event on hardware. A physical unplug/replug has not been performed as part of Phase 1.
- No mode switch, AT command, APDU exchange, SIM access, or acquisition has been executed on macOS.

## 4. Phase roadmap

### Phase 2 — Huawei ZeroCD switching (next)

1. Research open-source references before sending anything: the `usb_modeswitch` device database entry for `12d1:1446` (`HuaweiNewMode=1`, target product list), its udev rules, and the usb_modeswitch implementation of Huawei mode switching. Confirm what wire action `HuaweiNewMode=1` implies for this ZeroCD configuration (mass-storage interfaces, no serial interface).
2. Add `simscope/modeswitch/` with a dry-run default: show the planned request/sequence and require explicit user opt-in to send it. Log pre/post descriptors and events.
3. After switching, detect the new product ID (do not assume `0x1001`; the database lists several targets), re-enumerate interfaces, and inspect descriptors with the existing Phase 1 engine.
4. Determine from actual descriptors how AT communication can be reached on macOS (built-in `/dev/cu.*` serial driver vs libusb bulk endpoints on vendor-specific interfaces). Do not assume either works.
5. Exit criteria: reproducible switch to a verified PID, post-switch interface map, and a proven read-only AT channel or an explicit finding that AT/APDU is unreachable natively.

### Phase 3 — SIM communication

- AT transport with timeouts, line framing, and `+CME ERROR`/`+CMS ERROR` mapping on top of the proven Phase 2 channel.
- Read-only probes in order: `AT`, `AT+CPIN?` (status only), `AT+CIMI`, `AT+CCID`, operator, then phonebook/SMS storage probes, then APDU probes (`AT+CSIM`/`AT+CRSM`) only if supported.
- Keep AT transport and SIM filesystem/APDU transport as separate capabilities; a working AT channel does not imply direct APDU access. Report unsupported commands explicitly.

### Phase 4 — Forensics

- Raw acquisition, EF filesystem parsing, SHA-256 of raw captures, evidence manifests, JSON/HTML reports, verification pass.

### Phase 5 — Cross-platform

- Keep `UsbBackend` as the platform seam; add Linux and Windows backends later without changing models/engine/CLI.
- Keep AT/serial transport behind its own backend so macOS, Linux, and Windows can differ in how serial ports are exposed.

## 5. Test strategy

- Pure tests for descriptor parsing and identification/state transitions use captured bytes and a fake `UsbBackend` (no hardware required).
- `tests/test_libusb_hardware.py` is read-only and skips automatically when no Huawei USB device is attached.
- Every later phase adds mock-backed tests first and a real-hardware check only where the operation is proven safe.

## 6. Quickstart

```bash
python3 -m venv .venv && ./.venv/bin/pip install -e '.[dev]'
./.venv/bin/simctl usb inspect
./.venv/bin/simctl usb inspect --json
./.venv/bin/simctl usb watch --interval 1
./.venv/bin/pytest -q
```

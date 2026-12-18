# SIMScope — Hardware Reconnaissance

> **Update (2026-12-17, later):** The target platform is now **native macOS**. The Parallels blocker below is bypassed for the project path: Phase 1 confirmed non-root, read-only libusb access to the dongle on the macOS host (discovery + `GET_DESCRIPTOR` control reads). See `docs/MACOS-MIGRATION-PLAN.md`. Every AT/SIM/APDU row below remains **NOT EXECUTED**.

Status: **INCOMPLETE — BLOCKED at USB passthrough**
Date: 2026-12-17
Phase: 1 (Hardware Discovery)
Tests executed: host-side enumeration only. All `AT` / SIM / APDU tests: **NOT EXECUTED** (device never reached the Linux guest).

---

## 1. Executive summary

| Item | Result |
|---|---|
| Huawei modem detected on host | Yes — `12d1:1446` ("HUAWEI Mobile"), USB 2.0 High Speed |
| Current USB mode | ZeroCD / mass-storage only (two SCSI-BOT interfaces, CD-ROM) |
| Device reachable from Ubuntu VM | **No** — Parallels refuses capture, macOS denies authorization |
| Mode switch performed | No (blocked) |
| Serial ports in guest | None (`/dev/ttyUSB*`, `/dev/ttyACM*` absent) |
| `AT`, `AT+CPIN?`, `AT+CIMI`, `AT+CCID` | Not tested |
| `AT+CPBR`, `AT+CPMS`/`AT+CMGL` | Not tested |
| Direct APDU / PC-BY-AT (`AT+CSIM`, `AT+CRSM`) | Not tested |

No claim in this report about AT or SIM capabilities is verified. Section 8 lists expected capabilities only, as hypotheses to test once the device reaches the VM.

---

## 2. Host environment

- macOS 15.8.3 (24H241), Intel x86_64 Mac with Apple T2 (MacBook Pro, Touch Bar).
- Parallels Desktop 26.5.0 (57613).
- VMs available: `Ubuntu 22.04.2` (UUID `{d5904002-d068-4c85-96d6-cab607ccc7a8}`), `Kali Linux` (suspended).
- Guest: Ubuntu 22.04.5 LTS (kernel 6.8.0-136-generic, x86_64, hostname `ubuntu-linux-22-04-02-desktop`).

## 3. Detected hardware (as seen by macOS)

USB device descriptor:

| Field | Value |
|---|---|
| idVendor | `0x12D1` (Huawei Technologies) |
| idProduct | `0x1446` |
| bcdDevice | `0x0000` |
| bcdUSB | 2.00 (480 Mbps, High Speed) |
| Manufacturer | HUAWEI Technology |
| Product | HUAWEI Mobile |
| Serial | none (`bSerialNumber = 0`) |
| Configurations | 1 (selected config 1) |
| Device class / subclass / protocol | 0 / 0 / 0 (defined per interface) |
| Location ID (current) | `0x14200000` (port HS02, direct) |

Configuration 1 interfaces (from `ioreg`):

| Interface | Class | Subclass | Protocol | Endpoints |
|---|---|---|---|---|
| 0 | `0x08` Mass Storage | `0x06` SCSI | `0x50` BOT | 2 |
| 1 | `0x08` Mass Storage | `0x06` SCSI | `0x50` BOT | 2 |

Bound driver: `IOUSBMassStorageDriver` (USBMSC identifiers reported twice → 2 LUNs, disk `disk2`).

Storage presented:

- `CD_partition_scheme` 154.1 MB, `Apple_partition_scheme` 134.2 MB, `Apple_partition_map`, `Apple_HFS` 24.4 MB named **Internet Mobile**.
- Contents: `Mobile Partner.app` (2010, `AutoOpen` is i386 + ppc), `MobilePartner.mpkg`, icons. It is the Huawei ZeroCD driver disc; cannot run on macOS 15.

Other macOS observations:

- No `/dev/cu.*` or `/dev/tty.*` serial device is created.
- CryptoTokenKit `ifdreader` logs `new device skipped: 0x12d1/0x1446` — not a PC/SC reader, no CCID interface.
- While macOS probes the virtual CD, the kernel logs repeated `endpoint 0x81: pipe stalled` (SCSI probe on absent media); the device remains enumerated and working as a CD.

Raw mode history (Parallels log, same device, earlier date):

- 2026-11-14 20:47:29 — successful manual attach at location `14110000` (behind a `USB2.0 Hub`), device name `HUAWEI Mobile #2`; the VM had it.

## 4. Mode-switch assessment

- `12d1:1446` is a Huawei **ZeroCD (mass-storage) mode** PID. Expected switched PID per `usb_modeswitch` data is in the target list `1001,1404,1406,140b,140c,1412,1417,141b,1429,1432,1433,1436,14ac,1506,150c,1511` (most commonly `12d1:1001` for this generation).
- The Ubuntu guest already ships:
  - `/usr/sbin/usb_modeswitch` and `/usr/share/usb_modeswitch/configPack.tar.gz` with an entry `12d1:1446`:
    ```
    TargetVendor=0x12d1
    TargetProductList="1001,1404,1406,140b,140c,1412,1417,141b,1429,1432,1433,1436,14ac,1506,150c,1511"
    HuaweiNewMode=1
    ```
  - udev rule `/lib/udev/rules.d/40-usb_modeswitch.rules`: any Huawei `idVendor=12d1` with interface 00 class `08` (mass storage) triggers `usb_modeswitch` automatically on plug.
- `option`, `usbserial`, `cdc_acm`, `usb_storage` kernel modules are available under `/lib/modules/6.8.0-136-generic/` (none loaded — no device).
- Mode switch itself: **not performed; cannot be verified until the device is visible in the guest.**

## 5. Guest (Ubuntu) environment reconnaissance

| Item | State |
|---|---|
| OS / kernel | Ubuntu 22.04.5 LTS, 6.8.0-136-generic |
| `lsusb` | present |
| `usb_modeswitch` + data for `12d1:1446` | present |
| `picocom` | present |
| `minicom` | missing (not needed) |
| `udevadm` | present |
| `python3` | 3.10.12 |
| `pip3` | **missing** |
| `pyserial` | **not installed** |
| `typer` | **not installed** |
| `pytest` | **not installed** |
| `apt-get` | present |
| Outbound network | yes (`https://pypi.org` reachable) |
| USB bus | only Parallels virtual mouse `203a:fffc` and root hubs |
| `/dev/ttyUSB*`, `/dev/ttyACM*` | absent |
| `/dev/sr0` | exists (guest's own CD device, not the modem — no USB 12d1 device is attached) |

Toolchain note: Phase 2+ will need `pip`/`venv` (`python3 -m ensurepip` or `apt install python3-pip python3-venv`) plus `pyserial`, `typer`, `pytest`. Not installed yet by design.

## 6. Blocking issue — Parallels USB passthrough

### Symptom

Device stays on macOS at `14200000`; the Ubuntu guest never sees it (`lsusb` has no `12d1:*`).

### Evidence (Parallels log, `~/Parallels/Ubuntu 22.04.2.pvm/parallels.log`)

Every attach attempt (automatic at VM boot, automatic after replug, manual from menu) ends with:

```
[USB] ConnectToBus: reason: manual, device: 14200000|12d1|1446|high|--|Empty (HUAWEI Mobile)
[EHC13:12d1:1446] Open host device
[EHC13:12d1:1446] User have not autorized access to USB Device 14200000
[020d0000][EHC] Failed to initialize new USB device <14200000|...>: err 0xfffffdb1
[USB] ConnectToBus: result: -591, ...
```

Earlier successful attach (same Mac, same OS, same Parallels) on 2026-11-14 was at **location `14110000` behind a USB 2.0 hub**; today the dongle is at **`14200000` directly on HS02** (no hub currently attached). Parallels' binary calls `IOServiceAuthorize` to obtain device-capture authorization before opening; the denial maps to its user-facing `PRL_ERR_NOT_AUTHORIZED_BY_USER`-class error.

### What was tried (all non-destructive)

- Confirmed device is healthy on macOS: `system_profiler`, `ioreg`, kernel log.
- Ejected `disk2` (`diskutil eject`), then re-plugged by the user twice → virtual CD re-enumerates, Parallels result unchanged.
- `prlsrvctl usb set '<system-name>' 'Ubuntu 22.04.2'` → `Autoconnect-Action: guest` persisted; replug did **not** auto-claim the device; manual attempt still denied.
- VM restart (`prlctl stop --kill` / `start`) → `ReconnectOnBoot` attempt, same denial.
- User attempted manual menu **Devices → USB & Bluetooth → HUAWEI Mobile** (logged at 11:22:39, 11:23:25) → same denial.
- User attempted the "Allow accessories to connect" setting / old hub port → result unchanged; no hub is present on the USB tree now and no new attach attempts appear in the Parallels log after 11:23:25.

### Current state of USB autoconnect

```
Device: 'HUAWEI Mobile'
  System name: '14200000|12d1|1446|high|--|Empty'
  Autoconnect-Vm-Name: Ubuntu 22.04.2
  Autoconnect-Action: guest
  Present-On-Host: YES
  Connected-To-Vm: NO
```

### Hypothesis

macOS is refusing Parallels' device capture for this device at this location (`IOServiceAuthorize` path in `prl_vm_app`, error `-591` / `0xfffffdb1`). The same device was captured successfully on this machine on 2026-11-14 at a different location (`14110000`, behind a USB 2.0 hub) with the same Parallels build and macOS version. Possible causes: per-location accessory authorization state, or `IOUSBMassStorageDriver` holding the two mass-storage interfaces so Parallels' legacy open path cannot seize it. Not verified which.

### Suggested remediations (in order)

1. Plug the dongle back through the same USB 2.0 hub / port that was in use on 2026-11-14 (device location `14110000`) — the last known-good configuration.
2. Reboot the Mac, quit Parallels Desktop first, then replug and attach via menu.
3. If the Mac shows "Allow accessory to connect" prompt, approve it while unlocked.
4. Alternative path if passthrough stays broken: talk to the device from macOS via libusb + root (would need user approval; outside the Linux-first design).

## 7. Test matrix — not executed (blocked)

Everything below is what Phase 1 still needs to run inside Ubuntu after `lsusb` shows the switched device.

| # | Check | Command | Result |
|---|---|---|---|
| 1 | Device visible in guest | `lsusb` → `12d1:1446` | NOT EXECUTED |
| 2 | Auto/manual switch | udev triggers `usb_modeswitch`; else `sudo usb_modeswitch -v 12d1 -p 1446 -K` | NOT EXECUTED |
| 3 | Switched PID | `lsusb` → expect `12d1:1001` (or other target) | NOT EXECUTED |
| 4 | Serial ports | `ls /dev/ttyUSB* /dev/ttyACM*` | NOT EXECUTED |
| 5 | Which port answers AT | `picocom` each port, type `AT` → `OK` | NOT EXECUTED |
| 6 | SIM state | `AT+CPIN?` (read-only; no PIN submission) | NOT EXECUTED |
| 7 | IMSI | `AT+CIMI` | NOT EXECUTED |
| 8 | ICCID | `AT+CCID` (fallback `AT+ICCID`) | NOT EXECUTED |
| 9 | Operator | `AT+COPS?` | NOT EXECUTED |
| 10 | Phonebook storage | `AT+CPBS?`, `AT+CPBS="SM"`, `AT+CPBR=?`, `AT+CPBR=1,<n>` | NOT EXECUTED |
| 11 | SMS storage | `AT+CPMS?`, `AT+CPMS="SM"`, `AT+CMGF=1`, `AT+CMGL="ALL"` | NOT EXECUTED |
| 12 | Direct APDU option | `AT+CSIM=…` / `AT+CRSM=…` support probe (SELECT MF `3F00`) | NOT EXECUTED |
| 13 | PC/SC reader? | `pcsc_scan` / `system_profiler SPSmartCards` | No reader seen (macOS side); guest not checked |
| 14 | SIM filesystem EFs (2FE2, 6F07, 6F3A, 6F3C, 6F46, 6F40, 6F7E) | `AT+CRSM` / `AT+CSIM` | NOT EXECUTED |

All planned probes are read-only: no PIN/PUK submission, no writes, no `AT+CMGD`, no `AT+CPBW`, no `AT+CLCK`, no SIM config changes.

## 8. Expected capabilities vs. verified reality

Nothing below is verified. It is the decision framework once the device is reachable.

| Capability | Likely mechanism on a Huawei modem | Confidence / caveat |
|---|---|---|
| ICCID | `AT+CCID` (Huawei-specific) or `AT+CRSM` EF_ICCID `2FE2` | High for AT path; filesystem only if CRSM/CSIM works |
| IMSI | `AT+CIMI` or EF_IMSI `6F07` | High |
| PIN status | `AT+CPIN?` returns `READY`, `SIM PIN`, `SIM PUK`, … | High; only read status, never submit |
| Operator | `AT+COPS?` (+SPN from EF_SPN `6F46`) | High |
| SIM phonebook | `AT+CPBS="SM"`, `AT+CPBR` (SMS/ADN storage index) | Medium-high; storage name and capacity vary |
| SMS | `AT+CPMS="SM"`, `AT+CMGF=0/1`, `AT+CMGL`; parse PDU for UCS2/7-bit/8-bit | Medium-high; PDU path required |
| Direct APDU | `AT+CSIM` (generic APDU) or `AT+CRSM` (restricted READ RECORD/READ BINARY/STATUS) | **Unknown** — depends on firmware; if only CRSM exists, access is limited to the READ commands and transparent/linear EFs |
| PC/SC | requires a CCID reader | Not present — the modem must not be assumed to be a card reader |
| EF filesystem enumeration | `AT+CRSM` STATUS / SELECT + GET RESPONSE; `AT+CSIM` for raw | Low-medium — probably the most limited area |

Key architectural rule for SIMScope: keep the **AT command transport** and the **SIM filesystem transport** separate. A working `AT+CPIN?`/`AT+CIMI` does not imply filesystem access; only successful `AT+CRSM`/`AT+CSIM` responses do.

## 9. Recommended implementation strategy

1. **Unblock passthrough** (section 6). Verify with `lsusb` from the guest until `12d1:1446`/`12d1:1001` appears.
2. **Hardware layer** (replaceable backend interface):
   - `usb_discovery`: scan sysfs/libusb (`lsusb -d 12d1:`), match `12d1:1446`.
   - `usb_modeswitch`: invoke `usb_modeswitch -v 12d1 -p 1446 -K` only if PID still 1446; wait for re-enumeration; re-scan.
   - `serial_discovery`: enumerate `/dev/ttyUSB*` via `/sys/class/tty/*/device` attributes (idVendor/idProduct), never hardcode names.
   - `modem_manager`: probe each candidate port with `AT` + short timeouts; classify AT port vs. diagnostics/PCUI ports; handle echo/CRLF.
3. **Protocol layer**: AT command client with timeouts, line parsing, `+CMS ERROR`/`+CME ERROR` mapping, retry policy; APDU layer only if probe succeeds.
4. **SIM layer**: identification → contacts → SMS → filesystem probe, in increasing risk of unsupported commands; all read-only.
5. **Acquisition layer**: capture every raw response, hash raw bytes with SHA-256, store raw + parsed + manifest + log; mark unavailable vs. empty explicitly.
6. **Fallback consideration**: if CRSM/CSIM are unsupported by this modem, the filesystem module must report `UNSUPPORTED_BY_MODEM` and never fabricate EF data. Do not promise EF access in that case.

## 10. Open questions for hardware phase 2

- Does the device switch to `12d1:1001` on Ubuntu, and which serial ports appear? How many (Huawei typically exposes 3 vendor-specific interfaces: PC UI, AT, modem/diag)?
- Which port answers `AT`, and is there a Chinese/English AT firmware quirk?
- Does firmware accept `AT+CSIM`, `AT+CRSM`, `AT+CCID`? What are the error responses?
- What is the SIM's state (PIN enabled? PUK blocked? ready?) — read-only check only.
- Does the SIM hold contacts/SMS or are they on the phone/network?

---

### Appendix A — Commands used for host-side facts

```bash
system_profiler SPUSBDataType
ioreg -p IOUSB -w0 -l
ioreg -w0 -l -r -c IOUSBHostInterface    # interface descriptors
diskutil list
system_profiler SPSmartCardsDataType
prlsrvctl usb list
prlctl exec "Ubuntu 22.04.2" lsusb
```

### Appendix B — Parallels log excerpts (verbatim, trimmed)

```
12-17 11:04:01.717 F /USB:2177:16885/ [USB] ReconnectOnBoot: Connect Device: 14200000|12d1|1446|high|--|Empty
12-17 11:04:01.717 F /USB:2177:16885/ EjectUsbMedia: 'HUAWEI Mobile':'14200000|12d1|1446|high|--|Empty' is not a media device
12-17 11:04:01.718 F /USB:2177:16885/ [EHC13:12d1:1446] Open host device
12-17 11:04:01.718 F /USB:2177:16885/ [EHC13:12d1:1446] User have not autorized access to USB Device 14200000
12-17 11:04:01.718 F /USB:2177:16885/ [USB] ConnectToBus: result: -591, ...

11-14 20:47:29.499 F /USB:25915:1be5e5/ [EHC12:12d1:1446] Open host device
11-14 20:47:29.668 F /USB:25915:1be5e5/ [EHC12:12d1:1446:00.00c] ep create:  dscr 07:05, attr 00, mps 0040, interval 00; streams_count 0
11-14 20:47:29.669 F /USB:25915:1be534/ [USB] ConnectToBus: result: 0, port: 020c0000, reason: manual, device: 14110000|12d1|1446|high|--|Empty (HUAWEI Mobile #2)
```

### Appendix C — `usb_modeswitch` data for `12d1:1446` (from guest)

```
# Huawei, newer modems, and rebrandings
TargetVendor=0x12d1
TargetProductList="1001,1404,1406,140b,140c,1412,1417,141b,1429,1432,1433,1436,14ac,1506,150c,1511"
HuaweiNewMode=1
```

## Phase 6 — SIM Acquisition Architecture (December 2026)

### Status
- **PcscAtReader implemented**: Software PC/SC emulation using AT+CRSM over USB
- **Test suite**: 81/81 tests passing across all test files
- **Hardware**: Huawei modem not accessible (Parallels USB passthrough blocked); PC/SC hardware not available in current macOS session
- **Architecture**: Unified `SimReader` abstraction with `AtCrsmReader` (Huawei USB) and `PcscAtReader` (software emulation) backends

### PcscAtReader
- **Class**: `simscope/sim/reader.py`
- **Protocol**: Implements `SimReader.read_ef()` using AT+CRSM commands
- **Backend**: Uses existing `AtTransport` infrastructure over Huawei USB modems
- **Purpose**: Software emulation of PC/SC smart card reader — presents same `read_ef()` interface and data output format as a real PC/SC reader, but does not require kernel PC/SC smart card service
- **Status**: Verified structurally; mock transport tests pass (81 tests total)

### Test Files Added
- `tests/test_pcsc_mock.py` — PC/SC mock reader tests with deterministic SIM data
- `tests/test_apdu_transport.py` — AT+CRSM command/response round-trip tests
- `tests/test_atr_parsing.py` — ATR historical byte and parameter parsing tests

### Architecture Summary
Both backends implement the same `SimReader` abstraction:
- `AtCrsmReader` — real Huawei USB modem AT+CRSM interface
- `PcscAtReader` — software emulation using AT+CRSM over USB
- `MockSimReader` — deterministic mock for unit testing
- All implement `read_ef(spec: EFSpec) -> EFCapture` with consistent EF_CATALOG decoding

### Next Steps (when hardware available)
1. Verify real SIM filesystem acquisition through accessible Huawei modem (AT+CRSM)
2. When PC/SC reader hardware available: verify real SIM filesystem acquisition through PC/SC
3. Validate `AtCrsmReader` over USB with actual OK responses
4. Unblock Parallels USB passthrough for full hardware testing
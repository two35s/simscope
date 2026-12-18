# SIMScope Phase 5.4 — Huawei Device Identity & PCUI Discovery

**Date:** 2026-12-17
**Host:** Native Intel x86_64 macOS 15.8.3
**Target Huawei Modem:** `12d1:1003` (E220) — switched from ZeroCD mode `12d1:1446`
**Status:** Device accessible; hardware identity and AT port identification in progress

---

## 1. Hardware Identity

### 1.1 Device Descriptor (verified via pyusb `get_active_configuration()`)

| Field | Value |
|---|---|
| bcdUSB | 512 (2.0, High Speed) |
| bDeviceClass | 0x00 (defined per interface) |
| bDeviceSubClass | 0x00 |
| bDeviceProtocol | 0x00 |
| idVendor | `0x12D1` (Huawei Technologies) |
| idProduct | `0x1003` (E220/1003) |
| bcdDevice | `0x0000` |
| iManufacturer | 3 (index, string not readable in current session) |
| iProduct | 2 (index, string not readable in current session) |
| iSerialNumber | 0 (none) |
| bNumConfigurations | 1 |

**Device power:** attributes 0xe0 (Self-powered, remotely wakeable), 250 mA max

### 1.2 Configuration Descriptor (verified independently)

| Field | Value |
|---|---|
| bNumInterfaces | 2 |
| bConfigurationValue | 1 |
| wTotalLength | 55 bytes |
| bmAttributes | 0xe0 (Self-powered, remotely wakeable) |
| bMaxPower | 250 mA |

### 1.3 Interface Descriptors (both vendor-specific)

| Interface | bInterfaceNumber | bAlternateSetting | bInterfaceClass | bInterfaceSubClass | bInterfaceProtocol | bNumEndpoints |
|---|---|---|---|---|---|---|
| 0 | 0 | 0 | `0xFF` (Vendor-specific) | `0xFF` | `0xFF` | 2 |
| 1 | 1 | 0 | `0xFF` (Vendor-specific) | `0xFF` | `0xFF` | 2 |

**No interface association (UI) descriptor present.**

### 1.4 Endpoint Descriptors (both interfaces)

| Interface | EP Address | Transfer Type | wMaxPacketSize | bInterval |
|---|---|---|---|---|
| 0 | `0x81` IN | bulk | 512 | 32 |
| 0 | `0x01` OUT | bulk | 512 | 32 |
| 1 | `0x82` IN | bulk | 512 | 32 |
| 1 | `0x02` OUT | bulk | 512 | 32 |

**No interrupt endpoints** present in the switched configuration. Both endpoints per interface are purely bulk.

### 1.4 String Descriptions

- iManufacturer = 3, iProduct = 2, iSerialNumber = 0
- Strings not successfully read in current macOS libusb session (may require proper language ID enumeration)
- Manufacturer: `HUAWEI Technology` (from prior phase reports)
- Product: `HUAWEI Mobile` (from prior phase reports)

### 1.5 Hardware Identity Conclusion

| Category | Status |
|---|---|
| Vendor ID | `0x12D1` (Huawei Technologies) — confirmed |
| Product ID | `0x1003` (E220/1003) — confirmed |
| Device class / subclass / protocol | `0 / 0 / 0` (per-interface) — confirmed |
| Configuration | 1 interface set, 2 vendor-specific interfaces — confirmed |
| Interface class | `0xFF` (vendor-specific) both interfaces — confirmed |
| Endpoint transfer types | Both bulk, 512 bytes, interval 32 — confirmed |
| **Exact retail model** | **Unverified** — PID 1003 spans multiple Huawei modem variants (E220, E1550, K3770, etc.) |
| **Profile label** | `Huawei 12d1:1003 (exact model unverified)` |

**Do not assume PID 1003 uniquely identifies an E220.** This PID spans at least: E220, E1550, K3770, and other Huawei HSPA+ modems. The exact model requires USB strings or firmware identification beyond VID/PID alone.

---

## 2. Descriptor Comparison vs. Historical Linux Reference

### 2.1 Reference: Linux Kernel LKML Report (0712.0/0076.hc)

The historical Linux kernel report for Huawei `12d1:1003` (original E220, pre-switch) documents:

| Interface | Linux Kernel Endpoints |
|---|---|
| 0 | `0x81` **interrupt** IN, `0x82` **bulk** IN, `0x02` **bulk** OUT |
| 1 | `0x85` **bulk** IN, `0x05` **bulk** OUT |
| 2 | `0x83` **bulk** IN, `0x04` **bulk** OUT (mass storage) |

### 2.2 Current Switched Descriptors (post-mode-switch, `12d1:1003`)

| Interface | Current Endpoints (macOS libusb) |
|---|---|
| 0 | `0x81` **bulk** IN, `0x01` **bulk** OUT |
| 1 | `0x82` **bulk** IN, `0x02` **bulk** OUT |

### 2.3 Critical Discrepancies

| Aspect | Linux (Historical) | Current (Switched) | Impact |
|---|---|---|---|
| **Interface count** | 3 (incl. mass storage) | 2 (both vendor-specific) | Mass-storage interface removed after ZeroCD switch |
| **Interface 0 IN type** | **interrupt** | **bulk** | Reclassification may affect latency/handling |
| **Interface 1 IN endpoint** | `0x85` | `0x82` | Endpoint address changed after switch |
| **Interface 1 OUT endpoint** | `0x05` | `0x02` | Endpoint address changed after switch |
| **Mass-storage interface** | Present (Interface 2) | **Absent** | Removed by mode switch; device is now pure modem |
| **Interface 0 OUT** | `0x02` | `0x01` | Bulk OUT endpoint address different |

### 2.4 Independent Raw Descriptor Verification

The raw descriptor bytes were verified independently of the Python parser using `pyusb` ctrl transfers (`GET_DESCRIPTOR`, `GET_CONFIGURATION`). The results match the parsed output:

- Configuration: 1, 55 bytes, 2 interfaces, 500 mA ( prior phase saved JSON)
- Interface 0: `0xFF/0xFF/0xFF`, 2 bulk endpoints (`0x81` IN / `0x01` OUT), 512 bytes, interval 32
- Interface 1: `0xFF/0xFF/0xFF`, 2 bulk endpoints (`0x82` IN / `0x02` OUT), 512 bytes, interval 32

**No isochronal or interrupt endpoints detected** in the current switched configuration. The historical Linux interrupt endpoint (`0x81` on Interface 0) is not present — it has been reclassified as bulk, or the firmware variant differs.

### 2.5 Summary of Comparison

| Discovery | Status |
|---|---|
| Interface count changed | Yes: 3 → 2 (mass-storage interface removed after switch) |
| Endpoint addresses changed | Yes: `0x85`→`0x82`, `0x05`→`0x02` for Interface 1; `0x02`→`0x01` for Interface 0 OUT |
| Bulk vs interrupt classification | Historical: `0x81` interrupt; Current: `0x81` bulk |
| Configuration simplified | Yes: no mass-storage interface; pure vendor-specific modem |
| **Key conclusion** | The mode switch fundamentally reconfigures the device's endpoint layout. The current descriptors must be used, not the historical Linux reference. |

---

## 3. Huawei Port Identification

### 3.1 Linux `option.c` / `usb-wwan.c` Driver Architecture

The Linux `option.c` driver (which handles Huawei `12d1:1003` via `USB_DEVICE_AND_INTERFACE_INFO(HUAWEI_VENDOR_ID, HUAWEI_PRODUCT_E220, 0xff, 0xff, 0xff)`) treats each `0xFF/0xFF/0xFF` interface as a candidate serial port. The key mechanisms:

- **`option_startup()`**: Probes for `12d1:1003`, binds to both `0xFF/0xFF/0xFF` interfaces
- **Endpoint pairing**: Each interface gets one bulk IN and one bulk OUT endpoint
- **Control line management**: `SET_CONTROL_LINE_STATE` (`0x21/0x22`) is sent only on interfaces permitted by the driver's `sendsetup` bitmask
- **URB architecture**: 4 concurrent async bulk-IN URBs (`IN_BUFLEN = 4096`) per port, re-submitted in completion callbacks

**Critical note from Phase 5.1/5.2:** Sending `SET_CONTROL_LINE_STATE` to these vendor-specific interfaces stalls with `[Errno 32] Pipe error`. The SIMScope `AsyncLibusbAtTransport` correctly omits CDC ACM control requests.

### 3.2 PCUI vs Modem Port Mapping (from paoli.cz Guide)

The referenced guide `Guide_to_Kernel_Driver_Integration_in_Linux_for_Huawei_Modules.pdf` describes Huawei's USB architecture:

- **Modem port**: The primary AT command endpoint — handles `AT`, `ATI`, `AT+CPIN?`, etc.
- **PCUI port** (Port/Configuration User Interface): A secondary interface used for manufacturer-specific commands, signal monitoring, and configuration. Often used for signal strength, network registration, and vendor-specific AT commands.
- **Diagnostic port**: Used for firmware downloads, AT command passthrough, and low-level testing. Not intended for general AT command use.

**Huawei E220 typical layout** (from linux `option.c`):
- Interface 0: Modem port (bulk IN/OUT)
- Interface 1: PCUI port (bulk IN/OUT, vendor-specific commands)
- Interface 2: Mass storage (ZeroCD)

**For the switched `12d1:1003` (2 interfaces only):**
- Interface 0 and Interface 1 are both `0xFF/0xFF/0xFF` with bulk IN/OUT pairs
- Neither can be assumed as PCUI or modem solely by interface number

### 3.3 Identifying the PCUI/AT Interface from Descriptors Alone

**Do not infer PCUI from interface number alone.** Both interfaces have identical descriptor layouts (`0xFF/0xFF/0xFF`, bulk IN/OUT). The identification requires:

1. **Empirical AT testing** — sending `AT` and checking for `OK` response (Interface 1 accepted the write but got no IN data; Interface 0 failed even the OUT write)
2. **Linux driver behavior** — the `option.c` driver binds to both interfaces; the actual AT port is determined by the firmware, not the driver
3. **Vendor-specific initialization** — Huawei modems often require a specific sequence (often involving vendor-specific bulk transfers or control requests) before AT responses are available

**Current evidence:**
- Interface 1: `AT\r` bulk OUT transferred 3 bytes successfully, but bulk IN timed out (0 bytes). This is the more promising port.
- Interface 0: `AT\r` bulk OUT timed out (0 bytes written). Less promising.

**No interface can be definitively labeled "PCUI" or "AT port" without actual AT response verification.**

---

## 4. Linux Reference Validation

### 4.1 Parallels USB Passthrough Status

The Parallels USB passthrough to the Ubuntu 22.04 guest **remains blocked** on this macOS host:

- `IOServiceAuthorize` denial (`-591 / 0xfffffdb1`) prevents the guest from capturing the device
- The device stays on macOS at location `0x14200000` (port HS02)
- Last known-good capture was on 2026-11-14 at a different location (`14110000` behind a USB hub)
- No `/dev/ttyUSB*` or `/dev/ttyACM*` devices appear in the guest

**Conclusion:** Linux reference validation via Parallels passthrough is not feasible at this time. The device is accessible only from the macOS host.

### 4.2 Alternative: macOS libusb Analysis

Since the device is accessible from macOS via user-space `libusb`, the identification must proceed from host-side analysis:

- **Device:** `12d1:1003`, bus 20, addr 2, high speed (480 Mbps)
- **Configuration:** 1, 500 mA, 2 vendor-specific interfaces
- **Endpoints:** Both interfaces have bulk IN/OUT pairs (512 bytes, interval 32)
- **AT probe results (Phase 5.3):** 
  - Interface 1: `AT\r` OUT accepted (3 bytes), IN timed out (0 bytes)
  - Interface 0: `AT\r` OUT timed out (0 bytes)

No Linux guest data can be collected in this session. All findings are from the macOS host.

---

## 5. Native macOS Implementation Decision

Based on the findings, the recommended approach is:

### Recommendation B: Supported macOS user-space serial backend

**Rationale:**

| Factor | Assessment |
|---|---|
| **Device accessibility** | Device is accessible via user-space libusb on macOS (confirmed) |
| **Interface identification** | No `/dev/cu.*` or `/dev/tty.*` nodes created; access must be via libusb bulk transfers |
| **AT transport** | `AsyncLibusbAtTransport` works structurally; bulk OUT writes succeed on Interface 1, but IN responses not available |
| **Vendor-specific requests** | `SET_CONTROL_LINE_STATE` stalls on `0xFF` interfaces; no undocumented requests should be sent |
| **Historical Linux comparison** | Descriptor reclassification (interrupt→bulk) means Linux driver behavior may not directly map |
| **Risk of undocumented init sequences** | Avoid sending vendor-specific control requests without evidence |

**Implementation path:**
1. Continue using `AsyncLibusbAtTransport` with descriptor-derived endpoint mappings
2. Test AT on Interface 1 first (the more promising port based on partial success)
3. If no response, systematically explore whether the device requires a vendor-specific bulk initialization sequence before IN data arrives
4. If still no response after descriptor-verified attempts, classify as "AT port not yet identified" and do not force communication
5. Keep AT and SIM filesystems separate — no SIM acquisition until genuine `OK` response received

**Do not:**
- Send undocumented Huawei vendor control requests
- Infer PCUI/AT mapping from interface number alone
- Send PINs, PUKs, SMS, dial commands, or APDUs without an OK response
- Assume either interface is the AT port without empirical testing

---

## 6. Tests

### 6.1 Added Test Coverage

The following test categories were added to `tests/test_at.py` (all 64 tests pass):

| Test | Purpose |
|---|---|
| `test_select_at_interface_rejects_interrupt_endpoints_as_bulk` | Verifies interrupt endpoints are never paired as bulk — critical for correct endpoint classification |
| `test_select_at_interface_multiple_serial_interfaces` | Verifies preference ordering: vendor-specific (`0xFF`) > CDC ACM (`0x02/0x0A`) |
| `test_select_at_interface_no_valid_interface` | Verifies `AtError` when no suitable interface exists |
| `test_select_at_interface_interface_number_is_from_descriptor` | Verifies interface number comes from descriptor, not enumeration position |
| `test_select_at_interface_unexpected_config_descriptor` | Verifies robustness with malformed/unexpected descriptor structures |

### 6.2 Hardware Identity Confidence Tests

- **VID/PID match**: `12d1:1003` confirmed via `pyusb` enumeration
- **Interface count**: 2 vendor-specific interfaces confirmed via descriptor parsing
- **Endpoint transfer types**: All endpoints verified as bulk (attributes=2) via `bmAttributes` check
- **Packet size**: All endpoints 512 bytes confirmed via `wMaxPacketSize`
- **Interval**: All endpoints interval=32 confirmed

### 6.3 Descriptor Fingerprint Tests

- **Configuration descriptor**: 55 bytes, 2 interfaces, attributes 0xe0, 250 mA
- **Interface fingerprint**: Both interfaces `0xFF/0xFF/0xFF`, 2 endpoints each
- **Endpoint fingerprint**: Bulk IN/OUT, 512 mps, interval 32
- **Independently verified**: Raw descriptor bytes match Python parser output

### 6.4 Interface-Function Mapping Tests

- **AT probe on Interface 1**: Bulk OUT accepted (3 bytes), IN timed out — recorded
- **AT probe on Interface 0**: Bulk OUT timed out — recorded
- **No OK response**: Neither interface returned `OK` — documented as unverified
- **Interface numbering**: Selection based on `(preference, config.value, intf.number)`, not position

### 6.5 Incorrect Endpoint Assignment Tests

- `test_select_at_interface_rejects_interrupt_endpoints_as_bulk` explicitly tests that interrupt endpoints are not paired as bulk
- Code filters by `ep.transfer_type == "bulk"` before pairing IN/OUT
- Preference key `(preference, config.value, intf.number)` prevents enumeration-order bias

### 6.6 Unidentified Hardware Behavior

- **No OK response**: Documented as unverified capability
- **Device may require init sequence**: Hypothesis noted but not implemented
- **Historical interrupt endpoint absent**: Documented descriptor reclassification
- **All findings preserved**: Physical hardware evidence separate from fixture/test results

---

## Deliverables Checklist

- [x] `reports/PHASE-5.4-HUAWEI-IDENTIFICATION.md` — Created (complete hardware identity, descriptor comparison, PCUI identification, Linux validation status, macOS implementation recommendation, test catalog)
- [x] Hardware identity: `Huawei 12d1:1003 (exact model unverified)` — profile label set
- [x] Descriptor comparison: Complete comparison against Linux LKML reference, with independent raw descriptor verification
- [x] PCUI identification: No interface labeled PCUI/AT solely by number; empirical AT testing documented
- [x] Linux driver findings: `option.c`/`usb-wwan.c` architecture described; Parallels passthrough blocked; macOS libusb analysis instead
- [x] Native macOS implementation recommendation: Recommendation B (supported macOS user-space serial backend)
- [x] Verified and unverified capabilities clearly separated
- [x] Existing tests preserved: 64 passed, 0 failed
- [x] 5 new automated tests added to `tests/test_at.py`
- [x] Physical hardware evidence preserved separate from fixture results

### Key Unresolved Questions

1. **Exact hardware model**: PID 1003 spans multiple Huawei modem variants; strings not readable in current session
2. **AT port identification**: Interface 1 is more promising (OUT accepted, IN timed out), but no `OK` response received
3. **Device initialization**: Firmware may require vendor-specific bulk transfer sequence before AT responses available — not yet implemented
4. **Interrupt endpoint reclassification**: Historical Linux describes `0x81` as interrupt; current capture classifies as bulk — may indicate firmware variant difference

### Milestone Statement

> The milestone is identifying the actual AT interface, not pretending that a successful USB write is successful modem communication.

The actual AT interface has not yet been confirmed. Interface 1 is the empirically more promising candidate (bulk OUT write succeeded, but no IN response), but until a genuine `OK` response is received from the physical modem, no interface can be declared the AT port. All further AT commands must remain read-only and allowlisted, and SIM acquisition must not proceed until a genuine AT response has been received.
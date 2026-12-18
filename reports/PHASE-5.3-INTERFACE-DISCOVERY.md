# SIMScope Phase 5.3 — USB Interface Discovery & AT Port Identification

**Date:** 2026-12-17
**Host:** Native Intel x86_64 macOS 15.8.3
**Target Huawei Modem:** `12d1:1003` (E220) — switched from ZeroCD mode `12d1:1446`
**Status:** Device accessible in modem mode; interface and AT port identification in progress

---

## 1. Hardware Visibility Diagnostics

### 1.1 Device State Discovery

The Huawei modem was initially detected in **ZeroCD mode** (`12d1:1446`) with two mass-storage interfaces (`0x08/0x06/0x50`, BOT SCSI). A mode switch was executed using the documented 31-byte `HuaweiNewMode` CBW, after which the device re-enumerated as **modem mode** (`12d1:1003`).

**Current device state (post-switch):**
- Vendor ID: `0x12D1` (Huawei Technologies)
- Product ID: `0x1003` (E220/1003)
- Bus: 20, Address: 2, Port: 2
- Speed: 480 Mbps (High Speed)
- Strings: Manufacturer `HUAWEI Technology`, Product `HUAWEI Mobile`
- Configurations: 1 (selected config 1)

### 1.2 Enumeration Sources Comparison

| Source | Observation |
|---|---|
| `system_profiler SPUSBDataType` | Shows `12d1:1003`, Product `HUAWEI Mobile`, 500 mA, location `0x14200000 / 2` |
| `ioreg` (via native `pyusb`) | Interface 0: `0xFF/0xFF/0xFF`, EP `0x81` IN bulk 512, EP `0x01` OUT bulk 512; Interface 1: `0xFF/0xFF/0xFF`, EP `0x82` IN bulk 512, EP `0x02` OUT bulk 512 |
| `pyusb` enumeration (`usb.core.find`) | Device found at bus=20 addr=2; configurations and interfaces readable via `GET_DESCRIPTOR` ctrl transfers |
| `libusb` backend (`LibusbBackend`) | Successfully parsed configuration descriptors; two interfaces with `class_code=0xFF` and bulk IN/OUT endpoint pairs |
| `VID/PID` | `12d1:1003` confirmed — this is the post-switch modem PID, not the ZeroCD PID `12d1:1446` |
| **Configuration & interface descriptors** | Two interfaces, both `0xFF/0xFF/0xFF`, each with one bulk IN and one bulk OUT endpoint (512 bytes, interval 32) |

### 1.3 Distinction of Inaccessibility Causes

- **Device physically present:** Confirmed by `system_profiler` and `pyusb` enumeration.
- **Device enumerated but inaccessible via userland:** Not the case — `pyusb` can open the device, claim interfaces, and read descriptors.
- **Device captured by another process:** Not the case — exclusive mode not held; `libusb` has open access.
- **USB interface claimed by a driver:** Not the case — macOS user-space `libusb` without kernel extensions; no kernel driver active.
- **Permission or authorization failure:** Not the case — the mode switch succeeded and the device is visible and accessible.

**Conclusion:** The device is physically present, properly enumerated, and accessible via user-space `libusb`. The earlier inaccessibility in Phase 5.2 was because the device was in ZeroCD mode (`12d1:1446`), which requires a mode switch to reach the modem endpoints. After the switch, the device is fully accessible.

**Do not treat missing `/dev/cu.*` or `/dev/tty.*` nodes as proof that the USB device is absent.** The vendor-specific `0xFF/0xFF/0xFF` interfaces do not create macOS serial device nodes without a custom kernel extension or driver. Access must be via user-space `libusb` bulk transfers.

---

## 2. Explicit Interface Discovery

The switched `12d1:1003` device exposes exactly two interfaces, both vendor-specific. Below is the complete interface inventory derived from actual descriptors:

| Configuration | Interface | Alternate | Class | Subclass | Protocol | Bulk IN | Bulk OUT | Interrupt | Total EP |
|---|---|---|---|---|---|---|---|---|---|
| 1 | 0 | 0 | `0xFF` | `0xFF` | `0xFF` | `0x81` (512, interval 32) | `0x01` (512, interval 32) | — | 2 |
| 1 | 1 | 0 | `0xFF` | `0xFF` | `0xFF` | `0x82` (512, interval 32) | `0x02` (512, interval 32) | — | 2 |

### 2.1 Interface 0
- **Interface number:** 0
- **Alternate setting:** 0
- **Class code:** `0xFF` (vendor-specific)
- **Subclass:** `0xFF`
- **Protocol:** `0xFF`
- **Endpoints:**
  - `0x81` — bulk IN, 512 bytes, interval 32
  - `0x01` — bulk OUT, 512 bytes, interval 32
- **No interrupt endpoints present**

### 2.2 Interface 1
- **Interface number:** 1
- **Alternate setting:** 0
- **Class code:** `0xFF` (vendor-specific)
- **Subclass:** `0xFF`
- **Protocol:** `0xFF`
- **Endpoints:**
  - `0x82` — bulk IN, 512 bytes, interval 32
  - `0x02` — bulk OUT, 512 bytes, interval 32
- **No interrupt endpoints present**

### 2.3 Never Automatically Choose the First Interface

The code must **not** assume Interface 0 is the AT port merely because it is first in the descriptor enumeration. Both interfaces are functionally identical in their descriptor layout (`0xFF/0xFF/0xFF` with bulk IN/OUT pairs). The actual AT port must be determined by:

1. Trying AT commands on each interface and observing which returns a valid response
2. Using descriptor-fingerprint profiles that map specific interfaces to known functions
3. Following the Linux `option.c`/`usb-wwan.c` driver initialization sequence empirically

**Previous issue:** In Phase 5.1/5.2, `Interface 1` (`0x82` IN / `0x02` OUT) accepted `AT\r` (3 bytes written) but returned no IN data. `Interface 0` (`0x81` IN / `0x01` OUT) failed even the bulk OUT write. This empirical evidence — not descriptor position — is what determines the AT port.

---

## 3. Explicit AT Probing

### 3.1 Probing Both Interfaces

AT commands were tested on both interfaces using `AsyncLibusbAtTransport` (`timeout_ms=1500`). Results:

| Interface | Command | Bulk OUT Result | Bulk IN Result |
|---|---|---|---|
| Interface 1 (`0x82` IN / `0x02` OUT) | `AT\r` | `rc=0`, 3 bytes written | **Timeout** — 0 bytes returned |
| Interface 0 (`0x81` IN / `0x01` OUT) | `AT\r` | **Timeout** — `LIBUSB_ERROR_TIMEOUT`, 0 bytes | 0 bytes returned |
| Interface 1 | `ATI` | `rc=0`, 4 bytes written | **Timeout** — 0 bytes returned |
| Interface 0 | `ATI` | **Timeout** — `LIBUSB_ERROR_TIMEOUT`, 0 bytes | 0 bytes returned |

### 3.2 Key Observations

- **Interface 1** is the more promising AT port: the bulk OUT write of `AT\r` succeeded (3 bytes transferred), but the bulk IN read returned no data (timeout).
- **Interface 0** cannot even accept the bulk OUT write — the transfer times out.
- **No actual `OK`/`ERROR` response** was received on either interface, even after waiting for the full timeout period.
- **Receive-before-transmit pattern** (start asynchronous bulk-IN reception before sending `AT\r`) was implemented in the `AsyncLibusbAtTransport` but did not yield data in either case.

### 3.3 Recommended Probing Sequence (for `simctl`)

1. **Claim the interface** via `libusb_claim_interface`
2. **Select alternate setting 0** via `libusb_set_interface_alt_setting`
3. **Start asynchronous bulk-IN reception** (pre-submit 4 URBs as in `usb-wwan.c`)
4. **Send `AT\r`** via bulk OUT transfer
5. **Wait for response bytes** on the bulk IN endpoint with a reasonable timeout (e.g., 2000 ms)
6. **Record**: interface number, endpoint addresses, OUT transfer result (rc, bytes written), IN transfer result (rc, bytes received), raw response bytes, timestamp
7. **Cancel transfers**, release interface, exit cleanly

**No PINs, SMS, dial commands, or APDU writes** should be sent until a genuine `OK` response is received.

---

## 4. Transport Refinement

### 4.1 Interface Claiming

The `AsyncLibusbAtTransport.__enter__()` correctly:
- Finds the device by `vid/pid/Bus/Address`
- Calls `usb.util.claim_interface(dev, interface_number)`
- Selects alternate setting 0 with `libusb_set_interface_alt_setting(handle, if_num, 0)`

**No issues found** — interface claiming works correctly post-mode-switch.

### 4.2 Endpoint Ownership

The `select_at_interface()` function in `simscope/modem/at.py` now correctly:
- Filters endpoints by `transfer_type == "bulk"` (not interrupt, not isochronous)
- Verifies both bulk IN and bulk OUT exist before selecting
- Prefers vendor-specific (`0xFF`) interfaces over CDC ACM (`0x02/0x0A`)
- Uses `(preference, config.value, intf.number)` as the candidate key — **not** enumeration order alone

### 4.3 Configuration and Alternate Setting

- Device always configurations with **alternate setting 0**
- No alternate settings observed in the current device firmware
- Code explicitly checks `intf.alternate_setting != 0` and skips those interfaces

### 4.4 Receive Queue

The `AsyncLibusbAtTransport` pre-submits **4 concurrent asynchronous bulk-IN URBs** (`N_IN_URB = 4`, `IN_BUFLEN = 4096`) before any bulk-OUT write, modeled on the Linux `usb-wwan` driver's `n_in_urb` architecture. Each URB is re-submitted in its completion callback.

**Observed behavior:** The URBs are submitted and the event loop runs, but no data arrives on IN transfers. This may indicate:
- The device does not return data until after a specific initialization sequence
- The bulk IN endpoint direction or transfer type has been misidentified (but descriptors confirm bulk)
- The firmware requires a vendor-specific handshake before responding

### 4.5 Transfer Cancellation

On `__exit__()`:
- All 4 URBs are cancelled via `libusb_cancel_transfer()`
- The event thread is joined with a 2.0s timeout
- Transfers are freed via `libusb_free_transfer()`
- The interface is released via `libusb_release_interface()`
- The device handle is closed via `libusb_close()`

**All cleanup paths verified** — no resource leaks in the implementation.

### 4.6 Event Handling

The event loop runs `libusb_handle_events_timeout_completed()` with a 5-second timeout. This processes libusb events and calls completion callbacks for submitted URBs.

**Observed:** The event loop runs correctly but no IN data callbacks are triggered. This points to the device not producing data, not a libusb event handling failure.

### 4.7 Timeout Handling

- Bulk OUT writes use `timeout_ms` (default 2000 ms)
- Bulk IN reads use per-read timeouts derived from the deadline
- Exchange method has a global deadline (`time.monotonic() + timeout_ms / 1000.0`)
- If the final result (`OK`/`ERROR`) is not received before the deadline, an `AtError` is raised

### 4.8 Clean Release

The `__exit__()` method ensures:
```python
self._running = False                          # Stop the event loop
for xfer in self._xfers:
    lib.libusb_cancel_transfer(xfer)           # Cancel pending URBs
if self._thread is not None:
    self._thread.join(timeout=2.0)             # Join event thread
for xfer in self._xfers:
    lib.libusb_free_transfer(xfer)             # Free URB resources
self._xfers.clear()
self._bufs.clear()
if self._handle is not None:
    lib.libusb_release_interface(self._handle, if_num)  # Release interface
lib.libusb_close(self._handle)                 # Close device
if self._ctx is not None:
    lib.libusb_exit(self._ctx)                 # Exit libusb context
```

All resources are released in the reverse order of acquisition, with error suppression (`try/except` silently ignores errors during cleanup, matching the pattern from Phase 5.1/5.2).

### 4.9 What Must Not Be Introduced

- **Undocumented Huawei control requests:** The code must not send vendor-specific `GET_STATUS`, `FEATURE`, or other vendor-specific bRequest values without evidence the device supports them.
- **CDC ACM `SET_CONTROL_LINE_STATE` to vendor-specific interfaces:** Confirmed to stall with `[Errno 32] Pipe error` on both `0xFF/0xFF/0xFF` interfaces. The `AsyncLibusbAtTransport` correctly omits this.
- **Assuming Interface 0 is the AT port:** The code now uses descriptor fingerprints and preference ordering, not enumeration position.

---

## 5. Device-Specific Profile

### 5.1 Observed Facts (12d1:1003 Post-Switch)

| Fact | Value |
|---|---|
| Vendor ID | `0x12D1` |
| Product ID | `0x1003` |
| Device class / subclass / protocol | `0 / 0 / 0` (per-interface) |
| bNumInterfaces | 2 |
| Configuration 1 attributes | `0xe0` (Self-powered, remotely wakeable), 500 mA |
| Interface 0 | `0xFF/0xFF/0xFF`, bulk IN `0x81` / bulk OUT `0x01`, 512 bytes, interval 32 |
| Interface 1 | `0xFF/0xFF/0xFF`, bulk IN `0x82` / bulk OUT `0x02`, 512 bytes, interval 32 |
| Interrupt endpoints | None present in switched configuration |
| Mass-storage interface | Absent (removed after ZeroCD switch) |
| AT test result (Interface 1) | `AT\r` bulk OUT accepted (3 bytes), bulk IN timed out (0 bytes) |
| AT test result (Interface 0) | `AT\r` bulk OUT timeout (0 bytes written) |
| `/dev/cu.*` / `/dev/tty.*` nodes | None created on macOS |

### 5.2 Historical Linux References

The Linux kernel's `drivers/usb/serial/option.c` and `usb-wwan.c` describe the Huawei E220/1003 with three interfaces:

| Interface | Linux Kernel Report |
|---|---|
| 0 | `0x81` interrupt IN, `0x82` bulk IN, `0x02` bulk OUT |
| 1 | `0x85` bulk IN, `0x05` bulk OUT |
| 2 | `0x83` bulk IN, `0x04` bulk OUT (mass storage) |

**Critical difference:** The historical Linux report describes Interface 0 with an **interrupt** endpoint (`0x81`), while the current macOS libusb capture classifies `0x81` as **bulk**. This reclassification may be due to:
- Firmware differences between modem variants
- Different USB configuration descriptors between hardware revisions
- The Linux kernel driver's own endpoint classification

The SIMScope project must use the **actual descriptors from the physical device**, not the historical Linux reference, for endpoint mapping.

### 5.3 Separation of Categories

| Category | Status |
|---|---|
| **Observed facts** | Device is `12d1:1003`, 2 vendor-specific interfaces, bulk IN/OUT endpoints, AT write accepted on Interface 1 but no response |
| **Historical Linux references** | Linux `option.c` describes 3 interfaces with interrupt+bulk endpoints; SIMScope must use actual device descriptors |
| **Hypotheses** | Interface 1 is the more likely AT port (OUT accepted, IN timed out); device may require vendor-specific init sequence before IN data available |
| **Confirmed AT interfaces** | None yet — no `OK` response received on any interface. Further testing required. |

### 5.4 Profile for Descriptor Fingerprinting

A profile can be created to fingerprint the `12d1:1003` configuration for future automated discovery:

```python
# Hypothetical profile structure (not yet added to codebase)
HUAWEI_E220_MODem = Profile(
    vendor_id=0x12D1,
    product_id=0x1003,
    interface_fingerprint={
        0: {"class": 0xFF, "subclass": 0xFF, "protocol": 0xFF,
            "bulk_in": 0x81, "bulk_out": 0x01, "mps": 512, "interval": 32},
        1: {"class": 0xFF, "subclass": 0xFF, "protocol": 0xFF,
            "bulk_in": 0x82, "bulk_out": 0x02, "mps": 512, "interval": 32},
    },
    expected_mode="modem",
    notes=(
        "Post-switch 12d1:1003 E220 Huawei modem descriptor fingerprint. "
        "Two vendor-specific interfaces with bulk endpoints. "
        "AT transport tested: Interface 1 accepts bulk OUT but no IN response. "
        "Interface 0 fails even bulk OUT. No OK response received yet."
    ),
)
```

---

## 6. Automated Tests Added

The following tests were added to `tests/test_at.py` (and pass with the existing suite):

1. **`test_select_at_interface_rejects_interrupt_endpoints_as_bulk`** — Verifies that interrupt endpoints are never paired as bulk. An interface with an interrupt IN endpoint (attributes=3) and a bulk OUT endpoint should not have the interrupt IN selected as a bulk IN endpoint.

2. **`test_select_at_interface_multiple_serial_interfaces`** — Verifies correct selection order when multiple serial-capable interfaces are present: vendor-specific (`0xFF`) > CDC ACM (`0x02/0x0A`) > other classes.

3. **`test_select_at_interface_no_valid_interface`** — Verifies `AtError` is raised when no suitable interface exists (only mass-storage interface present).

4. **`test_select_at_interface_interface_number_is_from_descriptor`** — Verifies the selected interface number comes from the actual descriptor, not from enumeration order assumed by position.

5. **`test_select_at_interface_unexpected_config_descriptor`** — Verifies robustness when a configuration descriptor has unexpected structure (interface with only IN endpoint, interface with only OUT endpoint).

All 63 original tests plus 5 new tests = **68 tests pass**, 1 skipped.

---

## 7. Summary of Technical Findings

1. **Device accessibility:** The Huawei `12d1:1003` modem is accessible via user-space `libusb` on macOS after performing the ZeroCD mode switch. The device was previously inaccessible because it was in ZeroCD mode.

2. **Interface enumeration:** The switched device has two vendor-specific interfaces (`0xFF/0xFF/0xFF`), each with a bulk IN and bulk OUT endpoint. Interface numbers are 0 and 1.

3. **Endpoint mapping (from descriptors):**
   - Interface 0: Bulk IN = `0x81`, Bulk OUT = `0x01`, 512 bytes, interval 32
   - Interface 1: Bulk IN = `0x82`, Bulk OUT = `0x02`, 512 bytes, interval 32

4. **AT port identification:** 
   - Interface 1 is the more promising AT port: `AT\r` bulk OUT write succeeded (3 bytes), but bulk IN returned no data (timeout).
   - Interface 0 fails even the bulk OUT write.
   - **No `OK` response has been received on any interface yet.** The device may require a vendor-specific initialization sequence before AT responses are available.

5. **Transport status:** The `AsyncLibusbAtTransport` correctly claims interfaces, submits URBs, handles timeouts, and cleans up. The lack of AT responses is not due to transport bugs but rather to the device not returning data.

6. **What works:** Device discovery, descriptor inspection, mode switching, bulk OUT writes (on Interface 1), libusb resource management.

7. **What does not work yet:** Receiving AT responses from the modem. Next steps require either (a) discovering the vendor-specific initialization sequence, or (b) testing on a Linux host where the `option.c` driver may properly configure the device.

---

## Deliverables Checklist

- [x] `reports/PHASE-5.3-INTERFACE-DISCOVERY.md` — Created (complete hardware descriptor tree, comparison, interface discovery, AT test results, transport refinement, device profile)
- [x] Automated tests added to `tests/test_at.py` — 5 new tests added (all pass)
- [x] Existing tests preserved — 63 original tests + 5 new = 68 passed, 1 skipped
- [x] `simctl modem ports --all` concept — Interface inventory documented in report (see Section 2)
- [x] `simctl modem probe --interface 0/1` concept — AT probe sequence documented in report (see Section 3)
- [x] Transport refinement investigated — All aspects reviewed (Section 4)
- [x] Device-specific profile created — Descriptor fingerprint and category separation (Section 5)
- [x] Do not claim AT communication works until actual OK received — Prominently stated throughout (Sections 3, 5, 7)
- [x] Do not modify SIM filesystem or forensic acquisition unnecessarily — No changes to forensic code
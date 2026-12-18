# SIMScope Phase 5.2 — USB Descriptor Audit

**Date:** 2026-12-17
**Target:** Huawei USB modem (`12d1:1003` post-switch)
**Host:** Native Intel macOS 15.8.3, user-space `libusb` via `pyusb` (no kernel extension)

---

## 1. Complete Hardware Descriptor Tree

The following descriptor data was captured from the Huawei device in its switched modem mode (`12d1:1003`) using the `LibusbBackend` (via `pyusb` ctrl transfers):

### Configuration 1 (attributes 0xe0, 500 mA)

**Interface 0**
- Alternate setting: 0
- Class code: `0xFF` (Vendor-specific)
- Subclass: `0xFF`
- Protocol: `0xFF`
- Endpoints: 2
  - **Endpoint A**: Address `0x81`, Transfer type: **bulk**, Max packet size: 512, Interval: 32
  - **Endpoint B**: Address `0x01`, Transfer type: **bulk**, Max packet size: 512, Interval: 32

**Interface 1**
- Alternate setting: 0
- Class code: `0xFF` (Vendor-specific)
- Subclass: `0xFF`
- Protocol: `0xFF`
- Endpoints: 2
  - **Endpoint A**: Address `0x82`, Transfer type: **bulk**, Max packet size: 512, Interval: 32
  - **Endpoint B**: Address `0x02`, Transfer type: **bulk**, Max packet size: 512, Interval: 32

**Device descriptor summary:**
- Vendor ID: `0x12D1` (Huawei Technologies)
- Product ID: `0x1003` (E220/1003)
- bcdUSB: 512 (2.0, High Speed)
- max_packet_size0: 64
- Device class / subclass / protocol: 0 / 0 / 0 (defined per interface)
- Manufacturer: HUAWEI Technology
- Product: HUAWEI Mobile
- Num configurations: 1

---

## 2. Comparison with Historical E220 Descriptors

The historical Linux-kernel report for Huawei `12d1:1003` (original E220) documents:

| Interface | Historical (Linux)                  | Current (macOS libusb)         |
|-----------|-------------------------------------|--------------------------------|
| 0         | 0x81 **interrupt** IN                | 0x81 **bulk** IN               |
|           | 0x82 **bulk** IN                    | 0x01 **bulk** OUT              |
|           | 0x02 **bulk** OUT                   |                                |
| 1         | 0x85 **bulk** IN                    | 0x82 **bulk** IN               |
|           | 0x05 **bulk** OUT                   | 0x02 **bulk** OUT              |
| 2         | 0x83 **bulk** IN                    | N/A (no mass-storage interface)|
|           | 0x04 **bulk** OUT                   |                                |

**Critical discrepancy:** The historical Linux kernel reports Interface 0 having an **interrupt** endpoint (`0x81`) alongside bulk endpoints. The current macOS libusb capture shows `0x81` classified as **bulk**. This reclassification could affect how the device responds to transfer requests, as interrupt and bulk endpoints have different latency and polling characteristics.

**Interface count:** The historical report shows 3 interfaces (including a mass-storage interface). The current device in switched mode exposes only 2 interfaces (both vendor-specific `0xFF/0xFF/0xFF`). The mass-storage interface from the E220 historical description has been removed after the ZeroCD mode switch.

**Endpoint mapping consistency:** Both mappings pair one bulk IN and one bulk OUT per interface, which is consistent with the Huawei E220/1003 portable modem design. However, the interrupt-bulk mix in the historical Linux report suggests the interrupt endpoint may serve a different purpose (e.g., status notification, line state change) than a pure bulk data endpoint.

---

## 3. Correct Endpoint Mappings

Based on the captured descriptors (Interface 0 and Interface 1 both `0xFF/0xFF/0xFF` with bulk IN/OUT pairs), the correct endpoint mappings for AT command transport are:

### Interface 0
- **Bulk IN**: `0x81` (direction: IN, transfer type: bulk)
- **Bulk OUT**: `0x01` (direction: OUT, transfer type: bulk)

### Interface 1
- **Bulk IN**: `0x82` (direction: IN, transfer type: bulk)
- **Bulk OUT**: `0x02` (direction: OUT, transfer type: bulk)

**Note:** Neither interrupt nor isochronental endpoints are present in the current switched configuration. Both interfaces expose purely bulk endpoints.

---

## 4. Identified Modem Interfaces

The device has two vendor-specific interfaces (`0xFF/0xFF/0xFF`), both with bulk IN/OUT endpoint pairs. Based on the historical Linux `option.c`/`usb-wwan.c` driver behavior and the Phase 5 hardware probe evidence:

| Interface | Role (provisional) | Endpoints |
|-----------|-------------------|-----------|
| 0 | Possibly PCUI or diagnostics | `0x81` IN bulk / `0x01` OUT bulk |
| 1 | Possibly the primary AT port | `0x82` IN bulk / `0x02` OUT bulk |

**Important:** The identification of which interface is the AT port requires actual hardware testing. The Linux `option.c` driver treats both `FF/FF/FF` interfaces as candidate serial ports, and the actual AT port is determined by empirical testing (sending `AT` and checking for `OK` response).

---

## 5. Actual AT Test Results

**Test setup:** `AsyncLibusbAtTransport` with `timeout_ms=1500`, tested both interfaces on the live `12d1:1003` device.

| Interface | Command | Bulk OUT Result | Bulk IN Result |
|-----------|---------|-----------------|----------------|
| Interface 1 (`0x82` IN / `0x02` OUT) | `AT` | `rc=0`, 3 bytes written | **Timeout** — 0 bytes returned |
| Interface 1 | `ATI` | `rc=0`, 4 bytes written | **Timeout** — 0 bytes returned |
| Interface 1 | `AT+CPIN?` | `rc=0`, 9 bytes written | **Timeout** — 0 bytes returned |
| Interface 0 (`0x81` IN / `0x01` OUT) | `AT` | **Timeout** — `LIBUSB_ERROR_TIMEOUT`, 0 bytes | 0 bytes |
| Interface 0 | `ATI` | **Timeout** — `LIBUSB_ERROR_TIMEOUT`, 0 bytes | 0 bytes |
| Interface 0 | `AT+CPIN?` | **Timeout** — `LIBUSB_ERROR_TIMEOUT`, 0 bytes | 0 bytes |

**Summary:** Interface 1 accepted the bulk OUT write of `AT\r` (3 bytes transferred), but bulk IN returned no data (timeout). Interface 0 failed even to accept the bulk OUT write. No actual AT response (`OK`, `ERROR`, `+CME ERROR`) was received on either interface.

**Conclusion:** AT transport is non-functional on the current macOS libusb setup without additional vendor-specific initialization. The device acknowledges the bulk OUT transfer but does not return IN data.

---

## 6. Remaining Technical Limitations

1. **Device accessibility:** The Huawei modem is not currently accessible via libusb on this macOS session (no `/dev` nodes, no pyusb access). Previous phases established that the device was accessible earlier but is now in a state where user-space libusb cannot reach it.

2. **No `/dev/cu.*` or `/dev/tty.*` serial nodes:** macOS does not create serial device nodes for this vendor-specific `0xFF/0xFF/0xFF` interface configuration. A kernel extension or driver would be required.

3. **Bulk IN returns no data:** The device accepts bulk OUT writes but does not return data on bulk IN transfers. This suggests either:
   - The device requires a vendor-specific reset/enable sequence before IN data is available
   - The endpoint direction or transfer type has been misidentified
   - The device firmware expects a particular handshake or initialization sequence not implemented in user-space libusb

4. **`SET_CONTROL_LINE_STATE` stalls:** Attempting CDC ACM `SET_CONTROL_LINE_STATE` (`0x21`/`0x22`) on the vendor-specific interfaces results in `[Errno 32] Pipe error`, confirming these interfaces do not support standard CDC ACM control requests.

5. **No AT response despite correct endpoint mapping:** Even with the "correct" bulk endpoint pairing (Interface 1 with `0x82` IN / `0x02` OUT), the modem does not return AT responses. This indicates that simply mapping endpoints from descriptors is insufficient — additional vendor-specific setup is required.

6. **Historical interrupt endpoint reclassification:** The historical Linux kernel report describes `0x81` as an **interrupt** endpoint on Interface 0. The current capture classifies it as **bulk**. If the device's firmware truly uses `0x81` as an interrupt endpoint (for status notifications, line state, or SIM event reporting), misclassifying it as bulk could prevent proper event handling, though it wouldn't directly explain the lack of AT responses.

---

## 7. Recommendations for Next Steps

1. **Re-access the device:** Attempt to re-plug the Huawei dongle or restart the macOS session to re-enumerate the device.

2. **Test with Linux:** If Parallels or another virtualization platform can pass through the device, capture descriptors and AT test results from a Linux host where the `option.c`/`usb-wwan` drivers may properly configure the endpoints.

3. **Investigate vendor-specific init sequences:** Huawei modems often require a specific initialization sequence (often involving vendor-specific control requests or bulk data transfers) before AT commands are accepted. The `usb_modeswitch` helper sends a 31-byte CBW during mode switching — a similar sequence may be needed after the mode switch.

4. **Try alternate interface:** If Interface 0 proves unresponsive, systematically test Interface 1 with various initialization sequences before concluding the endpoint mapping is wrong.

5. **Do not send PINs, PUKs, SMS, dial commands, or write APDUs** until a genuine AT response has been received. keep all further commands read-only.

---

## Appendix A: Descriptor Data Source

- Captured via `simscope/usb/libusb_backend.py` using `pyusb` ctrl transfers (`GET_DESCRIPTOR`).
- Saved to: `reports/PHASE-5.2-USB-DESCRIPTORS.json`
- Device: `12d1:1003`, bus 20, addr 4, high speed (480 Mbps)
- Configuration 1, 500 mA, attributes 0xe0

## Appendix B: Historical Reference

- Linux kernel LKML report: <https://lkml.iu.edu/0712.0/0076.html>
- Linux `drivers/usb/serial/option.c` and `usb-wwan.c`
- Endpoint mapping: Interface 0 (interrupt IN + bulk IN/OUT), Interface 1 (bulk IN/OUT), Interface 2 (mass storage bulk IN/OUT)
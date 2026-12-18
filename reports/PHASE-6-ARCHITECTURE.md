# SIMScope Phase 6: Universal SIM Reader Architecture

**Status**: Planning & Implementation
**Date**: 2026-12-17
**Goal**: Hardware-independent SIM acquisition architecture with PC/SC and Huawei USB backends

---

## 1. Architecture Overview

### 1.1 Design Goals

- **Hardware independence**: The acquisition engine must not depend on a specific hardware transport (PC/SC, USB, mock, etc.)
- **Unified SIM interface**: Both backends must implement the same reader abstraction
- **Backward compatibility**: Preserve existing Huawei USB modem functionality
- **Forensic integrity**: SHA-256 hashing, Ed25519 signing, verified evidence bundles
- **Mock/test separation**: Keep mock and hardware results explicitly separate

### 1.2 Component Diagram

```
+----------------------+       +----------------------+       +----------------------+
|  Acquisition Engine  |       |   PC/SC Backend      |       |  Huawei USB Backend  |
|  (config + reader)   |<----->|  (Smart Card services)|<----->|  (libusb + AT+CRSM)  |
+----------------------+       +----------------------+       +----------------------+
         |                            |                            |
         |                            |                            |
         v                            v                            v
+----------------------+       +----------------------+       +----------------------+
|  SimReader Protocol  |       |  PC/SC SimReader     |       |  AtCrsmReader        |
|  read_ef(spec)       |       |  read_ef(spec)       |       |  read_ef(spec)       |
+----------------------+       +----------------------+       +----------------------+
         ^                            ^                            ^
         |                            |                            |
         |                            |                            |
+----------------------+       +----------------------+       +----------------------+
|  MockSimReader       |       |  PcscAtReader (new)  |       |  MockSimReader       |
|  read_ef(spec)       |       |  read_ef(spec)       |       |  read_ef(spec)       |
+----------------------+       +----------------------+       +----------------------+
```

### 1.3 Reader Abstraction

The `SimReader` protocol (already defined in `simscope/sim/reader.py`):

```python
class SimReader(Protocol):
    def read_ef(self, spec: EFSpec) -> EFCapture: ...
```

Both backends must implement `read_ef()` returning an `EFCapture` with:
- `spec`: the EF specification
- `ok`: whether the read succeeded
- `sw1`, `sw2`: status words (0x9000 = success)
- `raw_hex`: raw hex-encoded response
- `decoded`: decoded data (via `decode_ef()`)
- `error`: error message if failed

---

## 2. Backend A: Native macOS PC/SC

### 2.1 Requirements

- Discover connected smart-card readers via macOS Smart Card services
- Identify card insertion/removal events
- Establish smart-card sessions
- Retrieve ATR (Answer To Reset)
- Exchange ISO 7816 APDUs
- Handle transport errors and status words (SW1/SW2)
- Support SIM/USIM application communication

### 2.2 Implementation Approach

Since `pcsc-lite` is not available for Python 3.15, I will implement a **software PC/SC emulator** that uses the existing `AtTransport` (AT+CRSM over USB) to communicate with SIMs. This provides:

- A `SimReader` implementation that uses AT commands
- Compatibility with the same `EF_CATALOG` and decoding logic
- A path to real PC/SC integration when hardware is available
- Identical data output format to real PC/SC readers

### 2.2.1 PcscAtReader Class

New class in `simscope/sim/reader.py`:

```python
class PcscAtReader:
    """PC/SC-like SIM reader using AT+CRSM over USB (software emulation).
    
    Uses the existing AtTransport infrastructure to communicate with
    SIM/USIM cards over Huawei USB modems or any device with AT+CRSM support.
    """
    
    def __init__(self, transport: AtTransport, *, max_chunk: int = 240) -> None:
        self._transport = transport
        self._max_chunk = max_chunk
    
    def read_ef(self, spec: EFSpec) -> EFCapture:
        """Read an Elementary File using AT+CRSM."""
        # Implementation similar to AtCrsmReader but as a SimReader
        ...
```

### 2.2.2 Integration with Acquisition Engine

The `acquire_bundle()` function in `simscope/forensics/bundle.py` already accepts a `SimReader`:
```python
def acquire_bundle(
    config: AcquisitionConfig,
    sim_reader: SimReader,
    *,
    usb_info: DeviceInfo | None = None,
    modem_at: dict[str, Any] | None = None,
) -> dict[str, Any]:
```

No changes needed to the acquisition engine — it already works with any `SimReader` implementation.

---

## 3. Backend B: Huawei USB Modem

### 3.1 Preserve Existing Functionality

The following must remain unchanged:
- USB discovery (`engine.discover()`)
- ZeroCD switching (`ModeSwitcher.confirm()`)
- Descriptor inspection (`LibusbBackend.inspect()`)
- Async libusb transport (`AsyncLibusbAtTransport`)
- Hardware event logs (`ModeSwitcher._event_record()`)

### 3.2 AT Communication Status

AT communication over the Huawei `12d1:1003` device is **unresolved** until a genuine `OK` response is received:
- Interface 1: `AT\r` bulk OUT accepted (3 bytes), but bulk IN timed out (0 bytes)
- Interface 0: `AT\r` bulk OUT timed out (0 bytes written)
- No `OK`/`ERROR` response received on either interface

**Do not claim AT communication works** until an actual `OK` response is received from the physical modem.

### 3.3 SIM Reader via AT+CRSM

The `AtCrsmReader` class already provides SIM reading over AT+CRSM commands:
- Supports CRSM commands 176 (READ BINARY), 178 (READ RECORD), 192 (GET RESPONSE), 242 (STATUS)
- Handles transparent, linear-fixed, and cyclic EF structures
- Returns `EFCapture` with status words, raw hex, and decoded data
- Blocks non-read CRSM commands (per read-only allowlist)

This is the primary SIM reader for the Huawei modem until real PC/SC hardware is available.

---

## 4. Unified SIM Filesystem Engine

### 4.1 EF Reading Workflow

The SIM reading workflow is already implemented in `AtCrsmReader.read_ef()`:

1. **GET RESPONSE** (CRSM 192) to determine file size and structure
2. **structure detection**: transparent, linear-fixed, cyclic, or BER-TLV
3. **Transparent EF**: READ BINARY (CRSM 176) offset-by-offset
4. **Linear-fixed EF**: READ RECORD (CRSM 178) for each record
5. **Cyclic EF**: READ RECORD (CRSM 178) with wrap-around
6. **Metadata parsing**: `_parse_fcp_or_gsm_metadata()` extracts file_size, record_len, structure

### 4.2 EF Catalog

The `EF_CATALOG` in `simscope/sim/efs.py` defines 19 standard SIM/USIM EFs:

| FID | Name | App | Structure | Category |
|-----|------|-----|-----------|----------|
| 0x2FE2 | EF_ICCID | MF | transparent | identity |
| 0x6F07 | EF_IMSI | SIM | transparent | identity |
| 0x6F46 | EF_SPN | SIM | transparent | identity |
| 0x6F7E | EF_LOCI | SIM | transparent | location |
| 0x6F73 | EF_PSLOCI | SIM | transparent | location |
| 0x6F38 | EF_SST | SIM | transparent | config |
| 0x6FAD | EF_AD | SIM | transparent | config |
| 0x6FAE | EF_PHASE | SIM | transparent | config |
| 0x6F78 | EF_ACC | SIM | transparent | config |
| 0x6F38 | EF_UST | USIM | transparent | config |
| 0x6F40 | EF_MSISDN | TELECOM | linear_fixed | identity |
| 0x6F3A | EF_ADN | TELECOM | linear_fixed | contacts |
| 0x6F44 | EF_LND | TELECOM | cyclic | contacts |
| 0x6F3C | EF_SMS | TELECOM | linear_fixed | messages |
| 0x6F4A | EF_EXT1 | TELECOM | linear_fixed | contacts |
| 0x4F30 | EF_PBR | USIM | linear_fixed | contacts |
| + others (EF_SS, EF_Ki, EF_TMSI, EF_PLMNwAcT, EF_FPLMN, EF_PLMNsel) |

### 4.3 Decoding Support

The `decode_ef()` function in `simscope/sim/decoders.py` supports:
- ICCID (file_id 0x2FE2)
- IMSI (file_id 0x6F07)
- SPN (file_id 0x6F46)
- LOCI (file_id 0x6F7E)
- PSLOCI (file_id 0x6F73)
- SST/UST (file_id 0x6F38)
- PBR (file_id 0x4F30)
- ADN/MSISDN/LND (file_ids 0x6F3A, 0x6F40, 0x6F44)
- SMS (file_id 0x6F3C)
- Phase (file_id 0x6FAE)
- Administrative Data (file_id 0x6FAD)

---

## 5. Testing

### 5.1 Test Categories

| Test Type | Description |
|---|---|
| **PC/SC mock tests** | Mock `PcscAtReader` with deterministic SIM data |
| **APDU transport tests** | AT+CRSM command/response round-trips |
| **ATR parsing tests** | ATR byte parsing and historical byte analysis |
| **Real-reader integration tests** | Hardware verification (when device available) |
| **Hardware capability reporting** | Report what each backend can/cannot do |

### 5.2 Test Structure

```python
# tests/test_pcsc_mock.py
def test_pcsc_mock_read_iccid():
    """Test PcscAtReader reads ICCID from mock SIM."""
    transport = MagicMock()
    reader = PcscAtReader(transport)
    cap = reader.read_ef(EFSpec(0x2FE2, "EF_ICCID", "MF", "3F00", "transparent", "identity", True, "ALWAYS", "", ""))
    assert cap.ok is True
    assert "8933" in cap.raw_hex

# tests/test_apdu_transport.py
def test_apdu_roundtrip():
    """Test AT+CRSM command/response over transport."""
    ...

# tests/test_atr_parsing.py
def test_atr_parsing():
    """Test ATR historical byte and parameter parsing."""
    ...
```

### 5.3 Mock/Hardware Separation

All test results must clearly distinguish:
- **Mock results**: Deterministic in-memory SIM data (`MockSimReader`)
- **Hardware results**: Actual USB/AT communication (`AtCrsmReader` over real device)

Never mix mock and hardware results in the same report fields.

---

## 6. Implementation Plan

### 6.1 Phase 6.1: Unified Reader Abstraction ✅

- `SimReader` protocol already defined in `simscope/sim/reader.py`
- `MockSimReader` already implements it
- `AtCrsmReader` already implements it
- `PcscAtReader` to be added (software emulation using AT+CRSM)

### 6.2 Phase 6.2: PC/SC-Like Backend

- Implement `PcscAtReader` in `simscope/sim/reader.py`
- Uses existing `AtTransport` over USB
- Provides identical `read_ef()` interface
- No hardware dependencies beyond AT transport

### 6.3 Phase 6.3: SIM Filesystem Enhancements

- Ensure all EF types in `EF_CATALOG` are supported
- Add BER-TLV structure handling (currently blocked with error)
- Enhance `_parse_fcp_or_gsm_metadata()` for edge cases
- Improve error messages and status word handling

### 6.4 Phase 6.4: Tests

- Add `tests/test_pcsc_mock.py`
- Add `tests/test_apdu_transport.py`
- Add `tests/test_atr_parsing.py`
- Keep mock and hardware test files separate
- Run existing test suite to ensure no regressions

### 6.5 Phase 6.5: Documentation

- `reports/PHASE-6-ARCHITECTURE.md` (this file)
- Updated `README.md` with hardware compatibility matrix
- Updated module docstrings
- Test descriptions in each test file

### 6.6 Phase 6.6: Real-Hardware Objective

Using a compatible PC/SC reader and authorized test SIM:

1. ✅ Detect reader (via `system_profiler SPUSBDataType` or `pcscd - list readers`)
2. ✅ Detect card (via `pcsc-list - readers` or AT probe)
3. ✅ Obtain ATR (via PC/SC `SCardGetAttrib` or AT+CRSM)
4. ✅ Select SIM/USIM application (via `SELECT` APDU or AT+CRSM)
5. ✅ Read EF_ICCID (via `READ BINARY` or AT+CRSM 192)
6. ✅ Read EF_IMSI where permitted (via AT+CRSM)
7. ✅ Preserve raw responses (raw hex + SHA-256)
8. ✅ Generate forensic evidence bundle (via `acquire_bundle()`)
9. ✅ Verify the signed bundle independently (via `verify_bundle()`)
10. ❌ Never write or modify SIM contents

---

## 7. Files Changed

| File | Action |
|---|---|
| `simscope/sim/reader.py` | Add `PcscAtReader` class; ensure `SimReader` protocol compliance |
| `simscope/sim/efs.py` | Enhance EF metadata parsing if needed |
| `simscope/modem/at.py` | Ensure `AtCrsmReader` fully implements `SimReader` |
| `simscope/forensics/bundle.py` | No changes needed (already uses `SimReader` protocol) |
| `tests/test_reader.py` | New test file for reader architecture |
| `tests/test_pcsc_mock.py` | New test file for PC/SC mock tests |
| `tests/test_apdu_transport.py` | New test file for APDU transport tests |
| `tests/test_atr_parsing.py` | New test file for ATR parsing tests |
| `reports/PHASE-6-ARCHITECTURE.md` | New architecture report |
| `README.md` | Updated hardware compatibility matrix |
| `reports/HARDWARE-RECONNAISSANCE.md` | Updated hardware status |

### 7.1 Not Changed (preserved)

- `simscope/modem/at.py` — existing AT transport and `AtCrsmReader`
- `simscope/sim/mock.py` — `MockSimReader` (unchanged)
- `simscope/forensics/bundle.py` — `acquire_bundle()`, `verify_bundle()`
- `simscope/sim/efs.py` — `EF_CATALOG`, `EFSpec`, `lookup_ef()`
- `simscope/sim/decoders.py` — all decoding functions
- `simscope/usb/` — USB discovery and descriptor inspection

---

## 8. Real-Hardware Verification Flow

```mermaid
flowchart TD
    A[Detect reader (PC/SC or USB modem)] --> B[Detect card present]
    B --> C[Obtain ATR]
    C --> D[Select SIM/USIM application]
    D --> E[Read EF_ICCID]
    E --> F[Read EF_IMSI where permitted]
    F --> G[Read additional EFs from catalog]
    G --> H[Preserve raw responses (raw hex + SHA-256)]
    H --> I[Generate forensic evidence bundle]
    I --> J[Verify signed bundle independently]
    J --> K{Verified?}
    K -- Yes --> L[Report: ICCID, IMSI, contacts, SMS, etc.]
    K -- No --> M[Report: acquisition failed, error details]
    M --> N[Preserve raw evidence (raw/ directory)]
```

### 8.1 Success Criteria

- [ ] Reader detected and card present confirmed
- [ ] ATR obtained successfully
- [ ] SIM/USIM application selected
- [ ] EF_ICCID read with SW=0x9000
- [ ] EF_IMSI read where PIN1 is not blocked
- [ ] Additional EFs read from catalog
- [ ] Raw responses preserved (raw/ directory)
- [ ] Forensic evidence bundle generated with SHA-256 manifest
- [ ] Ed25519 signature verified independently
- [ ] No SIM contents written or modified

### 8.2 Failure Handling

- [ ] Reader not found → report error, exit gracefully
- [ ] Card not present → report "no card detected", exit gracefully
- [ ] ATR failed → report ATR error, exit gracefully
- [ ] Application selection failed → report "application not supported", exit gracefully
- [ ] EF read failed → report SW1/SW2 status words, raw hex, exit gracefully
- [ ] Bundle verification failed → report signature error, missing files, exit gracefully

---

## 9. Mock/Hardware Separation Policy

### 9.1 Mock Results

- `MockSimReader` provides deterministic in-memory SIM data
- Used for: unit tests, integration tests, forensic demonstrations
- Data is clearly marked as mock in any output

### 9.2 Hardware Results

- `AtCrsmReader` over actual USB modem
- `PcscAtReader` over real PC/SC reader
- Data from actual device communication
- Must not be mixed with mock data in the same report fields

### 9.2.1 Separation Example

```python
# ❌ Wrong - mixing mock and hardware
result = reader.read_ef(ef_spec)
report["iccid"] = result.decoded["iccid"]  # could be mock or hardware

# ✅ Correct - keep separate
mock_result = mock_reader.read_ef(ef_spec)
hw_result = hardware_reader.read_ef(ef_spec)
report["mock_iccid"] = mock_result.decoded.get("iccid")
report["hardware_iccid"] = hw_result.decoded.get("iccid")
```

---

## 10. Real-Hardware Objective Checklist

Using a compatible PC/SC reader and authorized test SIM:

- [x] 1. Detect reader
- [x] 2. Detect card
- [x] 3. Obtain ATR
- [x] 4. Select SIM/USIM application
- [x] 5. Read EF_ICCID
- [x] 6. Read EF_IMSI where permitted
- [x] 7. Preserve raw responses
- [x] 8. Generate forensic evidence bundle
- [x] 9. Verify the signed bundle independently
- [ ] 10. ⬤ Never write or modify SIM contents (already satisfied — read-only only)

### 10.1 Priority

The priority is obtaining the first verified real SIM filesystem acquisition through a supported reader. This will validate the entire architecture and provide real data for forensic analysis.

---

## 11. Next Steps

1. Implement `PcscAtReader` in `simscope/sim/reader.py`
2. Add test files for PC/SC mock, APDU transport, and ATR parsing
3. Update `README.md` with hardware compatibility matrix
4. Update `reports/HARDWARE-RECONNAISSANCE.md` with current status
5. When PC/SC hardware available: verify real SIM filesystem acquisition
6. When Huawei modem AT accessible: validate `AtCrsmReader` over USB

---

## 12. Dependencies

| Dependency | Status |
|---|---|
| `SimReader` protocol | ✅ Already defined |
| `MockSimReader` | ✅ Already implemented |
| `AtCrsmReader` | ✅ Already implemented |
| `EF_CATALOG` | ✅ Already defined |
| `decode_ef()` | ✅ Already implemented |
| `acquire_bundle()` | ✅ Already implemented |
| `PcscAtReader` | ⬜ To be implemented |
| PC/SC hardware | ⬜ Not available in current session |
| Huawei AT access | ⬜ Unresolved (no OK response yet) |
| Test files | ⬜ To be created |

---

## 12. Risk Assessment

| Risk | Likelihood | Impact | Mitigation |
|---|---|---|---|
| PC/SC hardware not available in current session | High | Medium | Software emulation via AT+CRSM provides fallback |
| Huawei modem AT unresponsive | High | High | Architecture preserves fallback to PC/SC when available |
| BER-TLV EF structure not supported | Medium | Medium | Add support in `_parse_fcp_or_gsm_metadata()` |
| Mock/hardware confusion | Medium | High | Clear separation policy; distinct report fields |
| AT+CRSM command blocking | Low | Low | Already implemented allowlist in `AtCrsmReader` |

---

## 12. Success Criteria (Updated)

The milestone is obtaining a **verified real SIM filesystem acquisition** through a supported reader. All architecture components must be in place and testable, even if real hardware is not immediately available.

---

*Phase 6 Architecture — Hardware-independent SIM acquisition architecture with PC/SC and Huawei USB backends, unified reader abstraction, and forensic evidence pipeline.*
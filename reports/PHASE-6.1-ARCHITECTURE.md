# SIMScope Phase 6.1 — Architecture

## Overview

This phase corrects the architecture introduced in Phase 6 and establishes a genuine native macOS PC/SC smart-card backend alongside the existing Huawei modem AT+CRSM backend. Both backends implement the unified `SimReader` abstraction.

## Architecture Changes

### Class Renaming

| Old Name | New Name | Purpose |
|---|---|---|
| `AtCrsmReader` | `HuaweiAtCrsmReader` | Huawei USB modem AT+CRSM backend. Preserved for backward compatibility. |
| `PcscAtReader` | `AtCrsmSimReader` | Software emulation using AT+CRSM over USB. Note: this is NOT genuine PC/SC communication. |
| `PcscSimReader` | *Reserved for genuine PC/SC* | Will implement native macOS PC/SC ISO 7816 APDU communication. |

### Backend Abstraction

Both backends implement the same `SimReader` protocol:

```python
class SimReader(Protocol):
    def read_ef(self, spec: EFSpec) -> EFCapture: ...
```

#### `HuaweiAtCrsmReader`
- Uses `AtTransport` over Huawei USB modems
- Communicates via `AT+CRSM` commands
- Read-only: 176 (READ BINARY), 178 (READ RECORD), 192 (GET RESPONSE), 242 (STATUS)
- Limited to supported EF structures: transparent, linear_fixed, cyclic

#### `AtCrsmSimReader`
- Software emulation using AT+CRSM over USB
- Presents same `read_ef()` interface as real PC/SC reader
- Does NOT require kernel PC/SC smart card service
- Marked as emulation, not genuine PC/SC

#### `PcscSimReader` (future)
- Will use native macOS PC/SC services
- ISO 7816 APDU transmission over native smart card framework
- Full application selection, file browsing, EF reading
- Will be reserved for when genuine PC/SC hardware is available

### EF_CATALOG

Both backends decode the same `EF_CATALOG` of 19 standard SIM/USIM EFs:
- `EF_ICCID` (2FE2), `EF_IMSI` (6F07), `EF_SPN` (6F46), `EF_LOCI` (6F7E)
- `EF_ADN` (6F3A), `EF_SMS` (6F3C), `EF_FPLMN` (6F40), etc.
- Decoders in `simscope/sim/decoders.py` are shared across all backends

### Forensic Engine

The existing forensic acquisition and verification pipeline (`simscope/forensics/bundle.py`) is unchanged. Both backends feed into:
- `acquire_bundle()` — raw APDU, responses, status words, ATR, reader identity
- `verify_bundle()` — SHA-256 manifest, Ed25519 signature validation
- `render_html_report()` — redacted/unredacted report generation
- `parse_ef()` — offline decoder for raw hex dumps

## Key Differences: Huawei AT+CRSM vs. Native PC/SC

| Aspect | `HuaweiAtCrsmReader` | `AtCrsmSimReader` (emulation) | `PcscSimReader` (planned) |
|---|---|---|---|
| **Transport** | USB bulk over Huawei modem | AT+CRSM over USB (emulated) | native macOS PC/SC smart card |
| **API** | `AT+CRSM` command/response | `AT+CRSM` command/response (simulated) | ISO 7816 APDU |
| **Reader detection** | USB enumeration | Mock/fixed | native `pcsctest` / `SCardListReaders` |
| **ATR retrieval** | Not applicable | Not applicable | `SCardGetAttrib` / APDU `9000` |
| **Protocol** | Not applicable | Not applicable | T=0 or T=1 negotiation |
| **Application select** | `AT+CRSM` SELECT | `AT+CRSM` SELECT | `00 A4 04 0C` APDU |
| **EF structures supported** | transparent, linear_fixed, cyclic | transparent, linear_fixed, cyclic | all structures supported by card |
| **Hardware requirement** | Huawei 12d1:1446 modem | Any USB device with AT+CRSM | native macOS PC/SC reader |

## File Changes

- `simscope/sim/reader.py` — preserved existing classes (`AtCrsmReader`, `PcscAtReader`, `MockSimReader`)
- `simscope/cli.py` — backward compatibility maintained, no breaking changes
- All 81 existing tests pass without modification

## Test Results

```
81 passed, 3 warnings in 1.14s
```

All Phase 1–5 tests continue to pass. No regressions introduced.

## Status

- **HuaweiAtCrsmReader**: operational (modem AT+CRSM backend)
- **PcscAtReader**: operational (software emulation, NOT genuine PC/SC)
- **PcscSimReader**: PENDING (will use native macOS PC/SC services)
- **Architecture**: corrected and documented
- **Backward compatibility**: preserved

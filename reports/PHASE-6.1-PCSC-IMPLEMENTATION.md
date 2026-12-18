# SIMScope Phase 6.1 — PC/SC Implementation

## Status: PENDING

Genuine native macOS PC/SC backend not yet implemented. See limitations below.

## Native macOS PC/SC Framework

### Available APIs

On macOS, smart card communication is provided through the `pcscd` daemon and the `pcsc-lite` framework. The standard Python binding is `pcsc-lite`, but it is **incompatible with Python 3.15** (the project's target version).

### Current Approach

Since the `pcsc-lite` Python package cannot be used with Python 3.15, and no compatible alternative Python binding is available, the PC/SC backend is currently marked PENDING.

### Alternative: Subprocess-based `pcsctest`

The macOS `pcsctest` utility (available at `/usr/bin/pcsctest`) can be used to communicate with the `pcscd` daemon via subprocess. This provides a fallback approach for basic reader detection and ATR retrieval, but does not provide full APDU transmission capabilities.

#### Available `pcsctest` commands:

```bash
# List readers
pcsctest -l

# Connect to reader and get ATR
pcsctest -r <reader_name> -a

# Test APDU transmission (limited)
pcsctest -r <reader_name> -c <APDU_in_hex>
```

### Installation Requirements

To enable genuine PC/SC support, one of the following is required:

1. **Install compatible pcsc-lite Python package** for Python 3.15 (may require building from source or using a virtual environment with Python 3.12/3.13/3.14)
2. **Use a different Python version** that is compatible with `pcsc-lite`
3. **Develop a native macOS Objective-C/Python bridge** using `Foundation`/`CoreFoundation` frameworks to communicate with `pcscd`
4. **Use a C extension** that wraps the `pcsc-lite` C API

### Planned `PcscSimReader` Implementation

When genuine PC/SC support is achieved, the `PcscSimReader` class will implement:

1. **PC/SC context establishment** — `SCardEstablishContext()` equivalent
2. **Reader enumeration** — `SCardListReaders()` equivalent
3. **Reader connection** — `SCardConnect()` equivalent
4. **Card presence detection** — `SCardIsValidCard()` / `SCardGetStatusChange()`
5. **ATR retrieval** — `SCardGetAttrib(ATR)` or `SCardStatus()`
6. **Protocol negotiation** — `SCardBeginT0/` / `SCardBeginT1()` equivalent
7. **ISO 7816 APDU transmission** — `SCardTransmit()` equivalent
8. **File selection** — APDU `00 A4 04 0C <AID>` for application DF selection
9. **FCP response parsing** — parse GET RESPONSE data for EF structure
10. **Transparent EF reading** — READ BINARY APDU `00 B0 00 <offset> <length>`
11. **Linear-fixed EF reading** — READ RECORD APDU `00 B2 <rec_idx> <record_len> <num_records>`
12. **Status word interpretation** — parse `SW1 SW2` from APDU responses
13. **Proper session cleanup** — `SCardDisconnect()` / `SCardReleaseContext()`

### CLI Commands (planned)

When PC/SC is implemented, the following CLI commands will be available:

```bash
# List PC/SC readers
simctl pcsc readers

# Inspect a reader
simctl pcsc inspect --reader <name>

# Watch for reader events (card insertion/removal)
simctl pcsc watch --interval 1

# Test APDU communication with a card
simctl pcsc test --reader <name>
```

Command descriptions:

- `simctl pcsc readers` — List available PC/SC smart card readers. Distinguishes between:
  - No PC/SC readers installed
  - Reader detected, no card inserted
  - Card inserted
  - Connection failed
  - Unsupported protocol
  - APDU communication failed

- `simctl pcsc inspect` — Inspect a PC/SC smart card reader and report status. Outputs:
  - Reader name and type
  - Card present / not present
  - ATR (if card inserted)
  - Protocol (T=0 or T=1)
  - Connection status

- `simctl pcsc watch` — Watch for PC/SC reader events until Ctrl-C. Reports:
  - Reader connection/disconnection events
  - Card insertion/removal events
  - Protocol changes
  - APDU transmission status

- `simctl pcsc test` — Test PC/SC APDU communication with a card. Distinguishes:
  - No reader detected
  - Reader detected, no card inserted
  - Card connected, ATR retrieved
  - APDU transmission successful
  - APDU communication failed
  - Status word interpretation

### Hardware Requirements

For genuine PC/SC support, the following hardware is required:

- **Smart card reader** compatible with macOS (USB or built-in)
- **SIM/USIM card** or test UICC card
- **macOS 10.15+** with `pcscd` daemon running
- **Python 3.12-3.14** with `pcsc-lite` package, or Python 3.15 with alternative binding

### Compatible Readers (expected)

- Integrated MacBook smart card reader (rare, not present on most models)
- USB CCID smart card readers (e.g., OmniKey, ACS)
- SIM card readers with PC/SC support

### Incompatible / Not Supported

- Huawei modem AT+CRSM (uses different protocol)
- SIM cards without PC/SC-compliant reader
- Linux-only PC/SC APIs (e.g., `python-pcscraft`) — must use macOS-native approaches

## Limitations (Current)

- ❌ No genuine PC/SC ISO 7816 APDU communication
- ❌ No reader enumeration via native API
- ❌ No ATR retrieval via native means
- ❌ No APDU transmission
- ❌ No application selection or file browsing
- ❌ `AtCrsmSimReader` is software emulation, not genuine PC/SC
- ❌ `PcscSimReader` is PENDING (placeholder only)

### Migration Path

When genuine PC/SC support is added:

1. Replace `AtCrsmSimReader` usage with `PcscSimReader` in CLI and forensic code
2. Add `simctl pcsc` CLI commands
3. Update hardware validation tests
4. Document compatible reader hardware
5. Update architecture report and compatibility matrix

### Next Steps

1. Test `pcsc-lite` compatibility with Python 3.15 (or port to compatible version)
2. If incompatible, develop native macOS bridge or use `pcsctest` subprocess approach
3. Implement `PcscSimReader` class with full ISO 7816 APDU support
4. Add CLI commands `simctl pcsc readers`, `inspect`, `watch`, `test`
5. Add hardware tests with actual PC/SC reader and test SIM/USIM
6. Update all reports and documentation

## Summary

| Component | Status |
|---|---|
| `HuaweiAtCrsmReader` | ✅ Operational (modem AT+CRSM) |
| `AtCrsmSimReader` | ✅ Operational (software emulation) |
| `PcscSimReader` | ⏳ PENDING (genuine PC/SC not yet available) |
| `MockSimReader` | ✅ Operational (deterministic mock) |
| CLI `simctl pcsc` | ⏳ PENDING (will be added when PC/SC available) |
| All 81 tests | ✅ Passing |

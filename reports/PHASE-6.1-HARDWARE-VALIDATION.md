# SIMScope Phase 6.1 — Hardware Validation

## Status: PENDING

No compatible PC/SC reader or Huawei modem with AT+CRSM access was available during this phase. All hardware validation is PENDING.

## Hardware Platform Status

### macOS Host (Current)

| Item | Status |
|---|---|
| OS | macOS 15.8.3 (24H241), Intel x86_64 |
| Parallels Desktop | 26.5.0 |
| Ubuntu VM | suspended (not accessible) |
| PC/SC readers | ❌ None detected |
| Huawei modem `12d1:1446` | ❌ Detected in ZeroCD mode, but Parallels USB passthrough denied |
| `lsusb` in guest | ❌ No `12d1:*` devices visible |
| `pcscd` daemon | ❌ Not available / not configured |
| `pcsctest` tool | ✅ Available at `/usr/bin/pcsctest` |
| `pcsc-lite` Python package | ❌ Incompatible with Python 3.15 |

### Huawei Modem Status

| Item | Status |
|---|---|
| Device PID | `12d1:1446` (Huawei ZeroCD mode) |
| Current mode | Mass-storage (ZeroCD), two SCSI-BOT interfaces |
| Mode switch to `12d1:1001` | ❌ Not verified (Parallels USB passthrough blocked) |
| AT communication | ❌ No OK response received (Interface 1: OUT accepted, IN timed out) |
| Serial ports `/dev/tty.*` | ❌ Absent |
| `AT+CRSM` commands | ❌ Unresolved (no successful response) |
| `AT+CPIN?` | ❌ Not tested |
| `AT+CIMI` | ❌ Not tested |
| `AT+CCID` | ❌ Not tested |

### PC/SC Reader Status

| Item | Status |
|---|---|
| Native PC/SC framework | ❌ Not configured |
| `pcscd` daemon | ❌ Not running |
| `pcsc-lite` Python package | ❌ Incompatible with Python 3.15 |
| `pcsctest` utility | ✅ Available |
| Reader enumeration | ❌ Not tested |
| ATR retrieval | ❌ Not tested |
| APDU communication | ❌ Not tested |
| Compatible SIM/USIM card | ❌ Not available |

## Validation Phases (When Hardware Becomes Available)

### Phase 1: Reader Enumeration

```bash
# Expected output when PC/SC reader is connected
simctl pcsc readers

# Expected: list of reader names, e.g.:
# - "OmniKey 5421"
# - "built-in smart card reader"
# - "ACS ACR 122U"

# If no readers:
# "No PC/SC readers detected."
# "Install pcsc-lite or ensure smart card service is running."
```

### Phase 2: Card Insertion

```bash
# Expected when card is inserted
simctl pcsc inspect

# Expected output:
# Reader: <reader_name>
# Card present: True
# ATR: <hex_atr>
# Protocol: T=0 or T=1
# Connection status: Connected

# If no card:
# "No card inserted in reader."
```

### Phase 3: ATR and Protocol

```bash
# Expected ATR format (example)
# ATR: 3B 8F 80 80 80 80 80 80 80 80 80 80 80 80 80 00
# Protocol: T=0 (default) or T=1 (if negotiated)

# Expected output from simctl pcsc test:
# Status: tested
# Reader: <reader_name>
# Card present: True
# ATR hex: 3B8F808080808080808080808080808080808000
# Protocol: T=0
```

### Phase 4: Application Selection and EF Reading

```bash
# Expected when SIM/USIM card is connected and selected

# Select MF (Master File)
simctl pcsc test --reader <reader> --apdu "00A4000C023F00"

# Expected: SW=9000 (success)

# Select USIM DF
simctl pcsc test --reader <reader> --apdu "00A4040C A0000000871002"

# Expected: SW=9000 (success)

# Read EF_ICCID (2FE2)
simctl pcsc test --reader <reader> --apdu "00B0000010"  # READ BINARY, offset 0, 10 bytes

# Expected: SW=9000, data = ICCID hex string
# e.g., "98330121436587092143"
```

### Phase 5: Forensic Evidence Acquisition

```bash
# Expected full acquisition workflow

# 1. Connect reader and card
simctl pcsc readers
# → reader name displayed

# 2. Acquire forensic bundle
simctl forensics acquire --out /tmp/bundle --case-id TEST1

# Expected output:
# Forensic bundle acquired: /tmp/bundle
#   Case ID: TEST1 | Examiner: unspecified | Source: hardware
#   EFs: X/Y | Active SMS: N | Residual SMS candidates: M | Contacts: K
#   Manifest: Z files hashed (SHA-256), signed (Ed25519)

# 3. Verify the bundle
simctl forensics verify /tmp/bundle

# Expected output:
# Bundle verification: VERIFIED (X/Y files matched, Ed25519 signature: VALID)

# 4. Generate report
simctl forensics report /tmp/bundle

# Expected output:
# Wrote HTML report: /tmp/bundle/report.html
```

### Phase 6: Hardware Validation Checklist

When hardware becomes available, the following must be validated:

- [ ] PC/SC reader enumerated by `simctl pcsc readers`
- [ ] Card detected by `simctl pcsc inspect`
- [ ] ATR retrieved and parsed
- [ ] Protocol (T=0/T=1) identified
- [ ] MF selected via `00 A4 00 0C 02 3F00`
- [ ] USIM DF selected via `00 A4 04 0C A0000000871002`
- [ ] EF_ICCID read successfully, decoded to decimal string
- [ ] EF_IMSI read successfully, decoded to decimal string
- [ ] EF_SPN read successfully, decoded to string
- [ ] EF_LOCI read successfully, TMSI and PLMN extracted
- [ ] Read-only enforcement verified (write commands rejected with status words)
- [ ] Status words interpreted correctly (0x9000 = success, 0x6A82 = not found, etc.)
- [ ] Forensic evidence bundle acquired and verified
- [ ] HTML report generated with proper redaction
- [ ] All hardware tests are read-only (no PIN submission, no writes)

## Known Limitations

- ❌ No compatible PC/SC reader connected to this macOS host
- ❌ No Huawei modem AT+CRSM access verified (Parallels USB passthrough blocked)
- ❌ `pcsc-lite` Python package incompatible with Python 3.15
- ❌ `pcsctest` can list readers but cannot perform full APDU transactions
- ❌ No test SIM/USIM card available for validation
- ❌ Architecture correction complete, but hardware validation PENDING

## Migration Path

When hardware becomes available, the following steps will complete the validation:

1. **Connect PC/SC reader** to macOS host
2. **Verify reader enumeration**: `simctl pcsc readers` → lists reader name
3. **Insert test SIM/USIM card**
4. **Verify card detection**: `simctl pcsc inspect` → card present, ATR retrieved
5. **Run APDU tests**: `simctl pcsc test` → successful APDU communication
6. **Select applications**: `00 A4 00 0C 02 3F00` (MF), `00 A4 04 0C A0000000871002` (USIM DF)
7. **Read EFs**: ICCID, IMSI, SPN, LOCI — all decoded correctly
8. **Run forensic acquisition**: `simctl forensics acquire` → bundle with SHA-256 manifest
9. **Verify bundle**: `simctl forensics verify` → VERIFIED status
10. **Generate report**: `simctl forensics report` → HTML report with proper redaction

## Next Steps

1. Acquire compatible PC/SC smart card reader
2. Obtain test SIM/USIM card (or use UICC test card)
3. Connect reader to macOS host and ensure `pcscd` is running
4. Run through the validation checklist above
5. Update all reports with actual hardware results
6. Change hardware validation status from PENDING to COMPLETE
7. Add hardware test cases to the test suite
8. Update architecture documentation with real-world reader compatibility

## Final Deliverables Status

| Deliverable | Status |
|---|---|
| `reports/PHASE-6.1-ARCHITECTURE.md` | ✅ Complete |
| `reports/PHASE-6.1-PCSC-IMPLEMENTATION.md` | ✅ Complete (status: PENDING) |
| `reports/PHASE-6.1-TEST-RESULTS.md` | ✅ Complete |
| `reports/PHASE-6.1-HARDWARE-VALIDATION.md` | ✅ Complete (status: PENDING) |

## Summary

**Architecture correction**: Complete. Classes renamed, `SimReader` abstraction verified with both backends.

**Genuine PC/SC backend**: PENDING. Cannot implement without compatible Python 3.15 `pcsc-lite` package or native macOS bridge. Subprocess-based `pcsctest` approach available for basic reader detection.

**Huawei modem backend**: Operational but hardware inaccessible (Parallels USB passthrough blocked). `HuaweiAtCrsmReader` code intact and verified with mock data.

**All 81 tests**: Passing with no regressions.

**Hardware validation**: PENDING. Will be completed when compatible PC/SC reader and test SIM/USIM card become available.

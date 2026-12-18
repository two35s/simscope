# SIMScope: Independent Forensic Quality Audit

**Date:** 2026-12-17  
**Target:** SIMScope (`simscope` v0.2.0)  
**Scope:** Standards compliance (3GPP TS 27.007, TS 51.011, TS 31.102, ETSI TS 102 221), read-only AT/APDU security, SIM filesystem correctness, residual SMS forensics, cryptographic integrity, privacy/permissions, and test coverage.

---

## 1. Executive Summary

An independent forensic audit of SIMScope identified several standards, security, and forensic-integrity gaps in the initial Phase 3/4 implementation. All critical, high, and medium findings in the software layer have been remediated and verified against standards-based test fixtures. **Physical hardware AT/SIM acquisition remains unverified** because no Huawei USB modem was attached during this audit (`tests/test_libusb_hardware.py` skipped); skipped hardware tests are explicitly excluded from hardware verification claims.

---

## 2. Findings by Severity (Found & Remediated)

| ID | Severity | Area | Finding | Status |
|---|---|---|---|---|
| **AUD-01** | **High** | Security / AT Allowlist | `is_allowed_at_command` used `$` instead of `\Z` (allowing trailing `\n`), did not explicitly reject `;`/`\r`/`\n`/`\x00`, did not bound `P1/P2/P3` (`0..255`), allowed arbitrary `A4` SELECT APDUs and non-Case-2 lengths on `B0/B2/C0/F2`, and did not restrict `CLA` against command chaining (`0x10`). | **Fixed** in `simscope/modem/at.py` |
| **AUD-02** | **High** | Standards / File Identity | `lookup_ef` and `decode_ef` resolved Elementary Files by 16-bit FID alone, causing ambiguity between `EF_SST` (`3F007F20/6F38`, TS 51.011) and `EF_UST` (`3F007FFF/6F38`, TS 31.102). | **Fixed** in `simscope/sim/efs.py` & `decoders.py` |
| **AUD-03** | **High** | Forensic Integrity | Evidence bundles had SHA-256 manifests (`manifest.json`) but lacked asymmetric signatures; an attacker modifying both an artifact and `manifest.json` could pass verification. | **Fixed** (detached Ed25519 `manifest.json.sig` via external keys in `~/.simscope/keys/`) |
| **AUD-04** | **Medium** | Standards / Filesystem | `EF_LND` (`6F44`) was cataloged as `linear_fixed` instead of `cyclic` (TS 51.011 §10.5.5); `AtCrsmReader` did not check FCP structure tags (`0x82`) or reject unsupported `BER-TLV` (`0x39`) files. | **Fixed** in `simscope/sim/efs.py` & `reader.py` |
| **AUD-05** | **Medium** | Deleted SMS Forensics | Free/deleted SMS records with residual bytes were labeled `deleted_recoverable_count` without parser validation or confidence scoring, risking overclaiming guaranteed recovery. | **Fixed** (labeled `residual_sms_candidate` with `confidence` & `parser_validation`) |
| **AUD-06** | **Medium** | Privacy & Storage | `report.html` defaulted to unredacted output (`redact=False`), and bundle directories/files used default umask permissions rather than `0700`/`0600`. | **Fixed** (`redact=True` default, `0700` dirs, `0600` files) |
| **AUD-07** | **Low** | Decoders | Missing `EF_EXT1` (`6F4A`), `EF_PBR` (`4F30`) TLV, GSM-7 UDH multipart SMS (`TP-UDHI`), and SCTS range validation. | **Fixed** in `simscope/sim/decoders.py` |

---

## 3. Standards Compliance (3GPP TS 27.007 / 51.011 / 31.102 / ETSI TS 102 221)

### Confirmed Correctness
- **BCD & Luhn (`EF_ICCID`, `2FE2`)**: Nibble-swapped BCD decoding and Luhn check-digit verification match ETSI TS 102 221.
- **IMSI (`3F007F20 / 6F07`)**: Length byte, parity/first-digit nibble extraction, and MCC/MNC prefix extraction match TS 51.011 §10.3.2.
- **LOCI (`6F7E`) & PSLOCI (`6F73`)**: TMSI/P-TMSI, PLMN (3-byte MCC/MNC with `0xF` filler), LAC, RAC, T3212, and update status match TS 51.011 §10.3.17 / §10.3.33.
- **ADN / MSISDN (`6F3A`, `6F40`)**: 14-byte fixed footer (`bcd_len`, `ton_npi`, 10-byte number, capability/config, `ext1_record`) and `0x80`/`0x81`/`0x82` UCS-2 alpha tags match TS 51.011 Annex B.

### Standards Discrepancies Resolved
- **Application & Path Identity**: `EFSpec` now records `app` (`MF`, `SIM`, `USIM`, `TELECOM`), `path`, `mandatory`, `access_read`, and `standard`. `lookup_ef` refuses to resolve ambiguous FIDs (such as `6F38`) without `path` or `app`.
- **SIM vs USIM Service Tables**: `EF_SST` (`3F007F20/6F38`, 2 bits/service) and `EF_UST` (`3F007FFF/6F38`, 1 bit/service) are decoded separately.
- **Cyclic & BER-TLV Structures**: `EF_LND` (`6F44`) is modeled as `cyclic`. `AtCrsmReader` inspects FCP tag `0x82` / GSM byte 13, rejects `BER-TLV` (`0x39`) as unsupported, and fails on structure mismatch or `file_size % record_len != 0`.

---

## 4. Read-Only Security Audit (`simscope/modem/at.py`)

### Permitted Operations
- **Fixed AT Commands**: `AT`, `ATI`, `AT+CGMI`, `AT+CGMM`, `AT+CGMR`, `AT+CGSN`, `AT+COPS?`, `AT+CREG?`, `AT+CPIN?`, `AT+CIMI`, `AT+CCID`, `AT+CSIM=?`, `AT+CRSM=?`
- **`AT+CRSM` Read-Only**: Only commands `176` (`READ BINARY`), `178` (`READ RECORD`), `192` (`GET RESPONSE`), and `242` (`STATUS`), with `file_id` in `0..65535`, `P1/P2/P3` in `0..255`, optional even-length `pathid` (`<= 20` hex chars), and **no `<data>` field**.
- **`AT+CSIM` Read-Only**:
  - `CLA` restricted to `00` or `80` (no command chaining `0x10`).
  - `B0` (`READ BINARY`), `B2` (`READ RECORD`), `C0` (`GET RESPONSE`), `F2` (`STATUS`) restricted to 5-byte Case 2 APDUs (`len == 10`).
  - `A4` (`SELECT`) restricted to `00A4000C023F00` (MF), `00A4000C027F10` (DF_TELECOM), `00A4000C027F20` (DF_GSM), or 3GPP USIM ADF (`00A4040C<Lc>A0000000871002...`).

### Explicitly Rejected Operations
- Semicolon chaining (`;`), CR/LF/null-byte injection (`\r`, `\n`, `\x00`), trailing parameters, or `<data>` in `AT+CRSM`.
- `AT+CRSM` write/modify commands (`214` UPDATE BINARY, `220` UPDATE RECORD, `212` INCREASE).
- `AT+CSIM` PIN/auth/write commands (`20` VERIFY, `24` CHANGE PIN, `26` DISABLE, `28` ENABLE, `2C` UNBLOCK, `88` INTERNAL AUTHENTICATE, `D6` UPDATE BINARY, `DC` UPDATE RECORD).
- Arbitrary AT write/SMS commands (`AT+CPIN=...`, `AT+CMGS`, `AT+CMGD`, `AT+CLCK`, `AT+CPWD`).

---

## 5. Missing Functionality & Hardware Verification Gaps

- **Physical Hardware Verification**: `tests/test_libusb_hardware.py` was **skipped** (no physical Huawei dongle attached). Live `AT+CRSM` / `AT+CSIM` execution against real SIM/USIM hardware has not yet been executed.
- **Direct CCID APDU Transport**: USB CCID (`class 0x0B`) detection is implemented, but direct CCID bulk APDU transport is not implemented (`direct_apdu.available = False`).
- **BER-TLV Transparent/TLV EFs**: Explicitly rejected as unsupported rather than misparsed.

---

## 6. Test Results Summary

Command: `./.venv/bin/pytest -q`  
Result: **56 passed, 1 skipped** (hardware test skipped; **not** counted as hardware verification).

| Category | Test Files | Outcome |
|---|---|---|
| Unit & Security Allowlist | `tests/test_at.py`, `tests/test_at_allowlist.py`, `tests/test_descriptors.py`, `tests/test_engine.py`, `tests/test_switch.py` | **Passed** |
| Standards-Based Fixtures | `tests/test_sim_decoders.py`, `tests/test_standards_fixtures.py` | **Passed** |
| Reader & Protocol Integration | `tests/test_sim_reader.py` | **Passed** |
| Mock Forensic Acquisition & Ed25519 Verify | `tests/test_forensics.py` | **Passed** |
| Physical Hardware (Read-Only) | `tests/test_libusb_hardware.py` | **Skipped (no device attached)** |

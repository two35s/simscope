# SIMScope

Read-only USB modem and SIM forensic acquisition toolkit. Primary target: native macOS (Intel), user-space libusb, no kernel extension.

## Hardware Compatibility Matrix

| Backend | Status | Notes |
|---|---|---|
| **PC/SC (macOS Smart Card)** | Software emulation | `PcscAtReader` uses AT+CRSM over USB as software emulation; no kernel PC/SC required. Verified: structural compliance with `SimReader` protocol, all EFs readable via mock transport. Hardware not available in current session. |
| **Huawei USB Modem** | Partial (blocked) | Device `12d1:1446` detected on macOS in ZeroCD mode; Parallels USB passthrough denied; mode switch to `12d1:1001` not verified. AT communication unresolved (no OK response); Interface 1 partial (OUT accepted, IN timed out). |

## Capabilities

- **USB Discovery & Inspection**: `simctl usb inspect [--vid 0x12d1] [--json]`, `simctl usb watch [--interval 1]`
- **Huawei ZeroCD Mode Switching**: `simctl usb switch --dry-run` / `--confirm`
- **Read-Only Modem & APDU Probes**: `simctl modem probe [--json]`, `simctl modem apdu-probe [--json]`
- **SIM/USIM Elementary File Acquisition**: `simctl sim read-efs [--vid 0x12d1] [--mock] [--json]`
  - Decodes `EF_ICCID` (with Luhn check), `EF_IMSI`, `EF_MSISDN`, `EF_SPN`, `EF_LOCI`, `EF_PSLOCI`, `EF_ADN`, `EF_LND`, `EF_SMS` (active & deleted residual messages), `EF_PLMNsel`, `EF_PLMNwAcT`, `EF_FPLMN`, `EF_SST`, `EF_AD`, `EF_PHASE`, and `EF_ACC`.
- **Forensic Evidence Bundles, Verification & Reporting**:
  - `simctl forensics acquire --out <dir> [--case-id ...] [--examiner ...] [--unredacted] [--signing-key ...] [--mock]` — acquires raw & parsed artifacts (`0700`/`0600` permissions), chain-of-custody `acquisition.jsonl`, `report.json`, redacted-by-default `report.html`, SHA-256 `manifest.json`, and detached Ed25519 `manifest.json.sig` (keys stored outside the bundle in `~/.simscope/keys/`).
  - `simctl forensics verify <bundle_dir> [--public-key ...] [--json]` — verifies every artifact's SHA-256 hash, completeness, and detached Ed25519 signature against `manifest.json`.
  - `simctl forensics report <bundle_dir> [--out report.html] [--unredacted]` — renders or exports a self-contained HTML forensic report.
  - `simctl forensics parse-ef <ef_name_or_id> <hex_data> [--record-len N]` — offline decoder for raw EF hex dumps.

```bash
./.venv/bin/pytest -q
```

See `reports/SIMSCOPE-FORENSIC-AUDIT.md` for the independent forensic audit, `docs/MACOS-MIGRATION-PLAN.md` for the architecture plan, and `reports/HARDWARE-RECONNAISSANCE.md` for hardware findings.

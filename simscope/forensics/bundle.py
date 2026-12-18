from __future__ import annotations

import hashlib
import html
import json
import os
import shutil
import subprocess
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from functools import lru_cache
from pathlib import Path
from typing import Any

from simscope.sim.efs import EF_CATALOG
from simscope.sim.reader import EFCapture, SimReader, read_ef_catalog
from simscope.usb.models import DeviceInfo

TOOL_NAME = "SIMScope"
TOOL_VERSION = "0.2.0"
DEFAULT_KEY_DIR = Path.home() / ".simscope" / "keys"
_OPENSSL_CANDIDATES = (
    "/usr/local/bin/openssl",
    "/usr/local/opt/openssl@3/bin/openssl",
    "/usr/local/opt/openssl/bin/openssl",
    "/opt/homebrew/bin/openssl",
    "/opt/homebrew/opt/openssl@3/bin/openssl",
)


@lru_cache(maxsize=1)
def _openssl_bin() -> str:
    """Find an OpenSSL binary that supports Ed25519. macOS /usr/bin/openssl is LibreSSL."""
    override = os.environ.get("SIMSCOPE_OPENSSL")
    candidates = [override] if override else []
    candidates.extend([shutil.which("openssl"), *_OPENSSL_CANDIDATES])
    for candidate in candidates:
        if not candidate or not Path(candidate).is_file():
            continue
        try:
            proc = subprocess.run([candidate, "version"], capture_output=True, text=True, timeout=10)
        except OSError:
            continue
        if proc.returncode == 0 and "OpenSSL" in proc.stdout and "LibreSSL" not in proc.stdout:
            return candidate
    raise RuntimeError(
        "no OpenSSL 3+ binary found for Ed25519 signing; install OpenSSL or set SIMSCOPE_OPENSSL"
    )


@dataclass(frozen=True)
class AcquisitionConfig:
    output_dir: Path
    case_id: str = "CASE-UNSPECIFIED"
    examiner: str = "unspecified"
    notes: str = ""
    redact: bool = True
    source_mode: str = "hardware"  # "hardware" | "mock"
    signing_key: Path | None = None
    public_key: Path | None = None


@dataclass(frozen=True)
class VerificationResult:
    verified: bool
    bundle_dir: str
    case_id: str | None
    total_files: int
    passed_files: int
    missing_files: tuple[str, ...]
    mismatched_files: tuple[str, ...]
    unexpected_files: tuple[str, ...]
    signature_present: bool
    signature_verified: bool | None
    signature_error: str | None
    details: tuple[dict[str, Any], ...]


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        while True:
            chunk = fh.read(65536)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _chmod_dir(path: Path) -> None:
    os.chmod(path, 0o700)


def _chmod_file(path: Path) -> None:
    os.chmod(path, 0o600)


def _write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    _chmod_dir(path.parent)
    path.write_text(json.dumps(payload, indent=2, sort_keys=False) + "\n", encoding="utf-8")
    _chmod_file(path)


def ensure_signing_keypair(key_dir: Path = DEFAULT_KEY_DIR) -> tuple[Path, Path]:
    """Ensure an Ed25519 keypair exists outside any evidence bundle with 0700/0600 permissions."""
    key_dir.mkdir(parents=True, exist_ok=True)
    _chmod_dir(key_dir)
    priv = key_dir / "ed25519_private.pem"
    pub = key_dir / "ed25519_public.pem"
    if not priv.is_file():
        subprocess.run(
            [_openssl_bin(), "genpkey", "-algorithm", "Ed25519", "-out", str(priv)],
            check=True,
            capture_output=True,
            text=True,
        )
        _chmod_file(priv)
    if not pub.is_file():
        subprocess.run(
            [_openssl_bin(), "pkey", "-in", str(priv), "-pubout", "-out", str(pub)],
            check=True,
            capture_output=True,
            text=True,
        )
        _chmod_file(pub)
    return priv, pub


def sign_manifest(manifest_path: Path, private_key_path: Path) -> Path:
    """Create a detached Ed25519 signature (manifest.json.sig) over manifest.json."""
    sig_path = manifest_path.with_suffix(".json.sig")
    subprocess.run(
        [
            _openssl_bin(),
            "pkeyutl",
            "-sign",
            "-inkey",
            str(private_key_path),
            "-rawin",
            "-in",
            str(manifest_path),
            "-out",
            str(sig_path),
        ],
        check=True,
        capture_output=True,
        text=True,
    )
    _chmod_file(sig_path)
    return sig_path


def verify_signature(manifest_path: Path, sig_path: Path, public_key_path: Path) -> tuple[bool, str | None]:
    """Verify detached Ed25519 signature against manifest.json."""
    if not sig_path.is_file():
        return False, "manifest.json.sig is missing"
    if not public_key_path.is_file():
        return False, f"public key not found: {public_key_path}"
    proc = subprocess.run(
        [
            _openssl_bin(),
            "pkeyutl",
            "-verify",
            "-pubin",
            "-inkey",
            str(public_key_path),
            "-rawin",
            "-in",
            str(manifest_path),
            "-sigfile",
            str(sig_path),
        ],
        capture_output=True,
        text=True,
    )
    if proc.returncode == 0:
        return True, None
    return False, (proc.stderr or proc.stdout or "signature verification failed").strip()


def _mask_value(value: str | None, keep: int = 4) -> str:
    if not value:
        return ""
    if len(value) <= keep:
        return "*" * len(value)
    return "*" * (len(value) - keep) + value[-keep:]


def _summarize_captures(captures: list[EFCapture]) -> dict[str, Any]:
    by_name: dict[str, dict[str, Any]] = {}
    for cap in captures:
        if cap.ok and cap.decoded is not None:
            by_name[cap.spec.name] = cap.decoded

    iccid_info = by_name.get("EF_ICCID", {})
    imsi_info = by_name.get("EF_IMSI", {})
    spn_info = by_name.get("EF_SPN", {})
    msisdn_recs = [r for r in by_name.get("EF_MSISDN", {}).get("records", []) if r.get("status") == "active"]
    contacts = [r for r in by_name.get("EF_ADN", {}).get("records", []) if r.get("status") == "active"]
    lnd = [r for r in by_name.get("EF_LND", {}).get("records", []) if r.get("status") == "active"]
    sms_all = by_name.get("EF_SMS", {}).get("records", [])
    sms_active = [r for r in sms_all if r.get("classification") == "active"]
    sms_candidates = [r for r in sms_all if r.get("classification") == "residual_sms_candidate"]

    return {
        "identity": {
            "iccid": iccid_info.get("iccid"),
            "iccid_luhn_valid": iccid_info.get("luhn_valid"),
            "imsi": imsi_info.get("imsi"),
            "mcc": imsi_info.get("mcc"),
            "spn": spn_info.get("spn"),
            "msisdn": [r.get("number") for r in msisdn_recs if r.get("number")],
        },
        "location": {
            "cs_loci": by_name.get("EF_LOCI"),
            "ps_loci": by_name.get("EF_PSLOCI"),
        },
        "network": {
            "forbidden_plmns": by_name.get("EF_FPLMN", {}).get("plmns", []),
            "preferred_plmns": by_name.get("EF_PLMNsel", {}).get("plmns", []),
            "preferred_plmns_wact": by_name.get("EF_PLMNwAcT", {}).get("plmns", []),
        },
        "counts": {
            "efs_attempted": len(captures),
            "efs_read_ok": sum(1 for c in captures if c.ok),
            "contacts_active": len(contacts),
            "last_dialled_active": len(lnd),
            "sms_active": len(sms_active),
            "sms_residual_candidates": len(sms_candidates),
        },
        "contacts": contacts,
        "last_dialled": lnd,
        "sms_active": sms_active,
        "sms_residual_candidates": sms_candidates,
    }


def render_html_report(
    report: dict[str, Any],
    manifest: dict[str, Any] | None = None,
    *,
    redact: bool = True,
) -> str:
    esc = html.escape
    meta = report.get("metadata", {})
    summary = report.get("summary", {})
    ident = summary.get("identity", {})
    counts = summary.get("counts", {})
    loc = summary.get("location", {})
    net = summary.get("network", {})
    efs = report.get("elementary_files", [])

    def val(v: Any, sensitive: bool = False) -> str:
        s = "-" if v is None or v == "" else str(v)
        if sensitive and redact and s != "-":
            s = _mask_value(s)
        return esc(s)

    iccid_str = val(ident.get("iccid"), sensitive=True)
    imsi_str = val(ident.get("imsi"), sensitive=True)
    msisdn_list = ident.get("msisdn") or []
    msisdn_str = ", ".join(val(m, sensitive=True) for m in msisdn_list) if msisdn_list else "-"

    sms_rows = []
    for msg in summary.get("sms_active", []) + summary.get("sms_residual_candidates", []):
        if msg.get("classification") == "residual_sms_candidate":
            conf = esc(str(msg.get("confidence", "unknown")))
            badge = f'<span class="badge warn">RESIDUAL SMS CANDIDATE ({conf})</span>'
        else:
            badge = f'<span class="badge ok">{esc(str(msg.get("status", "")))}</span>'
        text_display = "[redacted]" if redact else esc(str(msg.get("text", "")))
        sms_rows.append(
            "<tr>"
            f"<td>{esc(str(msg.get('record', '')))}</td>"
            f"<td>{badge}</td>"
            f"<td>{esc(str(msg.get('direction', '-')))}</td>"
            f"<td>{val(msg.get('peer'), sensitive=True)}</td>"
            f"<td>{esc(str(msg.get('timestamp', '-') or '-'))}</td>"
            f"<td>{text_display}</td>"
            "</tr>"
        )
    if not sms_rows:
        sms_rows.append('<tr><td colspan="6" class="muted">No active SMS or residual SMS candidates.</td></tr>')

    contact_rows = []
    for c in summary.get("contacts", []):
        name_display = val(c.get("name", ""), sensitive=True) if redact else esc(str(c.get("name", "")))
        contact_rows.append(
            f"<tr><td>{esc(str(c.get('record', '')))}</td>"
            f"<td>{name_display}</td>"
            f"<td>{val(c.get('number'), sensitive=True)}</td></tr>"
        )
    if not contact_rows:
        contact_rows.append('<tr><td colspan="3" class="muted">No active contacts.</td></tr>')

    ef_rows = []
    for ef in efs:
        status_cls = "ok" if ef.get("ok") else "err"
        status_lbl = "OK (9000)" if ef.get("ok") else esc(str(ef.get("error") or "FAILED"))
        ef_rows.append(
            "<tr>"
            f"<td><code>{esc(str(ef.get('file_id_hex', '')))}</code></td>"
            f"<td>{esc(str(ef.get('name', '')))}</td>"
            f"<td>{esc(str(ef.get('app', '')))}</td>"
            f"<td>{esc(str(ef.get('category', '')))}</td>"
            f'<td><span class="badge {status_cls}">{status_lbl}</span></td>'
            f"<td><code>{esc(str(ef.get('raw_sha256', '-')[:16]))}...</code></td>"
            "</tr>"
        )

    manifest_rows = []
    if manifest:
        for entry in manifest.get("files", []):
            manifest_rows.append(
                "<tr>"
                f"<td><code>{esc(str(entry.get('path', '')))}</code></td>"
                f"<td>{esc(str(entry.get('bytes', 0)))}</td>"
                f"<td><code>{esc(str(entry.get('sha256', '')))}</code></td>"
                "</tr>"
            )

    cs_loci = loc.get("cs_loci") or {}
    ps_loci = loc.get("ps_loci") or {}
    fplmns = ", ".join(p.get("plmn", "") for p in net.get("forbidden_plmns", [])) or "-"
    redaction_banner = (
        '<span class="badge warn">PRESENTATION REDACTED (raw evidence preserved)</span>'
        if redact
        else '<span class="badge err">UNREDACTED SENSITIVE REPORT</span>'
    )

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>SIMScope Forensic Report — {esc(str(meta.get('case_id', '')))}</title>
<style>
  body {{ font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif; margin: 2rem; color: #1a1f29; background: #f7f9fc; }}
  h1, h2 {{ color: #0f172a; }}
  .meta, .card {{ background: #fff; border: 1px solid #e2e8f0; border-radius: 8px; padding: 1rem 1.25rem; margin-bottom: 1.25rem; }}
  .grid {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(180px, 1fr)); gap: 0.75rem; margin-bottom: 1.25rem; }}
  .stat {{ background: #fff; border: 1px solid #e2e8f0; border-radius: 8px; padding: 0.85rem; }}
  .stat .num {{ font-size: 1.5rem; font-weight: 700; color: #0f172a; }}
  .stat .lbl {{ font-size: 0.8rem; color: #64748b; text-transform: uppercase; }}
  table {{ width: 100%; border-collapse: collapse; font-size: 0.9rem; }}
  th, td {{ text-align: left; padding: 0.5rem 0.6rem; border-bottom: 1px solid #e2e8f0; vertical-align: top; }}
  th {{ background: #f1f5f9; font-weight: 600; }}
  code {{ font-family: ui-monospace, SFMono-Regular, Menlo, monospace; font-size: 0.82rem; }}
  .badge {{ display: inline-block; padding: 0.15rem 0.45rem; border-radius: 4px; font-size: 0.75rem; font-weight: 600; }}
  .badge.ok {{ background: #dcfce7; color: #166534; }}
  .badge.warn {{ background: #fef3c7; color: #92400e; }}
  .badge.err {{ background: #fee2e2; color: #991b1b; }}
  .muted {{ color: #64748b; font-style: italic; }}
</style>
</head>
<body>
  <h1>SIMScope Read-Only Forensic Report</h1>
  <div class="meta">
    <strong>Case ID:</strong> {esc(str(meta.get('case_id', '')))} &nbsp;|&nbsp;
    <strong>Examiner:</strong> {esc(str(meta.get('examiner', '')))} &nbsp;|&nbsp;
    <strong>Acquired (UTC):</strong> {esc(str(meta.get('acquired_at_utc', '')))} &nbsp;|&nbsp;
    <strong>Source:</strong> {esc(str(meta.get('source_mode', '')))} &nbsp;|&nbsp;
    <strong>Tool:</strong> {esc(str(meta.get('tool', '')))} {esc(str(meta.get('tool_version', '')))} &nbsp;|&nbsp;
    {redaction_banner}
    {f"<br><strong>Notes:</strong> {esc(str(meta.get('notes')))}" if meta.get('notes') else ""}
  </div>

  <div class="grid">
    <div class="stat"><div class="num">{counts.get('efs_read_ok', 0)}/{counts.get('efs_attempted', 0)}</div><div class="lbl">EFs Acquired</div></div>
    <div class="stat"><div class="num">{counts.get('sms_active', 0)}</div><div class="lbl">Active SMS</div></div>
    <div class="stat"><div class="num">{counts.get('sms_residual_candidates', 0)}</div><div class="lbl">Residual SMS Candidates</div></div>
    <div class="stat"><div class="num">{counts.get('contacts_active', 0)}</div><div class="lbl">Contacts (ADN)</div></div>
  </div>

  <div class="card">
    <h2>Subscriber &amp; SIM Identity</h2>
    <table>
      <tr><th>ICCID</th><td><code>{iccid_str}</code> (Luhn valid: {esc(str(ident.get('iccid_luhn_valid')))})</td></tr>
      <tr><th>IMSI</th><td><code>{imsi_str}</code> (MCC: {esc(str(ident.get('mcc') or '-'))})</td></tr>
      <tr><th>Service Provider (SPN)</th><td>{esc(str(ident.get('spn') or '-'))}</td></tr>
      <tr><th>MSISDN</th><td>{msisdn_str}</td></tr>
    </table>
  </div>

  <div class="card">
    <h2>Location &amp; Network Artifacts</h2>
    <table>
      <tr><th>CS Location (EF_LOCI)</th><td>TMSI={val(cs_loci.get('tmsi'), sensitive=True)}, PLMN={val((cs_loci.get('plmn') or {}).get('plmn', '-'), sensitive=True)}, LAC={val(cs_loci.get('lac') or '-', sensitive=True)}, Status={esc(str(cs_loci.get('location_update_status') or '-'))}</td></tr>
      <tr><th>PS Location (EF_PSLOCI)</th><td>P-TMSI={val(ps_loci.get('p_tmsi'), sensitive=True)}, PLMN={val((ps_loci.get('plmn') or {}).get('plmn', '-'), sensitive=True)}, LAC={val(ps_loci.get('lac') or '-', sensitive=True)}, RAC={val(ps_loci.get('rac') or '-', sensitive=True)}</td></tr>
      <tr><th>Forbidden PLMNs (EF_FPLMN)</th><td>{val(fplmns, sensitive=True)}</td></tr>
    </table>
  </div>

  <div class="card">
    <h2>SMS Messages (Active &amp; Residual Candidates)</h2>
    <table>
      <thead><tr><th>Slot</th><th>Status</th><th>Dir</th><th>Peer</th><th>Timestamp</th><th>Text</th></tr></thead>
      <tbody>{''.join(sms_rows)}</tbody>
    </table>
  </div>

  <div class="card">
    <h2>Contacts (EF_ADN)</h2>
    <table>
      <thead><tr><th>Slot</th><th>Name</th><th>Number</th></tr></thead>
      <tbody>{''.join(contact_rows)}</tbody>
    </table>
  </div>

  <div class="card">
    <h2>Elementary File Inventory</h2>
    <table>
      <thead><tr><th>FID</th><th>Name</th><th>App</th><th>Category</th><th>Read Status</th><th>Raw SHA-256</th></tr></thead>
      <tbody>{''.join(ef_rows)}</tbody>
    </table>
  </div>

  {f'''<div class="card">
    <h2>Evidence Manifest (SHA-256)</h2>
    <table>
      <thead><tr><th>Artifact Path</th><th>Bytes</th><th>SHA-256</th></tr></thead>
      <tbody>{''.join(manifest_rows)}</tbody>
    </table>
  </div>''' if manifest_rows else ''}
</body>
</html>
"""


def acquire_bundle(
    config: AcquisitionConfig,
    sim_reader: SimReader,
    *,
    usb_info: DeviceInfo | None = None,
    modem_at: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Perform a read-only forensic acquisition and write a signed, SHA-256-verified evidence bundle."""
    out_dir = config.output_dir
    out_dir.mkdir(parents=True, exist_ok=True)
    _chmod_dir(out_dir)
    raw_dir = out_dir / "raw"
    parsed_dir = out_dir / "parsed"
    raw_dir.mkdir(exist_ok=True)
    parsed_dir.mkdir(exist_ok=True)
    _chmod_dir(raw_dir)
    _chmod_dir(parsed_dir)

    timeline: list[dict[str, Any]] = []

    def log_step(step: str, detail: dict[str, Any] | None = None) -> None:
        timeline.append({"timestamp_utc": _utc_now(), "step": step, "detail": detail or {}})

    acquired_at = _utc_now()
    log_step("acquisition_started", {"case_id": config.case_id, "source_mode": config.source_mode})

    if usb_info is not None:
        _write_json(raw_dir / "usb_device.json", asdict(usb_info))
        log_step("usb_descriptors_captured", {"vid": f"0x{usb_info.descriptor.vendor_id:04x}", "pid": f"0x{usb_info.descriptor.product_id:04x}"})

    if modem_at is not None:
        _write_json(raw_dir / "modem_at.json", modem_at)
        log_step("modem_at_captured", {"commands": len(modem_at.get("commands", []))})

    captures = read_ef_catalog(sim_reader, EF_CATALOG)
    ef_entries: list[dict[str, Any]] = []
    for cap in captures:
        raw_payload = {
            "file_id": cap.spec.file_id_hex,
            "name": cap.spec.name,
            "app": cap.spec.app,
            "path": cap.spec.path,
            "structure": cap.spec.structure,
            "ok": cap.ok,
            "sw1": f"0x{cap.sw1:02X}" if cap.sw1 is not None else None,
            "sw2": f"0x{cap.sw2:02X}" if cap.sw2 is not None else None,
            "raw_hex": cap.raw_hex,
            "raw_records_hex": list(cap.raw_records_hex),
            "error": cap.error,
        }
        ef_raw_path = raw_dir / f"{cap.spec.app}_{cap.spec.name}_{cap.spec.file_id_hex}.json"
        _write_json(ef_raw_path, raw_payload)
        raw_bytes = bytes.fromhex(cap.raw_hex) if cap.raw_hex else b""
        ef_entries.append(
            {
                "file_id_hex": cap.spec.file_id_hex,
                "name": cap.spec.name,
                "app": cap.spec.app,
                "path": cap.spec.path,
                "category": cap.spec.category,
                "structure": cap.spec.structure,
                "ok": cap.ok,
                "error": cap.error,
                "raw_sha256": sha256_bytes(raw_bytes),
                "raw_bytes": len(raw_bytes),
                "decoded": cap.decoded,
            }
        )
        log_step("ef_read", {"ef": cap.spec.name, "app": cap.spec.app, "fid": cap.spec.file_id_hex, "ok": cap.ok})

    summary = _summarize_captures(captures)
    _write_json(parsed_dir / "ef_decoded.json", {"summary": summary, "elementary_files": ef_entries})

    report: dict[str, Any] = {
        "metadata": {
            "tool": TOOL_NAME,
            "tool_version": TOOL_VERSION,
            "case_id": config.case_id,
            "examiner": config.examiner,
            "notes": config.notes,
            "source_mode": config.source_mode,
            "acquired_at_utc": acquired_at,
            "read_only_enforced": True,
        },
        "usb_device": asdict(usb_info) if usb_info is not None else None,
        "modem_at": modem_at,
        "summary": summary,
        "elementary_files": ef_entries,
    }
    _write_json(out_dir / "report.json", report)
    log_step("acquisition_completed", summary["counts"])

    log_path = out_dir / "acquisition.jsonl"
    log_lines = [json.dumps(item) for item in timeline]
    log_path.write_text("\n".join(log_lines) + "\n", encoding="utf-8")
    _chmod_file(log_path)

    html_path = out_dir / "report.html"
    prelim_files = sorted(
        p for p in out_dir.rglob("*") if p.is_file() and p.name not in ("manifest.json", "manifest.json.sig", "report.html")
    )
    prelim_manifest = {
        "files": [
            {
                "path": str(p.relative_to(out_dir)),
                "bytes": p.stat().st_size,
                "sha256": sha256_file(p),
            }
            for p in prelim_files
        ]
    }
    html_path.write_text(render_html_report(report, prelim_manifest, redact=config.redact), encoding="utf-8")
    _chmod_file(html_path)

    all_files = sorted(
        p for p in out_dir.rglob("*") if p.is_file() and p.name not in ("manifest.json", "manifest.json.sig")
    )
    manifest = {
        "schema_version": 2,
        "tool": TOOL_NAME,
        "tool_version": TOOL_VERSION,
        "case_id": config.case_id,
        "examiner": config.examiner,
        "acquired_at_utc": acquired_at,
        "signature_algorithm": "Ed25519",
        "files": [
            {
                "path": str(p.relative_to(out_dir)),
                "bytes": p.stat().st_size,
                "sha256": sha256_file(p),
            }
            for p in all_files
        ],
    }
    manifest_path = out_dir / "manifest.json"
    _write_json(manifest_path, manifest)

    priv_key = config.signing_key
    pub_key = config.public_key
    if priv_key is None:
        priv_key, default_pub = ensure_signing_keypair()
        if pub_key is None:
            pub_key = default_pub
    sig_path = sign_manifest(manifest_path, priv_key)

    return {
        "bundle_dir": str(out_dir),
        "manifest": manifest,
        "signature_path": str(sig_path),
        "public_key_path": str(pub_key) if pub_key else None,
        "report": report,
    }


def verify_bundle(bundle_dir: Path, *, public_key_path: Path | None = None) -> VerificationResult:
    """Verify artifact SHA-256 hashes, completeness, and detached Ed25519 signature."""
    manifest_path = bundle_dir / "manifest.json"
    sig_path = bundle_dir / "manifest.json.sig"
    if not manifest_path.is_file():
        return VerificationResult(
            verified=False,
            bundle_dir=str(bundle_dir),
            case_id=None,
            total_files=0,
            passed_files=0,
            missing_files=("manifest.json",),
            mismatched_files=(),
            unexpected_files=(),
            signature_present=sig_path.is_file(),
            signature_verified=False,
            signature_error="manifest.json is missing",
            details=(),
        )
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    entries = manifest.get("files", [])
    expected_paths: set[str] = set()
    missing: list[str] = []
    mismatched: list[str] = []
    details: list[dict[str, Any]] = []
    passed = 0

    for entry in entries:
        rel = entry["path"]
        expected_paths.add(rel)
        target = bundle_dir / rel
        if not target.is_file():
            missing.append(rel)
            details.append({"path": rel, "status": "missing"})
            continue
        actual_size = target.stat().st_size
        actual_hash = sha256_file(target)
        if actual_size != entry["bytes"] or actual_hash != entry["sha256"]:
            mismatched.append(rel)
            details.append(
                {
                    "path": rel,
                    "status": "mismatch",
                    "expected_sha256": entry["sha256"],
                    "actual_sha256": actual_hash,
                    "expected_bytes": entry["bytes"],
                    "actual_bytes": actual_size,
                }
            )
        else:
            passed += 1
            details.append({"path": rel, "status": "ok", "sha256": actual_hash, "bytes": actual_size})

    actual_files = {
        str(p.relative_to(bundle_dir))
        for p in bundle_dir.rglob("*")
        if p.is_file() and p.name not in ("manifest.json", "manifest.json.sig")
    }
    unexpected = sorted(actual_files - expected_paths)

    sig_present = sig_path.is_file()
    pub = public_key_path or (DEFAULT_KEY_DIR / "ed25519_public.pem")
    sig_verified: bool | None = None
    sig_error: str | None = None
    if sig_present or public_key_path is not None:
        sig_verified, sig_error = verify_signature(manifest_path, sig_path, pub)
    else:
        sig_verified = False
        sig_error = "manifest.json.sig is missing"

    verified = (
        not missing
        and not mismatched
        and not unexpected
        and len(entries) > 0
        and sig_verified is True
    )

    return VerificationResult(
        verified=verified,
        bundle_dir=str(bundle_dir),
        case_id=manifest.get("case_id"),
        total_files=len(entries),
        passed_files=passed,
        missing_files=tuple(missing),
        mismatched_files=tuple(mismatched),
        unexpected_files=tuple(unexpected),
        signature_present=sig_present,
        signature_verified=sig_verified,
        signature_error=sig_error,
        details=tuple(details),
    )

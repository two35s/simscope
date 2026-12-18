import json
import stat
from pathlib import Path

from typer.testing import CliRunner

from simscope.cli import app
from simscope.forensics import (
    AcquisitionConfig,
    acquire_bundle,
    ensure_signing_keypair,
    render_html_report,
    verify_bundle,
)
from simscope.sim import MockSimReader


def test_acquire_sign_verify_and_permissions(tmp_path: Path):
    key_dir = tmp_path / "keys"
    priv, pub = ensure_signing_keypair(key_dir)
    assert (key_dir.stat().st_mode & 0o777) == 0o700
    assert (priv.stat().st_mode & 0o777) == 0o600

    bundle_dir = tmp_path / "evidence"
    cfg = AcquisitionConfig(
        output_dir=bundle_dir,
        case_id="CASE-2026-99",
        examiner="Analyst A",
        notes="Unit test acquisition",
        source_mode="mock",
        signing_key=priv,
        public_key=pub,
    )
    result = acquire_bundle(cfg, MockSimReader())
    assert (bundle_dir / "manifest.json").is_file()
    assert (bundle_dir / "manifest.json.sig").is_file()
    assert (bundle_dir / "report.json").is_file()
    assert (bundle_dir / "report.html").is_file()
    assert (bundle_dir / "acquisition.jsonl").is_file()

    # Permissions check: 0700 dirs, 0600 files
    assert (bundle_dir.stat().st_mode & 0o777) == 0o700
    assert ((bundle_dir / "raw").stat().st_mode & 0o777) == 0o700
    assert ((bundle_dir / "manifest.json").stat().st_mode & 0o777) == 0o600
    assert ((bundle_dir / "manifest.json.sig").stat().st_mode & 0o777) == 0o600
    assert stat.S_IMODE((bundle_dir / "report.json").stat().st_mode) == 0o600

    # Ensure acquisition.jsonl does not leak raw IMSI/ICCID/SMS
    acq_log = (bundle_dir / "acquisition.jsonl").read_text(encoding="utf-8")
    assert "310150123456789" not in acq_log
    assert "89331012345678901234" not in acq_log
    assert "Meet at 9" not in acq_log

    counts = result["report"]["summary"]["counts"]
    assert counts["sms_active"] == 1
    assert counts["sms_residual_candidates"] == 1
    assert counts["contacts_active"] == 2

    ver = verify_bundle(bundle_dir, public_key_path=pub)
    assert ver.verified is True
    assert ver.signature_verified is True
    assert ver.passed_files == ver.total_files


def test_verify_detects_tampering_signature_and_missing_files(tmp_path: Path):
    priv, pub = ensure_signing_keypair(tmp_path / "keys")
    bundle_dir = tmp_path / "evidence"
    acquire_bundle(
        AcquisitionConfig(output_dir=bundle_dir, case_id="CASE-TAMPER", source_mode="mock", signing_key=priv, public_key=pub),
        MockSimReader(),
    )

    # 1. Tamper with a raw EF file -> SHA-256 mismatch
    target = bundle_dir / "raw" / "MF_EF_ICCID_2FE2.json"
    orig_raw = target.read_text(encoding="utf-8")
    target.write_text(orig_raw + " ", encoding="utf-8")
    ver1 = verify_bundle(bundle_dir, public_key_path=pub)
    assert ver1.verified is False
    assert "raw/MF_EF_ICCID_2FE2.json" in ver1.mismatched_files
    target.write_text(orig_raw, encoding="utf-8")

    # 2. Tamper with a decoded file -> SHA-256 mismatch
    decoded_path = bundle_dir / "parsed" / "ef_decoded.json"
    orig_decoded = decoded_path.read_text(encoding="utf-8")
    decoded_path.write_text(orig_decoded.replace("SIMScope Tel", "Forged Tel"), encoding="utf-8")
    ver_dec = verify_bundle(bundle_dir, public_key_path=pub)
    assert ver_dec.verified is False
    assert "parsed/ef_decoded.json" in ver_dec.mismatched_files
    decoded_path.write_text(orig_decoded, encoding="utf-8")

    # 3. Missing file
    target.unlink()
    ver_miss = verify_bundle(bundle_dir, public_key_path=pub)
    assert ver_miss.verified is False
    assert "raw/MF_EF_ICCID_2FE2.json" in ver_miss.missing_files
    target.write_text(orig_raw, encoding="utf-8")

    # 4. Unexpected file
    rogue = bundle_dir / "unexpected.txt"
    rogue.write_text("rogue", encoding="utf-8")
    ver_unexp = verify_bundle(bundle_dir, public_key_path=pub)
    assert ver_unexp.verified is False
    assert "unexpected.txt" in ver_unexp.unexpected_files
    rogue.unlink()

    # 5. Tamper with manifest.json -> Ed25519 signature failure
    manifest_path = bundle_dir / "manifest.json"
    orig_manifest = manifest_path.read_text(encoding="utf-8")
    manifest_path.write_text(orig_manifest.replace("CASE-TAMPER", "CASE-FORGED"), encoding="utf-8")
    ver2 = verify_bundle(bundle_dir, public_key_path=pub)
    assert ver2.verified is False
    assert ver2.signature_verified is False
    manifest_path.write_text(orig_manifest, encoding="utf-8")

    # 6. Invalid signature (corrupted byte) -> fails
    sig_path = bundle_dir / "manifest.json.sig"
    orig_sig = sig_path.read_bytes()
    sig_path.write_bytes(bytes([orig_sig[0] ^ 0xFF]) + orig_sig[1:])
    ver_bad_sig = verify_bundle(bundle_dir, public_key_path=pub)
    assert ver_bad_sig.verified is False
    assert ver_bad_sig.signature_verified is False

    # 7. Missing signature -> fails
    sig_path.unlink()
    ver3 = verify_bundle(bundle_dir, public_key_path=pub)
    assert ver3.verified is False
    assert ver3.signature_verified is False


def test_html_report_redacts_by_default(tmp_path: Path):
    priv, pub = ensure_signing_keypair(tmp_path / "keys")
    bundle_dir = tmp_path / "evidence"
    res = acquire_bundle(
        AcquisitionConfig(output_dir=bundle_dir, case_id="CASE-REDACT", source_mode="mock", signing_key=priv, public_key=pub),
        MockSimReader(),
    )
    default_html = (bundle_dir / "report.html").read_text(encoding="utf-8")
    assert "310150123456789" not in default_html
    assert "***********6789" in default_html
    assert "Meet at 9" not in default_html

    unredacted_html = render_html_report(res["report"], res["manifest"], redact=False)
    assert "310150123456789" in unredacted_html
    assert "Meet at 9" in unredacted_html


def test_cli_forensics_workflow(tmp_path: Path):
    runner = CliRunner()
    priv, pub = ensure_signing_keypair(tmp_path / "keys")
    bundle_dir = tmp_path / "cli_bundle"

    acq = runner.invoke(
        app,
        ["forensics", "acquire", "--out", str(bundle_dir), "--mock", "--case-id", "CLI-01", "--signing-key", str(priv)],
    )
    assert acq.exit_code == 0, acq.output
    assert "Forensic bundle acquired" in acq.output

    ver = runner.invoke(app, ["forensics", "verify", str(bundle_dir), "--public-key", str(pub)])
    assert ver.exit_code == 0, ver.output
    assert "VERIFIED" in ver.output

    parsed = runner.invoke(app, ["forensics", "parse-ef", "EF_LOCI", "A1B2C3D41300511A2B0A00"])
    assert parsed.exit_code == 0, parsed.output
    data = json.loads(parsed.output)
    assert data["tmsi"] == "A1B2C3D4"
    assert data["plmn"]["plmn"] == "310-150"

    sim_res = runner.invoke(app, ["sim", "read-efs", "--mock", "--json"])
    assert sim_res.exit_code == 0, sim_res.output
    sim_json = json.loads(sim_res.output)
    assert any(item["name"] == "EF_SMS" and item["ok"] for item in sim_json)

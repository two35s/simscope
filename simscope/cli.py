from __future__ import annotations

import json
from dataclasses import asdict
from pathlib import Path
from typing import Optional

import typer

from simscope.forensics import AcquisitionConfig, acquire_bundle, render_html_report, verify_bundle
from simscope.modem import AtError, AtInterface, UsbAtTransport, run_apdu_probe, run_at_probe, select_at_interface
from simscope.sim import AtCrsmReader, MockSimReader, decode_ef, lookup_ef, read_ef_catalog
from simscope.usb import UsbEngine
from simscope.usb.engine import HUAWEI_ZEROCD_PRODUCT_ID
from simscope.usb.libusb_backend import LibusbBackend
from simscope.usb.models import DeviceInfo, DeviceSummary, Identification, UsbEvent
from simscope.usb.switch import (
    DEFAULT_EVENT_LOG,
    ModeSwitcher,
    SwitchError,
    SwitchOutcome,
    SwitchPlan,
)

app = typer.Typer(no_args_is_help=True, help="SIMScope read-only modem and SIM forensic toolkit.")
usb_app = typer.Typer(no_args_is_help=True, help="Read-only USB discovery and descriptor inspection.")
modem_app = typer.Typer(no_args_is_help=True, help="Read-only modem AT and APDU capability probes.")
sim_app = typer.Typer(no_args_is_help=True, help="Read-only SIM/USIM Elementary File acquisition.")
forensics_app = typer.Typer(no_args_is_help=True, help="Forensic evidence acquisition, verification, and reporting.")
app.add_typer(usb_app, name="usb")
app.add_typer(modem_app, name="modem")
app.add_typer(sim_app, name="sim")
app.add_typer(forensics_app, name="forensics")

_CLASS_NAMES = {
    0x02: "Communications",
    0x08: "Mass Storage",
    0x0A: "CDC Data",
    0xFF: "Vendor-specific",
}


def _bcd(value: int) -> str:
    return f"{value >> 8:x}.{value & 0xFF:02x}"


def _ports(device) -> str:
    return ".".join(map(str, device.port_numbers)) or "-"


def _format_inspection(info: DeviceInfo, ident: Identification) -> str:
    d = info.summary
    desc = info.descriptor
    lines = [
        f"Device {d.vendor_id:04x}:{d.product_id:04x}  bus {d.bus:03d} port {_ports(d)} addr {d.address}  {d.speed_label} speed",
        f"  {info.manufacturer or '(no manufacturer string)'} / {info.product or '(no product string)'}  serial: {info.serial_number or 'none'}",
        f"  bcdUSB {_bcd(desc.bcd_usb)}  bcdDevice {_bcd(desc.bcd_device)}  device class {desc.device_class:02x}/{desc.device_subclass:02x}/{desc.device_protocol:02x}",
        f"  identification: {ident.vendor} {ident.model} (mode: {ident.mode})",
    ]
    lines.extend(f"    note: {note}" for note in ident.notes)
    for cfg in info.configurations:
        lines.append(
            f"  configuration {cfg.value}: {len(cfg.interfaces)} interface(s), {cfg.max_power_ma} mA, attributes 0x{cfg.attributes:02x}"
        )
        for intf in cfg.interfaces:
            name = _CLASS_NAMES.get(intf.class_code, "unknown")
            lines.append(
                f"    interface {intf.number} alt {intf.alternate_setting}: class 0x{intf.class_code:02x} ({name}) "
                f"subclass 0x{intf.subclass:02x} protocol 0x{intf.protocol:02x}"
            )
            for ep in intf.endpoints:
                lines.append(
                    f"      endpoint 0x{ep.address:02x} {ep.direction} {ep.transfer_type} "
                    f"maxpkt {ep.max_packet_size} interval {ep.interval}"
                )
    return "\n".join(lines)


def _format_event(event: UsbEvent) -> str:
    d = event.device
    name = f"{d.vendor_id:04x}:{d.product_id:04x} bus {d.bus:03d} port {_ports(d)} addr {d.address}"
    if event.kind == "disconnected":
        return f"disconnected: {name}"
    if event.kind == "changed" and event.previous:
        return f"changed: {name} (was {event.previous.vendor_id:04x}:{event.previous.product_id:04x})"
    if event.kind == "reconnected" and event.previous:
        return f"reconnected: {name} (was addr {event.previous.address})"
    return f"connected: {name}"


def _engine(vendor: str) -> UsbEngine:
    try:
        vendor_id = int(vendor, 0)
    except ValueError as exc:
        raise typer.BadParameter(f"invalid USB vendor ID: {vendor!r}") from exc
    return UsbEngine(LibusbBackend(), vendor_id=vendor_id)


@usb_app.command("inspect")
def usb_inspect(
    vid: str = typer.Option("0x12d1", "--vid", help="USB vendor ID (hex or decimal)."),
    json_output: bool = typer.Option(False, "--json", help="Print JSON instead of text."),
) -> None:
    """Discover matching USB devices and read their descriptors (read-only)."""
    engine = _engine(vid)
    summaries = engine.discover()
    if not summaries:
        typer.echo(f"No USB devices found for vendor {vid}.", err=True)
        raise typer.Exit(code=1)
    results = []
    for summary in summaries:
        try:
            info = engine.inspect(summary)
        except Exception as exc:  # pyusb raises USBError; surface a one-line failure
            typer.echo(
                f"{summary.vendor_id:04x}:{summary.product_id:04x} bus {summary.bus:03d} addr {summary.address}: inspect failed: {exc}",
                err=True,
            )
            raise typer.Exit(code=1)
        results.append((info, engine.identify(info)))
    if json_output:
        payload = [{"device": asdict(info), "identification": asdict(ident)} for info, ident in results]
        typer.echo(json.dumps(payload, indent=2))
    else:
        for info, ident in results:
            typer.echo(_format_inspection(info, ident))


@usb_app.command("watch")
def usb_watch(
    vid: str = typer.Option("0x12d1", "--vid", help="USB vendor ID (hex or decimal)."),
    interval: float = typer.Option(1.0, "--interval", help="Polling interval in seconds."),
) -> None:
    """Report connect, disconnect, reconnect and product-ID change events until Ctrl-C."""
    if interval <= 0:
        raise typer.BadParameter("interval must be greater than zero")
    engine = _engine(vid)
    typer.echo(f"Watching USB vendor {vid} every {interval:g}s (Ctrl-C to stop)...")
    try:
        for events in engine.watch(interval):
            for event in events:
                typer.echo(_format_event(event))
    except KeyboardInterrupt:
        typer.echo("Stopped.")


def _compact_interfaces(info: DeviceInfo) -> str:
    parts = []
    for cfg in info.configurations:
        for intf in cfg.interfaces:
            eps = "/".join(f"0x{ep.address:02x}:{ep.transfer_type}:{ep.max_packet_size}" for ep in intf.endpoints)
            parts.append(
                f"cfg{cfg.value} if{intf.number} {intf.class_code:02x}/{intf.subclass:02x}/{intf.protocol:02x} [{eps}]"
            )
    return "; ".join(parts) or "(none)"


def _format_plan(plan: SwitchPlan) -> str:
    profile = plan.profile
    desc = plan.info.descriptor
    summary = plan.summary
    if plan.virtual_cds:
        cds = ", ".join(
            f"/dev/{disk.device_identifier}"
            + (f" mounted at {', '.join(disk.mount_points)}" if disk.mount_points else " (not mounted)")
            for disk in plan.virtual_cds
        )
    else:
        cds = "none mounted"
    targets = ", ".join(f"0x{pid:04x}" for pid in profile.target_product_ids)
    return "\n".join(
        [
            f"Mode-switch dry run: {profile.name}",
            f"  source: {profile.source}",
            f"  device: {desc.vendor_id:04x}:{desc.product_id:04x} bus {summary.bus:03d} port {_ports(summary)} addr {summary.address} ({summary.speed_label} speed)",
            f"  profile checks: PASS (configuration {plan.info.configurations[0].value}, 2 Mass Storage 08/06/50 interfaces, bulk 512 endpoints)",
            f"    before: {_compact_interfaces(plan.info)}",
            f"    virtual CD: {cds}",
            f"  fixed message: {len(profile.message)} bytes on interface {profile.interface_number} bulk OUT 0x{profile.endpoint_out:02x}: {profile.message.hex()}",
            f"  allowed target PIDs: {targets}",
            f"  helper: {plan.helper_path} (only the helper is elevated, via cached sudo -n or the native macOS admin prompt)",
            f"  event log: {plan.event_log}",
            "  on --confirm: verify authorization -> eject virtual CD -> capture/validate/send/surrender -> wait for re-enumeration -> inspect/compare -> append JSONL event",
            "Dry run only: no device, CD, or event log was changed.",
        ])


def _format_outcome(outcome: SwitchOutcome) -> str:
    if outcome.ok and outcome.after is not None:
        before = outcome.before.descriptor
        after = outcome.after.descriptor
        summary = outcome.after.summary
        helper = outcome.helper or {}
        lines = [
            f"Mode switch CONFIRMED: {before.vendor_id:04x}:{before.product_id:04x} -> {after.vendor_id:04x}:{after.product_id:04x} "
            f"(bus {summary.bus:03d} port {_ports(summary)} addr {summary.address})",
            f"  new device strings: {outcome.after.manufacturer or '-'} / {outcome.after.product or '-'}; serial present: {outcome.after.serial_number is not None}",
            f"  before: {_compact_interfaces(outcome.before)}",
            f"  after:  {_compact_interfaces(outcome.after)}",
            f"  helper: result={helper.get('result')} send_ok={helper.get('send_ok')} bytes={helper.get('bytes_transferred')} stage={helper.get('stage')}",
            f"  verification: actual re-enumeration observed after {outcome.elapsed_s:.2f}s; target PID is in the documented list",
        ]
        if outcome.ejected:
            lines.append(f"  ejected: {', '.join('/dev/' + d for d in outcome.ejected)}")
        lines.append(
            f"  event log: {outcome.log_path}"
            + (f" (WRITE FAILED: {outcome.log_error})" if outcome.log_error else "")
        )
        return "\n".join(lines)
    lines = [f"Mode switch FAILED at stage '{outcome.stage}': {outcome.message}"]
    if outcome.helper:
        helper = outcome.helper
        lines.append(
            f"  helper: result={helper.get('result')} stage={helper.get('stage')} "
            f"send_ok={helper.get('send_ok')} error={helper.get('error')}"
        )
    if outcome.after is not None:
        desc = outcome.after.descriptor
        lines.append(f"  after device: {desc.vendor_id:04x}:{desc.product_id:04x} (not confirmed)")
    else:
        lines.append("  verification: no new target USB device observed")
    if outcome.ejected:
        lines.append(f"  ejected: {', '.join('/dev/' + d for d in outcome.ejected)}")
    lines.append(
        f"  event log: {outcome.log_path}"
        + (f" (WRITE FAILED: {outcome.log_error})" if outcome.log_error else "")
    )
    return "\n".join(lines)


@usb_app.command("switch")
def usb_switch(
    dry_run: bool = typer.Option(False, "--dry-run", help="Validate and print the switch plan without changing anything."),
    confirm: bool = typer.Option(False, "--confirm", help="Execute the documented ZeroCD switch (requires sudo -n authorization)."),
    timeout: float = typer.Option(20.0, "--timeout", help="Seconds to wait for target re-enumeration."),
    event_log: Optional[Path] = typer.Option(None, "--event-log", help="JSONL hardware event log path."),
) -> None:
    """Switch Huawei 12d1:1446 ZeroCD to modem mode with a validated fixed usb_modeswitch message."""
    if dry_run == confirm:
        raise typer.BadParameter("specify exactly one of --dry-run or --confirm")
    if timeout <= 0:
        raise typer.BadParameter("timeout must be greater than zero")
    switcher = ModeSwitcher(LibusbBackend(), event_log=event_log or DEFAULT_EVENT_LOG, allow_admin_prompt=True)
    try:
        if dry_run:
            typer.echo(_format_plan(switcher.plan()))
            return
        outcome = switcher.confirm(timeout=timeout)
    except SwitchError as exc:
        typer.echo(f"switch error: {exc}", err=True)
        raise typer.Exit(code=1)
    typer.echo(_format_outcome(outcome))
    if not outcome.ok or outcome.log_error:
        raise typer.Exit(code=1)


def _open_at(vendor: str) -> tuple[DeviceSummary, DeviceInfo, AtInterface]:
    try:
        vendor_id = int(vendor, 0)
    except ValueError as exc:
        raise typer.BadParameter(f"invalid USB vendor ID: {vendor!r}") from exc
    backend = LibusbBackend()
    devices = backend.list_devices(vendor_id)
    if not devices:
        raise AtError(f"no USB device found for vendor {vendor_id:04x}")
    saw_zerocd = False
    errors: list[str] = []
    for summary in devices:
        if summary.vendor_id == 0x12D1 and summary.product_id == HUAWEI_ZEROCD_PRODUCT_ID:
            saw_zerocd = True
            continue
        try:
            info = backend.inspect(summary)
            interface = select_at_interface(info)
            return summary, info, interface
        except Exception as exc:
            errors.append(f"{summary.product_id:04x}: {exc}")
    if saw_zerocd:
        raise AtError(
            "Huawei device is still in ZeroCD mode (12d1:1446); run 'simctl usb switch --confirm' first"
        )
    detail = f" ({'; '.join(errors)})" if errors else ""
    raise AtError(f"no Huawei AT-capable modem interface found{detail}")


def _modem_payload(summary: DeviceSummary, info: DeviceInfo, interface: AtInterface) -> dict:
    return {
        "vendor_id": f"0x{summary.vendor_id:04x}",
        "product_id": f"0x{summary.product_id:04x}",
        "bus": summary.bus,
        "port_numbers": list(summary.port_numbers),
        "address": summary.address,
        "manufacturer": info.manufacturer,
        "product": info.product,
        "serial_present": info.serial_number is not None,
        "interface": interface.interface_number,
        "endpoint_in": f"0x{interface.endpoint_in:02x}",
        "endpoint_out": f"0x{interface.endpoint_out:02x}",
    }


@modem_app.command("probe")
def modem_probe(
    vid: str = typer.Option("0x12d1", "--vid", help="USB vendor ID."),
    json_output: bool = typer.Option(False, "--json", help="Print JSON instead of text."),
) -> None:
    """Read-only AT probe: AT, ATI, then AT+CPIN?, AT+CIMI, AT+CCID (identity values redacted)."""
    try:
        summary, info, at_interface = _open_at(vid)
        with UsbAtTransport(summary, at_interface) as transport:
            result = run_at_probe(transport)
    except (AtError, SwitchError) as exc:
        typer.echo(f"AT probe failed: {exc}", err=True)
        raise typer.Exit(code=1)
    payload = {"device": _modem_payload(summary, info, at_interface), "at": result}
    if json_output:
        typer.echo(json.dumps(payload, indent=2))
        return
    typer.echo(
        f"AT probe on {summary.vendor_id:04x}:{summary.product_id:04x} interface {at_interface.interface_number} "
        f"(bulk IN 0x{at_interface.endpoint_in:02x}, OUT 0x{at_interface.endpoint_out:02x})"
    )
    for entry in result["commands"]:
        output = entry["output"].replace("\n", " | ")
        typer.echo(f"  {entry['command']} -> {entry['final']}" + (f" :: {output}" if output else ""))
    typer.echo(f"  note: {result['note']}")


@modem_app.command("apdu-probe")
def modem_apdu_probe(
    vid: str = typer.Option("0x12d1", "--vid", help="USB vendor ID."),
    json_output: bool = typer.Option(False, "--json", help="Print JSON instead of text."),
) -> None:
    """Probe AT+CSIM / AT+CRSM availability and CCID presence without SIM writes or auth."""
    try:
        summary, info, at_interface = _open_at(vid)
        with UsbAtTransport(summary, at_interface) as transport:
            result = run_apdu_probe(transport, info)
    except (AtError, SwitchError) as exc:
        typer.echo(f"APDU probe failed: {exc}", err=True)
        raise typer.Exit(code=1)
    payload = {"device": _modem_payload(summary, info, at_interface), "apdu": result}
    if json_output:
        typer.echo(json.dumps(payload, indent=2))
        return
    typer.echo(
        f"APDU capability probe on {summary.vendor_id:04x}:{summary.product_id:04x} interface {at_interface.interface_number}"
    )
    for entry in result["commands"]:
        output = entry["output"].replace("\n", " | ")
        typer.echo(f"  {entry['command']} -> {entry['final']}" + (f" :: {output}" if output else ""))
    csim = result["at_csim"]
    crsm = result["at_crsm"]
    direct = result["direct_apdu"]
    select = csim.get("select_mf")
    typer.echo(
        f"  AT+CSIM: test_ok={csim['test_ok']}"
        + (f", SELECT MF ok={select['select_mf_ok']} sw={select['sw']}" if select else ", SELECT MF not attempted")
    )
    typer.echo(f"  AT+CRSM: test_ok={crsm['test_ok']} (no SIM file read performed)")
    typer.echo(
        f"  direct APDU: CCID interface present={direct['ccid_interface_present']} "
        f"(interfaces {direct['ccid_interfaces']}); available={direct['available']}"
    )


@sim_app.command("read-efs")
def sim_read_efs(
    vid: str = typer.Option("0x12d1", "--vid", help="USB vendor ID."),
    mock: bool = typer.Option(False, "--mock", help="Use deterministic in-memory mock SIM instead of hardware."),
    json_output: bool = typer.Option(False, "--json", help="Print JSON instead of text."),
) -> None:
    """Read and decode standard SIM/USIM Elementary Files (read-only AT+CRSM)."""
    if mock:
        captures = read_ef_catalog(MockSimReader())
    else:
        try:
            summary, _info, at_interface = _open_at(vid)
            with UsbAtTransport(summary, at_interface) as transport:
                captures = read_ef_catalog(HuaweiAtCrsmReader(transport))
        except (AtError, SwitchError) as exc:
            typer.echo(f"SIM read failed: {exc}", err=True)
            raise typer.Exit(code=1)

    if json_output:
        payload = [
            {
                "file_id": c.spec.file_id_hex,
                "name": c.spec.name,
                "category": c.spec.category,
                "ok": c.ok,
                "error": c.error,
                "decoded": c.decoded,
            }
            for c in captures
        ]
        typer.echo(json.dumps(payload, indent=2))
        return

    for c in captures:
        status = "OK" if c.ok else f"ERR ({c.error})"
        typer.echo(f"{c.spec.file_id_hex} {c.spec.name:12s} [{c.spec.category:8s}] -> {status}")
        if c.ok and c.decoded:
            typer.echo(f"  {json.dumps(c.decoded)}")


@forensics_app.command("acquire")
def forensics_acquire(
    out: Path = typer.Option(..., "--out", help="Output directory for the forensic evidence bundle."),
    vid: str = typer.Option("0x12d1", "--vid", help="USB vendor ID."),
    case_id: str = typer.Option("CASE-001", "--case-id", help="Case identifier for manifest and reports."),
    examiner: str = typer.Option("unspecified", "--examiner", help="Examiner name or ID."),
    notes: str = typer.Option("", "--notes", help="Optional case notes."),
    unredacted: bool = typer.Option(False, "--unredacted", help="Include unmasked sensitive identifiers in report.html (raw/ is always preserved)."),
    signing_key: Optional[Path] = typer.Option(None, "--signing-key", help="External Ed25519 private key PEM (default: ~/.simscope/keys/)."),
    mock: bool = typer.Option(False, "--mock", help="Acquire from deterministic mock SIM (no hardware required)."),
    json_output: bool = typer.Option(False, "--json", help="Print JSON summary."),
) -> None:
    """Perform a full read-only forensic acquisition with SHA-256 manifest, Ed25519 signature, and HTML/JSON reports."""
    config = AcquisitionConfig(
        output_dir=out,
        case_id=case_id,
        examiner=examiner,
        notes=notes,
        redact=not unredacted,
        source_mode="mock" if mock else "hardware",
        signing_key=signing_key,
    )
    if mock:
        result = acquire_bundle(config, MockSimReader())
    else:
        try:
            summary, info, at_interface = _open_at(vid)
            with UsbAtTransport(summary, at_interface) as transport:
                at_probe = run_at_probe(transport)
                result = acquire_bundle(
                    config,
                    HuaweiAtCrsmReader(transport),
                    usb_info=info,
                    modem_at=at_probe,
                )
        except (AtError, SwitchError) as exc:
            typer.echo(f"Forensic acquisition failed: {exc}", err=True)
            raise typer.Exit(code=1)

    counts = result["report"]["summary"]["counts"]
    manifest = result["manifest"]
    if json_output:
        typer.echo(
            json.dumps(
                {
                    "bundle_dir": result["bundle_dir"],
                    "case_id": case_id,
                    "files_hashed": len(manifest["files"]),
                    "signature_path": result.get("signature_path"),
                    "counts": counts,
                },
                indent=2,
            )
        )
        return

    typer.echo(f"Forensic bundle acquired: {result['bundle_dir']}")
    typer.echo(f"  Case ID: {case_id} | Examiner: {examiner} | Source: {config.source_mode}")
    typer.echo(
        f"  EFs: {counts['efs_read_ok']}/{counts['efs_attempted']} | "
        f"Active SMS: {counts['sms_active']} | Residual SMS candidates: {counts['sms_residual_candidates']} | "
        f"Contacts: {counts['contacts_active']}"
    )
    typer.echo(f"  Manifest: {len(manifest['files'])} files hashed (SHA-256), signed (Ed25519)")


@forensics_app.command("verify")
def forensics_verify(
    bundle_dir: Path = typer.Argument(..., help="Path to an acquired forensic evidence bundle."),
    public_key: Optional[Path] = typer.Option(None, "--public-key", help="Ed25519 public key PEM (default: ~/.simscope/keys/ed25519_public.pem)."),
    json_output: bool = typer.Option(False, "--json", help="Print JSON verification result."),
) -> None:
    """Verify SHA-256 hashes, completeness, and detached Ed25519 signature of an evidence bundle."""
    res = verify_bundle(bundle_dir, public_key_path=public_key)
    if json_output:
        typer.echo(json.dumps(asdict(res), indent=2))
    else:
        status = "VERIFIED" if res.verified else "FAILED"
        sig_status = "VALID" if res.signature_verified else f"INVALID ({res.signature_error})"
        typer.echo(
            f"Bundle verification: {status} ({res.passed_files}/{res.total_files} files matched, "
            f"Ed25519 signature: {sig_status})"
        )
        if res.missing_files:
            typer.echo(f"  Missing: {', '.join(res.missing_files)}")
        if res.mismatched_files:
            typer.echo(f"  Hash/size mismatch: {', '.join(res.mismatched_files)}")
        if res.unexpected_files:
            typer.echo(f"  Unexpected extra files: {', '.join(res.unexpected_files)}")
    if not res.verified:
        raise typer.Exit(code=1)


@forensics_app.command("report")
def forensics_report(
    bundle_dir: Path = typer.Argument(..., help="Path to an existing forensic evidence bundle."),
    out: Optional[Path] = typer.Option(None, "--out", help="Output HTML path (defaults to <bundle_dir>/report.html)."),
    unredacted: bool = typer.Option(False, "--unredacted", help="Include unmasked sensitive identifiers in the HTML report."),
) -> None:
    """Render or re-export the HTML forensic report from an existing evidence bundle."""
    report_path = bundle_dir / "report.json"
    manifest_path = bundle_dir / "manifest.json"
    if not report_path.is_file():
        typer.echo(f"Missing report.json in {bundle_dir}", err=True)
        raise typer.Exit(code=1)
    report_data = json.loads(report_path.read_text(encoding="utf-8"))
    manifest_data = json.loads(manifest_path.read_text(encoding="utf-8")) if manifest_path.is_file() else None
    target = out or (bundle_dir / "report.html")
    target.write_text(render_html_report(report_data, manifest_data, redact=not unredacted), encoding="utf-8")
    typer.echo(f"Wrote HTML report: {target}")


@forensics_app.command("parse-ef")
def forensics_parse_ef(
    ef: str = typer.Argument(..., help="EF name (e.g. EF_ICCID, EF_SMS, EF_LOCI) or hex file ID (e.g. 2FE2)."),
    hex_data: str = typer.Argument(..., help="Raw hex bytes of the Elementary File."),
    record_len: Optional[int] = typer.Option(None, "--record-len", help="Record size in bytes for linear-fixed EFs."),
) -> None:
    """Offline forensic decoder for raw SIM Elementary File hex dumps."""
    try:
        raw = bytes.fromhex(hex_data.strip())
    except ValueError as exc:
        raise typer.BadParameter(f"invalid hex data: {exc}") from exc
    spec = lookup_ef(ef)
    payload: bytes | list[bytes] = raw
    if record_len and record_len > 0:
        payload = [raw[i : i + record_len] for i in range(0, len(raw), record_len)]
    elif spec and spec.structure == "linear_fixed":
        payload = [raw]
    decoded = decode_ef(spec.file_id if spec else ef, payload)
    typer.echo(json.dumps(decoded, indent=2))


# PC/SC CLI app
pcsc_app = typer.Typer(no_args_is_help=True, help="Native macOS PC/SC smart card reader operations.")
app.add_typer(pcsc_app, name="pcsc")


@pcsc_app.command("readers")
def pcsc_readers(
    json_output: bool = typer.Option(False, "--json", help="Print JSON instead of text."),
) -> None:
    """List available PC/SC smart card readers on macOS."""
    # TODO: Implement using native macOS PC/SC framework
    # Could use subprocess to call pcsctest or similar
    # For now, report status
    import subprocess
    try:
        result = subprocess.run(['pcsctest', '-l'], capture_output=True, text=True, timeout=5)
        readers = result.stdout.strip().split('\n') if result.stdout.strip() else []
    except (FileNotFoundError, subprocess.TimeoutExpired):
        readers = []
    
    if json_output:
        typer.echo(json.dumps({"readers": readers}))
    else:
        if readers:
            typer.echo(f"PC/SC readers detected: {len(readers)}")
            for r in readers:
                typer.echo(f"  - {r}")
        else:
            typer.echo("No PC/SC readers detected.")
            typer.echo("Install pcsc-lite or ensure smart card service is running.")


@pcsc_app.command("inspect")
def pcsc_inspect(
    reader: str = typer.Option("", "--reader", help="PC/SC reader name or empty for first available."),
    json_output: bool = typer.Option(False, "--json", help="Print JSON instead of text."),
) -> None:
    """Inspect a PC/SC smart card reader and report status."""
    import subprocess
    
    if not reader:
        # Try to get first reader
        try:
            result = subprocess.run(['pcsctest', '-l'], capture_output=True, text=True, timeout=5)
            readers = result.stdout.strip().split('\n') if result.stdout.strip() else []
            if not readers or readers == ['']:
                readers = []
            reader = readers[0] if readers else ""
        except (FileNotFoundError, subprocess.TimeoutExpired):
            reader = ""
    
    if not reader:
        if json_output:
            typer.echo(json.dumps({"status": "no_reader", "card_present": False}))
        else:
            typer.echo("No PC/SC reader detected.")
            typer.echo("Use 'simctl pcsc readers' to list available readers.")
        raise typer.Exit(code=1)
    
    # Inspect the reader
    try:
        result = subprocess.run(['pcsctest', '-r', reader], capture_output=True, text=True, timeout=10)
        inspect_output = result.stdout + result.stderr
    except (FileNotFoundError, subprocess.TimeoutExpired):
        inspect_output = ""
    
    if json_output:
        # Parse basic status from output
        has_card = "card present" in inspect_output.lower() if inspect_output else False
        typer.echo(json.dumps({
            "status": "inspected",
            "reader": reader,
            "card_present": has_card,
            "raw_output": inspect_output[:500] if inspect_output else ""
        }))
    else:
        typer.echo(f"Reader: {reader}")
        if inspect_output:
            typer.echo(f"Output: {inspect_output[:300]}")
        else:
            typer.echo("Could not inspect reader (pcsctest not available or timed out).")
            typer.echo("Make sure pcsc-lite is installed and smart card service is running.")


@pcsc_app.command("watch")
def pcsc_watch(
    interval: float = typer.Option(1.0, "--interval", help="Polling interval in seconds."),
    json_output: bool = typer.Option(False, "--json", help="Print JSON instead of text."),
) -> None:
    """Watch for PC/SC reader events (card insertion/removal) until Ctrl-C."""
    import subprocess
    
    if interval <= 0:
        raise typer.BadParameter("interval must be greater than zero")
    
    typer.echo(f"Watching PC/SC every {interval:g}s (Ctrl-C to stop)...")
    
    try:
        # Initial check
        try:
            result = subprocess.run(['pcsctest', '-l'], capture_output=True, text=True, timeout=5)
            readers = result.stdout.strip().split('\n') if result.stdout.strip() else []
        except (FileNotFoundError, subprocess.TimeoutExpired):
            readers = []
        
        if not readers or readers == ['']:
            if json_output:
                typer.echo(json.dumps({"status": "no_readers"}))
            typer.echo("No PC/SC readers detected.")
            return
        
        typer.echo(f"Monitoring {len(readers)} reader(s) every {interval:g}s (Ctrl-C to stop)...")
        
        # Watch loop - check every interval
        import time
        try:
            while True:
                try:
                    result = subprocess.run(['pcsctest', '-l'], capture_output=True, text=True, timeout=3)
                    readers = result.stdout.strip().split('\n') if result.stdout.strip() else []
                except (FileNotFoundError, subprocess.TimeoutExpired):
                    readers = []
                
                if json_output:
                    typer.echo(json.dumps({"readers": readers, "interval": interval}))
                
                if not readers or readers == ['']:
                    typer.echo("No PC/SC readers detected.")
                    break
                
                time.sleep(interval)
        except KeyboardInterrupt:
            typer.echo("Stopped.")
    except KeyboardInterrupt:
        typer.echo("Stopped.")


@pcsc_app.command("test")
def pcsc_test(
    reader: str = typer.Option("", "--reader", help="PC/SC reader name (empty for first available)."),
    json_output: bool = typer.Option(False, "--json", help="Print JSON instead of text."),
) -> None:
    """Test PC/SC APDU communication with a card.
    
    Attempts to connect to a card and perform basic APDU operations.
    Results depend on whether a smart card is inserted.
    """
    import subprocess
    
    if not reader:
        # Try to get first reader
        try:
            result = subprocess.run(['pcsctest', '-l'], capture_output=True, text=True, timeout=5)
            readers = result.stdout.strip().split('\n') if result.stdout.strip() else []
            if not readers or readers == ['']:
                readers = []
            reader = readers[0] if readers else ""
        except (FileNotFoundError, subprocess.TimeoutExpired):
            reader = ""
    
    if not reader:
        if json_output:
            typer.echo(json.dumps({"status": "no_reader"}))
        typer.echo("No PC/SC reader detected.")
        raise typer.Exit(code=1)
    
    # Try to list ATR and connect
    try:
        result = subprocess.run(['pcsctest', '-r', reader, '-a'], capture_output=True, text=True, timeout=10)
        atr_output = result.stdout + result.stderr
    except (FileNotFoundError, subprocess.TimeoutExpired):
        atr_output = ""
    
    if json_output:
        # Parse basic info from output
        has_card = bool(atr_output.strip())
        atr_hex = atr_output.strip()[:100] if atr_output.strip() else ""
        typer.echo(json.dumps({
            "status": "tested" if has_card else "no_card",
            "reader": reader,
            "card_present": has_card,
            "atr_hex": atr_hex,
            "raw_output": atr_output[:300]
        }))
    else:
        typer.echo(f"Reader: {reader}")
        if atr_output:
            typer.echo(f"ATR: {atr_output.strip()[:200]}")
        else:
            typer.echo("No reader/ATR available.")
            typer.echo("Make sure a smart card is inserted and pcsc-lite is running.")


# Keep backward compatibility aliases


def _print_logo() -> None:
    """Print the SIMScope colored logo."""
    logo = (
        "\033[0;37m                                                                              \033[0m\n"
        "\033[0;37m           \033[0;96m▄\033[0;36m▄▄\033[0;37m                                                                 \033[0m\n"
        "\033[0;37m          \033[0;96;46m▀\033[0;36;44m█▓▓▓\033[0;37m                                                                \033[0m\n"
        "\033[0;37m  \033[0;34m▄\033[0;94;44m▄\033[0;36;44m░▒\033[0;94m▓▄\033[0;34m▄\033[0;37m \033[0;34m▀\033[0;36;44m▓▒▒\033[0;34m▀\033[0;37m                 \033[0;34m▄\033[0;94;44m▄\033[0;36;44m░▒\033[0;94m▓▄\033[0;34m▄\033[0;37m   \033[0;94;44m▄\033[0;36;44m░▒\033[0;94;44m▄\033[0;34m▄\033[0;37m                          \033[0;94;44m▄\033[0;36;44m░▒\033[0;94;44m▄\033[0;34m▄\033[0;37m \033[0;94;44m▄\033[0;36;44m░▒\033[0;94;44m▄\033[0;34m▄\033[0;37m \033[0m\n"
        "\033[0;37m \033[0;34m▄\033[0;94;44m█\033[0;97;47m▀\033[0;94;47m▄\033[0;36;44m░░\033[0;94;44m▓▌\033[0;37m   \033[0;34m▄▄▄\033[0;37m   \033[0;94m▄\033[0;94;44m░░\033[0;34m▀▄▄\033[0;37m \033[0;34m▄▄▄\033[0;37m   \033[0;34m▄\033[0;94;44m█\033[0;97;47m▀\033[0;94;47m▄\033[0;36;44m░░\033[0;94;44m▓▌\033[0;37m \033[0;34m▄\033[0;94;44m█\033[0;97;47m▀\033[0;94;47m▄\033[0;36;44m░░░\033[0;94;44m▄\033[0;37m   \033[0;90m▄\033[0;36;44m░▒\033[0;37;46m▄\033[0;36;44m▄\033[0;37m    \033[0;34m▄█\033[0;94m▓▓▄\033[0;34m▄▄▄▄\033[0;37m  \033[0;34m▄\033[0;94;44m█\033[0;97;47m▀\033[0;94;47m▄\033[0;36;44m░░\033[0;94;44m▓\033[0;34m▌\033[0m\n"
        "\033[0;37m \033[0;94m▐\033[0;94;44m█▓\033[0;34m█▀\033[0;94m▀▀\033[0;34m▀\033[0;37m \033[0;34m▄\033[0;94;44m░░\033[0;34m█\033[0;37m  \033[0;34m▄\033[0;94;44m▒▒▒▒░░\033[0;34m█▄\033[0;94;44m░░\033[0;34m█\033[0;37m   \033[0;94m▐\033[0;94;44m█▓\033[0;34m█▀\033[0;94m▀▀\033[0;34m▀\033[0;37m \033[0;94m█\033[0;94;44m█▓\033[0;34m▀▀\033[0;94m▀\033[0;94;44m▒\033[0;94m▀\033[0;37m  \033[0;94m▄▓▒\033[0;36;44m░░░\033[0;94m▌\033[0;34m▄▄▀\033[0;94;44m░░░\033[0;37m \033[0;94m█\033[0;94;44m███\033[0;34m█▄\033[0;37m \033[0;94m█\033[0;94;44m█▓\033[0;34m█▀\033[0;94;44m▒▒\033[0;34m▌\033[0m\n"
        "\033[0;34m▄\033[0;94m▄▄\033[0;34m▄\033[0;94m▀▀█\033[0;94;44m▄\033[0;34m▄▐\033[0;94;44m▒▒▒\033[0;37m   \033[0;94;44m▓▓▓▓▀▒▒▄▒▒▒\033[0;34m█\033[0;37m  \033[0;34m▄\033[0;94m▄▄\033[0;34m▄\033[0;94m▀▀█\033[0;94;44m▄\033[0;34m▄\033[0;94;44m▐\033[0;94m█\033[0;94;44m▓\033[0;34m▌\033[0;37m      \033[0;94m▄\033[0;94;44m▒▒\033[0;34m▀▐\033[0;94;44m░░\033[0;90m▌\033[0;37m  \033[0;34m▐\033[0;94;44m▒▒\033[0;34m▌▐\033[0;94;44m▐█\033[0;36m█\033[0;96;46m▄\033[0;34m█\033[0;37m \033[0;94;44m▐\033[0;94m█\033[0;94;44m▓\033[0;34m▌\033[0;90m▀\033[0;94m▀▀\033[0;37m  \033[0m\n"
        "\033[0;94;44m▐██▄▄▓▓\033[0;94m█\033[0;94;44m▌\033[0;34m▐\033[0;94;44m▓▓▓▌\033[0;37m \033[0;94;44m▓██▓\033[0;34m▀\033[0;37m \033[0;94;44m▓▓▓\033[0;94m█\033[0;94;44m▓▓▓▄\033[0;34m█\033[0;94;44m▐██▄▄▓▓\033[0;94m█\033[0;94;44m▌▐██▄▄▓▓\033[0;37m  \033[0;94m▐█\033[0;94;44m▓\033[0;94m▌\033[0;37m \033[0;94;44m▒▒\033[0;94m▌\033[0;90m■\033[0;37m \033[0;34m▐\033[0;94;44m▓▓\033[0;94m▌\033[0;34m▄\033[0;94;44m▄██▀\033[0;37m   \033[0;94;44m▐██▄▄▓▓▄\033[0;34m▄\033[0m\n"
        "\033[0;34m▐\033[0;94;44m▀\033[0;36;44m▀\033[0;94;44m▀▀\033[0;34m▀\033[0;94;44m▀▀\033[0;34m▀\033[0;94;44m▀█▀\033[0;37m▀  \033[0;94;44m▀\033[0;37m█\033[0;94;44m█\033[0;34m▌\033[0;37m \033[0;34m▐\033[0;94;44m██▀\033[0;34m▀\033[0;94;44m██▀\033[0;34m▀\033[0;37m \033[0;34m▐\033[0;94;44m▀\033[0;36;44m▀\033[0;94;44m▀▀\033[0;34m▀▀\033[0;94;44m▀\033[0;34m▀▐\033[0;94;44m▀\033[0;36;44m▀\033[0;94;44m▀\033[0;34m▀▀\033[0;37m   \033[0;94m█\033[0;94;44m██▄\033[0;94m█\033[0;94;44m▓▀\033[0;37m   \033[0;94;44m▒██\033[0;34m▌\033[0;94;44m▀▀\033[0;34m▀▀\033[0;37m    \033[0;34m▐\033[0;94;44m▀\033[0;36;44m▀\033[0;94;44m▀▀\033[0;34m▀▀\033[0;94;44m▀\033[0;34m▀\033[0m\n"
        "\033[0;37m          \033[0;34m▀\033[0;37m          \033[0;34m▀▀\033[0;37m  \033[0;34m▀▀\033[0;37m                     \033[0;34m▐\033[0;94;44m▀\033[0;36;44m▀\033[0;94;44m▀\033[0;34m▀▀\033[0;37m   \033[0;94;44m░\033[0;94m██\033[0;94;44m▀\033[0;34m▀\033[0;37m                 \033[0m\n"
        "\033[0;37m                                                         \033[0;94m██\033[0;94;44m▌\033[0;37m                   \033[0m\n"
        "\033[0;37m                                                         \033[0;94m▀▀\033[0;37m                    \033[0m\n"
    )
    typer.echo(logo)


if __name__ == "__main__":
    _print_logo()
    app()

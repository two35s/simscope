from __future__ import annotations

import json
import os
import subprocess
import time
from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .backend import UsbBackend
from .engine import HUAWEI_VENDOR_ID, HUAWEI_ZEROCD_PRODUCT_ID
from .models import DeviceInfo, DeviceSummary, InterfaceInfo

DEFAULT_HELPER = Path(__file__).resolve().parent.parent / "native" / "bin" / "usb_capture_switch"
DEFAULT_EVENT_LOG = Path.home() / ".simscope" / "hardware-events.jsonl"

_RUNNER = Callable[..., subprocess.CompletedProcess[str]]


class SwitchError(RuntimeError):
    pass


class SwitchProfileError(SwitchError):
    pass


@dataclass(frozen=True)
class SwitchProfile:
    name: str
    vendor_id: int
    product_id: int
    target_product_ids: tuple[int, ...]
    configuration_value: int
    interface_number: int
    endpoint_out: int
    message: bytes
    source: str


# usb_modeswitch 2.6.1: HuaweiNewMode=1 sends this fixed 31-byte CBW.
# Target list is from the usb-modeswitch-data config for 12d1:1446.
HUAWEI_ZEROCD_PROFILE = SwitchProfile(
    name="huawei-zerocd-12d1-1446",
    vendor_id=HUAWEI_VENDOR_ID,
    product_id=HUAWEI_ZEROCD_PRODUCT_ID,
    target_product_ids=(
        0x1001, 0x1003, 0x1404, 0x1406, 0x140B, 0x140C, 0x1412, 0x1417, 0x141B,
        0x1429, 0x1432, 0x1433, 0x1436, 0x14AC, 0x1506, 0x150C, 0x1511,
    ),
    configuration_value=1,
    interface_number=0,
    endpoint_out=0x01,
    message=bytes.fromhex("55534243123456780000000000000011062000000101000100000000000000"),
    source="usb_modeswitch 2.6.1 (HuaweiNewMode=1) + usb-modeswitch-data 12d1:1446 + observed 12d1:1003",
)

if len(HUAWEI_ZEROCD_PROFILE.message) != 31:
    raise AssertionError("HuaweiNewMode message must be exactly 31 bytes")


@dataclass(frozen=True)
class VirtualCdDisk:
    device_identifier: str
    media_name: str
    mount_points: tuple[str, ...]


@dataclass(frozen=True)
class SwitchPlan:
    profile: SwitchProfile
    summary: DeviceSummary
    info: DeviceInfo
    virtual_cds: tuple[VirtualCdDisk, ...]
    helper_path: Path
    event_log: Path


@dataclass(frozen=True)
class SwitchOutcome:
    ok: bool
    stage: str
    message: str
    before: DeviceInfo
    after: DeviceInfo | None = None
    helper: dict[str, Any] | None = None
    ejected: tuple[str, ...] = ()
    elapsed_s: float = 0.0
    comparison: dict[str, Any] | None = None
    log_path: str | None = None
    log_error: str | None = None
    privilege: str | None = None


def _endpoint_table(info: DeviceInfo, interface: InterfaceInfo) -> tuple[tuple[int, str, int], ...]:
    return tuple((ep.address, ep.transfer_type, ep.max_packet_size) for ep in interface.endpoints)


def validate_profile(info: DeviceInfo, profile: SwitchProfile = HUAWEI_ZEROCD_PROFILE) -> None:
    """Reject anything that is not the exact documented ZeroCD profile."""
    desc = info.descriptor
    if (desc.vendor_id, desc.product_id) != (profile.vendor_id, profile.product_id):
        raise SwitchProfileError(
            f"profile {profile.name} requires {profile.vendor_id:04x}:{profile.product_id:04x}, "
            f"device is {desc.vendor_id:04x}:{desc.product_id:04x}"
        )
    if desc.num_configurations != 1 or len(info.configurations) != 1:
        raise SwitchProfileError("profile requires exactly one configuration")
    config = info.configurations[0]
    if config.value != profile.configuration_value:
        raise SwitchProfileError(
            f"profile requires configuration {profile.configuration_value}, found {config.value}"
        )
    if len(config.interfaces) != 2:
        raise SwitchProfileError(f"profile requires 2 interfaces, found {len(config.interfaces)}")

    expected_endpoints = {
        0: ((0x81, "bulk", 512), (0x01, "bulk", 512)),
        1: ((0x02, "bulk", 512), (0x82, "bulk", 512)),
    }
    by_number = {intf.number: intf for intf in config.interfaces}
    if set(by_number) != {0, 1} or len(by_number) != len(config.interfaces):
        raise SwitchProfileError("profile requires interfaces 0 and 1")
    for number in (0, 1):
        intf = by_number[number]
        if intf.alternate_setting != 0:
            raise SwitchProfileError(f"interface {number} alternate setting must be 0")
        if (intf.class_code, intf.subclass, intf.protocol) != (0x08, 0x06, 0x50):
            raise SwitchProfileError(
                f"interface {number} is {intf.class_code:02x}/{intf.subclass:02x}/{intf.protocol:02x}, "
                "expected Mass Storage 08/06/50"
            )
        actual = _endpoint_table(info, intf)
        if actual != expected_endpoints[number]:
            raise SwitchProfileError(
                f"interface {number} endpoints {actual} do not match {expected_endpoints[number]}"
            )


def _hex_token_int(value: Any) -> int | None:
    if not isinstance(value, str):
        return None
    token = value.strip().split()[0] if value.strip() else ""
    try:
        return int(token, 16)
    except ValueError:
        return None


def parse_system_profiler_usb(
    payload: dict[str, Any], profile: SwitchProfile = HUAWEI_ZEROCD_PROFILE
) -> tuple[VirtualCdDisk, ...]:
    found: dict[str, VirtualCdDisk] = {}

    def visit(node: Any) -> None:
        if isinstance(node, dict):
            if (
                _hex_token_int(node.get("vendor_id")) == profile.vendor_id
                and _hex_token_int(node.get("product_id")) == profile.product_id
            ):
                for media in node.get("Media") or []:
                    if not isinstance(media, dict):
                        continue
                    bsd = media.get("bsd_name")
                    if not isinstance(bsd, str) or not bsd.startswith("disk"):
                        continue
                    mounts = tuple(
                        v["mount_point"]
                        for v in media.get("volumes") or []
                        if isinstance(v, dict) and isinstance(v.get("mount_point"), str) and v.get("mount_point")
                    )
                    if bsd not in found:
                        found[bsd] = VirtualCdDisk(
                            device_identifier=bsd,
                            media_name=str(media.get("_name") or ""),
                            mount_points=mounts,
                        )
            for value in node.values():
                visit(value)
        elif isinstance(node, list):
            for value in node:
                visit(value)

    visit(payload)
    return tuple(sorted(found.values(), key=lambda d: d.device_identifier))


def discover_virtual_cds(
    profile: SwitchProfile = HUAWEI_ZEROCD_PROFILE, runner: _RUNNER = subprocess.run
) -> tuple[VirtualCdDisk, ...]:
    try:
        proc = runner(
            ["system_profiler", "-json", "SPUSBDataType"],
            capture_output=True,
            text=True,
            timeout=30,
        )
    except Exception as exc:
        raise SwitchError(f"could not enumerate USB storage: {exc}") from exc
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout or "").strip()
        raise SwitchError(f"system_profiler failed ({proc.returncode}): {detail}")
    try:
        payload = json.loads(proc.stdout)
    except json.JSONDecodeError as exc:
        raise SwitchError(f"could not parse system_profiler JSON: {exc}") from exc
    return parse_system_profiler_usb(payload, profile)


def eject_virtual_cds(
    disks: tuple[VirtualCdDisk, ...],
    *,
    runner: _RUNNER = subprocess.run,
    is_mounted: Callable[[str], bool] = os.path.ismount,
    sleep: Callable[[float], None] = time.sleep,
) -> tuple[str, ...]:
    ejected: list[str] = []
    for disk in disks:
        try:
            proc = runner(
                ["diskutil", "eject", f"/dev/{disk.device_identifier}"],
                capture_output=True,
                text=True,
                timeout=30,
            )
        except Exception as exc:
            raise SwitchError(f"failed to eject /dev/{disk.device_identifier}: {exc}") from exc
        if proc.returncode != 0:
            detail = (proc.stderr or proc.stdout or "").strip()
            raise SwitchError(f"failed to eject /dev/{disk.device_identifier}: {detail}")
        for _ in range(20):
            if not any(is_mounted(mp) for mp in disk.mount_points):
                break
            sleep(0.1)
        else:
            raise SwitchError(f"/dev/{disk.device_identifier} is still mounted after eject")
        ejected.append(disk.device_identifier)
    return tuple(ejected)


def _interface_signature(info: DeviceInfo) -> list[dict[str, Any]]:
    signature = []
    for config in info.configurations:
        for intf in config.interfaces:
            signature.append(
                {
                    "configuration": config.value,
                    "interface": intf.number,
                    "class": intf.class_code,
                    "subclass": intf.subclass,
                    "protocol": intf.protocol,
                    "endpoints": [
                        {
                            "address": ep.address,
                            "type": ep.transfer_type,
                            "max_packet_size": ep.max_packet_size,
                        }
                        for ep in intf.endpoints
                    ],
                }
            )
    return signature


def compare_devices(before: DeviceInfo, after: DeviceInfo) -> dict[str, Any]:
    before_interfaces = _interface_signature(before)
    after_interfaces = _interface_signature(after)
    return {
        "before_product_id": before.descriptor.product_id,
        "after_product_id": after.descriptor.product_id,
        "product_id_changed": before.descriptor.product_id != after.descriptor.product_id,
        "interfaces_changed": before_interfaces != after_interfaces,
        "before_interfaces": before_interfaces,
        "after_interfaces": after_interfaces,
        "before_serial_present": before.serial_number is not None,
        "after_serial_present": after.serial_number is not None,
    }


def device_snapshot(info: DeviceInfo) -> dict[str, Any]:
    s = info.summary
    d = info.descriptor
    return {
        "summary": {
            "bus": s.bus,
            "address": s.address,
            "port_numbers": list(s.port_numbers),
            "vendor_id": s.vendor_id,
            "product_id": s.product_id,
            "speed": s.speed,
        },
        "descriptor": {
            "bcd_usb": d.bcd_usb,
            "device_class": d.device_class,
            "device_subclass": d.device_subclass,
            "device_protocol": d.device_protocol,
            "max_packet_size0": d.max_packet_size0,
            "vendor_id": d.vendor_id,
            "product_id": d.product_id,
            "bcd_device": d.bcd_device,
            "num_configurations": d.num_configurations,
        },
        "manufacturer": info.manufacturer,
        "product": info.product,
        "serial_present": info.serial_number is not None,
        "configurations": [
            {
                "value": c.value,
                "attributes": c.attributes,
                "max_power_ma": c.max_power_ma,
                "interfaces": [
                    {
                        "number": i.number,
                        "alternate_setting": i.alternate_setting,
                        "class": i.class_code,
                        "subclass": i.subclass,
                        "protocol": i.protocol,
                        "endpoints": [
                            {
                                "address": e.address,
                                "attributes": e.attributes,
                                "transfer_type": e.transfer_type,
                                "max_packet_size": e.max_packet_size,
                                "interval": e.interval,
                            }
                            for e in i.endpoints
                        ],
                    }
                    for i in c.interfaces
                ],
            }
            for c in info.configurations
        ],
    }


def parse_helper_output(stdout: str) -> dict[str, Any]:
    for line in reversed(stdout.splitlines()):
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            data = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(data, dict) and "result" in data:
            return data
    raise SwitchError("capture helper returned no JSON result")


def append_event_log(path: Path, record: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    line = json.dumps(record, sort_keys=True) + "\n"
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
    try:
        os.write(fd, line.encode("utf-8"))
    finally:
        os.close(fd)


class ModeSwitcher:
    """Controlled mode switch: validate, eject CD, run root helper, verify re-enumeration."""

    def __init__(
        self,
        backend: UsbBackend,
        *,
        profile: SwitchProfile = HUAWEI_ZEROCD_PROFILE,
        helper_path: Path = DEFAULT_HELPER,
        event_log: Path = DEFAULT_EVENT_LOG,
        runner: _RUNNER = subprocess.run,
        cd_discoverer: Callable[[], tuple[VirtualCdDisk, ...]] | None = None,
        is_mounted: Callable[[str], bool] = os.path.ismount,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
        allow_admin_prompt: bool = False,
    ) -> None:
        self._backend = backend
        self._profile = profile
        self._helper_path = helper_path
        self._event_log = event_log
        self._runner = runner
        self._cd_discoverer = cd_discoverer or (lambda: discover_virtual_cds(profile, runner))
        self._is_mounted = is_mounted
        self._clock = clock
        self._sleep = sleep
        self._allow_admin_prompt = allow_admin_prompt

    def plan(self) -> SwitchPlan:
        all_vendor = self._backend.list_devices(self._profile.vendor_id)
        already_switched = [
            d
            for d in all_vendor
            if d.vendor_id == self._profile.vendor_id and d.product_id in self._profile.target_product_ids
        ]
        summaries = [
            d
            for d in all_vendor
            if d.vendor_id == self._profile.vendor_id and d.product_id == self._profile.product_id
        ]
        if not summaries:
            if already_switched:
                pids = ", ".join(f"{d.vendor_id:04x}:{d.product_id:04x}" for d in already_switched)
                raise SwitchError(
                    f"device is already in switched modem mode ({pids}); ZeroCD switch is not needed"
                )
            raise SwitchError(
                f"no ZeroCD device {self._profile.vendor_id:04x}:{self._profile.product_id:04x} found; "
                "it may already be switched or detached"
            )
        if len(summaries) > 1:
            locations = ", ".join(f"bus {d.bus:03d} addr {d.address}" for d in summaries)
            raise SwitchError(f"multiple ZeroCD devices found ({locations}); refusing to guess")
        summary = summaries[0]
        info = self._backend.inspect(summary)
        validate_profile(info, self._profile)
        if not self._helper_path.is_file() or not os.access(self._helper_path, os.X_OK):
            raise SwitchError(
                f"capture helper missing or not executable: {self._helper_path}; "
                "build it with scripts/build-capture-helper.sh"
            )
        virtual_cds = tuple(self._cd_discoverer())
        return SwitchPlan(
            profile=self._profile,
            summary=summary,
            info=info,
            virtual_cds=virtual_cds,
            helper_path=self._helper_path,
            event_log=self._event_log,
        )

    def confirm(self, *, timeout: float = 20.0, poll_interval: float = 0.25) -> SwitchOutcome:
        plan = self.plan()
        started = self._clock()
        helper_result: dict[str, Any] | None = None
        ejected: tuple[str, ...] = ()
        after: DeviceInfo | None = None
        privilege: str | None = None
        stage = "privilege"
        error: str | None = None
        try:
            privilege = self._privilege_mode()
            stage = "eject"
            if plan.virtual_cds:
                ejected = eject_virtual_cds(
                    plan.virtual_cds,
                    runner=self._runner,
                    is_mounted=self._is_mounted,
                    sleep=self._sleep,
                )
            stage = "helper"
            helper_result = self._invoke_helper(plan.helper_path, privilege)
            if helper_result.get("result") == "error" and not (
                helper_result.get("transfer_attempted") or helper_result.get("timed_out")
            ):
                raise SwitchError(
                    f"capture helper failed at stage {helper_result.get('stage', 'unknown')}: "
                    f"{helper_result.get('error', 'unknown error')}"
                )
            stage = "wait"
            after = self._wait_for_target(plan, timeout, poll_interval)
            if after is None:
                raise SwitchError(
                    f"no verified re-enumeration as a documented target PID within {timeout:g}s "
                    f"(allowed: {', '.join(f'{p:04x}' for p in plan.profile.target_product_ids)})"
                )
            stage = "verify"
            if (
                after.descriptor.vendor_id != plan.profile.vendor_id
                or after.descriptor.product_id not in plan.profile.target_product_ids
                or after.descriptor.product_id != after.summary.product_id
            ):
                raise SwitchError("post-switch identity did not match the documented target set")
        except SwitchError as exc:
            error = str(exc)
        elapsed = self._clock() - started
        if error is not None:
            outcome = SwitchOutcome(
                ok=False,
                stage=stage,
                message=error,
                before=plan.info,
                after=after,
                helper=helper_result,
                ejected=ejected,
                elapsed_s=elapsed,
                comparison=compare_devices(plan.info, after) if after is not None else None,
                log_path=str(plan.event_log),
                privilege=privilege,
            )
        else:
            assert after is not None
            outcome = SwitchOutcome(
                ok=True,
                stage="confirmed",
                message="new USB device observed and verified",
                before=plan.info,
                after=after,
                helper=helper_result,
                ejected=ejected,
                elapsed_s=elapsed,
                comparison=compare_devices(plan.info, after),
                log_path=str(plan.event_log),
                privilege=privilege,
            )
        record = self._event_record(plan, outcome)
        try:
            append_event_log(plan.event_log, record)
        except OSError as exc:
            outcome = replace(outcome, log_error=str(exc))
        return outcome

    def _privilege_mode(self) -> str:
        sudo_detail = ""
        try:
            proc = self._runner(["sudo", "-n", "true"], capture_output=True, text=True, timeout=10)
            if proc.returncode == 0:
                return "sudo"
            sudo_detail = (proc.stderr or proc.stdout or "").strip()
        except Exception as exc:
            sudo_detail = str(exc)
        if self._allow_admin_prompt:
            return "osascript"
        raise SwitchError(
            "root authorization is required for the capture helper and sudo -n failed "
            f"({sudo_detail or 'no detail'}); run 'sudo -v' in a terminal and retry"
        )

    @staticmethod
    def _applescript_admin_command(helper_path: Path) -> str:
        escaped = str(helper_path).replace("\\", "\\\\").replace('"', '\\"')
        return f'do shell script quoted form of "{escaped}" with administrator privileges'

    def _invoke_helper(self, helper_path: Path, privilege: str) -> dict[str, Any]:
        if privilege == "sudo":
            argv = ["sudo", "-n", str(helper_path)]
        elif privilege == "osascript":
            argv = ["osascript", "-e", self._applescript_admin_command(helper_path)]
        else:
            return {"result": "error", "stage": "privilege", "error": f"unknown privilege mode {privilege!r}"}
        try:
            proc = self._runner(argv, capture_output=True, text=True, timeout=120)
        except subprocess.TimeoutExpired:
            return {
                "result": "error",
                "stage": "helper_timeout",
                "error": "capture helper timed out",
                "timed_out": True,
            }
        except Exception as exc:
            return {"result": "error", "stage": "helper_exec", "error": str(exc)}
        try:
            data = parse_helper_output(proc.stdout)
        except SwitchError:
            detail = (proc.stderr or proc.stdout or "").strip()
            return {
                "result": "error",
                "stage": "helper_output",
                "error": detail[:500] or "capture helper returned no JSON result",
                "exit_code": proc.returncode,
            }
        data["exit_code"] = proc.returncode
        return data

    def _wait_for_target(self, plan: SwitchPlan, timeout: float, poll_interval: float) -> DeviceInfo | None:
        deadline = self._clock() + timeout
        key = plan.summary.location_key
        while True:
            try:
                devices = self._backend.list_devices(plan.profile.vendor_id)
            except Exception:
                devices = []
            for candidate in devices:
                if (
                    candidate.vendor_id != plan.profile.vendor_id
                    or candidate.product_id not in plan.profile.target_product_ids
                    or candidate.location_key != key
                ):
                    continue
                try:
                    info = self._backend.inspect(candidate)
                except Exception:
                    continue
                if info.descriptor.product_id == candidate.product_id:
                    return info
            remaining = deadline - self._clock()
            if remaining <= 0:
                return None
            self._sleep(min(poll_interval, remaining))

    def _event_record(self, plan: SwitchPlan, outcome: SwitchOutcome) -> dict[str, Any]:
        return {
            "timestamp": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
            "kind": "usb_mode_switch",
            "profile": plan.profile.name,
            "source": plan.profile.source,
            "message_hex": plan.profile.message.hex(),
            "outcome": "confirmed" if outcome.ok else "failed",
            "stage": outcome.stage,
            "message": outcome.message,
            "privilege": outcome.privilege,
            "target_pid_allowed": (
                outcome.after is not None
                and outcome.after.descriptor.product_id in plan.profile.target_product_ids
            ),
            "elapsed_s": round(outcome.elapsed_s, 3),
            "ejected_disks": list(outcome.ejected),
            "before": device_snapshot(plan.info),
            "after": device_snapshot(outcome.after) if outcome.after is not None else None,
            "comparison": outcome.comparison,
            "helper": outcome.helper,
        }

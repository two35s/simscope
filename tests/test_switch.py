import json
import stat
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest

from simscope.usb.descriptors import parse_configuration_descriptor, parse_device_descriptor
from simscope.usb.models import (
    ConfigurationInfo,
    DeviceInfo,
    DeviceSummary,
    EndpointInfo,
    InterfaceInfo,
)
from simscope.usb.switch import (
    HUAWEI_ZEROCD_PROFILE,
    ModeSwitcher,
    SwitchError,
    SwitchProfileError,
    VirtualCdDisk,
    discover_virtual_cds,
    parse_helper_output,
    parse_system_profiler_usb,
    validate_profile,
)

DEVICE_HEX = "1201000200000040d1124614000003020001"
CONFIG_HEX = (
    "09023700020101e0fa0904000002080650000705810200020007050102000200"
    "0904010002080650000705020200020007058202000200"
)
DEVICE_DESC = parse_device_descriptor(bytes.fromhex(DEVICE_HEX))
CONFIG_DESC = parse_configuration_descriptor(bytes.fromhex(CONFIG_HEX))
DISK = VirtualCdDisk("disk2", "Mass Storage", ("/Volumes/Internet Mobile",))


def summary(address=4, ports=(2,), pid=0x1446, vid=0x12D1, bus=20, speed=3):
    return DeviceSummary(bus=bus, address=address, port_numbers=ports, vendor_id=vid, product_id=pid, speed=speed)


def zero_info(device_summary=None):
    if device_summary is None:
        device_summary = summary()
    return DeviceInfo(
        summary=device_summary,
        descriptor=DEVICE_DESC,
        manufacturer="HUAWEI Technology",
        product="HUAWEI Mobile",
        serial_number=None,
        configurations=(CONFIG_DESC,),
        raw_device_descriptor=DEVICE_HEX,
        raw_configuration_descriptors=(CONFIG_HEX,),
    )


def target_info(device_summary=None, pid=0x1506):
    if device_summary is None:
        device_summary = summary(address=6, pid=pid)
    config = ConfigurationInfo(
        value=2,
        attributes=0x80,
        max_power_ma=500,
        interfaces=(
            InterfaceInfo(
                0, 0, 0xFF, 0xFF, 0xFF,
                (EndpointInfo(0x81, 2, 512, 0), EndpointInfo(0x01, 2, 512, 0)),
            ),
            InterfaceInfo(
                1, 0, 0x02, 0x02, 0x01,
                (EndpointInfo(0x82, 2, 512, 0), EndpointInfo(0x02, 2, 512, 0)),
            ),
        ),
    )
    return DeviceInfo(
        summary=device_summary,
        descriptor=replace(DEVICE_DESC, product_id=pid),
        manufacturer="HUAWEI Technology",
        product="HUAWEI Mobile",
        serial_number="sensitive-serial-value",
        configurations=(config,),
        raw_device_descriptor="",
        raw_configuration_descriptors=("",),
    )


class FakeSwitchBackend:
    def __init__(self):
        self.devices = []
        self.infos = {}

    def add(self, device_summary, info):
        self.devices = [
            d for d in self.devices if d.location_key != device_summary.location_key
        ]
        self.devices.append(device_summary)
        self.infos[(device_summary.vendor_id, device_summary.product_id, device_summary.bus, device_summary.address)] = info

    def list_devices(self, vendor_id=None):
        return [d for d in self.devices if vendor_id is None or d.vendor_id == vendor_id]

    def inspect(self, device_summary):
        key = (
            device_summary.vendor_id,
            device_summary.product_id,
            device_summary.bus,
            device_summary.address,
        )
        if key not in self.infos:
            raise LookupError("device gone")
        return self.infos[key]


class FakeRunner:
    def __init__(
        self,
        *,
        sudo_rc=0,
        eject_rc=0,
        helper_result=None,
        on_helper=None,
    ):
        self.calls = []
        self.sudo_rc = sudo_rc
        self.eject_rc = eject_rc
        self.helper_result = helper_result or {
            "result": "message_sent",
            "stage": "send",
            "capture_acquired": True,
            "transfer_attempted": True,
            "send_ok": True,
            "bytes_transferred": 31,
            "message_hex": HUAWEI_ZEROCD_PROFILE.message.hex(),
            "profile": HUAWEI_ZEROCD_PROFILE.name,
        }
        self.on_helper = on_helper

    def __call__(self, argv, **kwargs):
        argv = list(argv)
        self.calls.append(argv)
        if argv == ["sudo", "-n", "true"]:
            if self.sudo_rc == 0:
                return SimpleNamespace(returncode=0, stdout="", stderr="")
            return SimpleNamespace(returncode=1, stdout="", stderr="sudo: a password is required")
        if argv[0] == "diskutil":
            if self.eject_rc == 0:
                return SimpleNamespace(returncode=0, stdout="", stderr="")
            return SimpleNamespace(returncode=1, stdout="", stderr="could not unmount")
        if argv[0] == "osascript":
            if self.sudo_rc != 0 and self.on_helper:
                self.on_helper()
            return SimpleNamespace(
                returncode=0,
                stdout=json.dumps(self.helper_result) + "\n",
                stderr="",
            )
        if argv[:2] == ["sudo", "-n"]:
            if self.on_helper:
                self.on_helper()
            return SimpleNamespace(
                returncode=0,
                stdout=json.dumps(self.helper_result) + "\n",
                stderr="",
            )
        raise AssertionError(f"unexpected command: {argv}")


def make_helper(tmp_path: Path) -> Path:
    helper = tmp_path / "usb_capture_switch"
    helper.write_text("#!/bin/sh\nexit 0\n")
    helper.chmod(0o755)
    return helper


def make_switcher(backend, runner, tmp_path, **kwargs):
    return ModeSwitcher(
        backend,
        helper_path=kwargs.pop("helper_path", make_helper(tmp_path)),
        event_log=kwargs.pop("event_log", tmp_path / "events.jsonl"),
        runner=runner,
        cd_discoverer=kwargs.pop("cd_discoverer", lambda: (DISK,)),
        is_mounted=kwargs.pop("is_mounted", lambda path: False),
        **kwargs,
    )


def test_profile_validation_accepts_captured_zerocd_and_rejects_tampering():
    validate_profile(zero_info())

    with pytest.raises(SwitchProfileError, match="requires 12d1:1446"):
        validate_profile(target_info(pid=0x1001))

    config = replace(CONFIG_DESC, value=2)
    with pytest.raises(SwitchProfileError, match="configuration 1"):
        validate_profile(replace(zero_info(), configurations=(config,)))

    bad_intf = replace(CONFIG_DESC.interfaces[0], endpoints=(EndpointInfo(0x81, 2, 64, 0), EndpointInfo(0x01, 2, 512, 0)))
    bad_config = replace(
        CONFIG_DESC,
        interfaces=(bad_intf, CONFIG_DESC.interfaces[1]),
    )
    with pytest.raises(SwitchProfileError, match="endpoints"):
        validate_profile(replace(zero_info(), configurations=(bad_config,)))

    wrong_class = replace(CONFIG_DESC.interfaces[0], class_code=0xFF)
    with pytest.raises(SwitchProfileError, match="Mass Storage"):
        validate_profile(
            replace(zero_info(), configurations=(replace(CONFIG_DESC, interfaces=(wrong_class, CONFIG_DESC.interfaces[1])),))
        )

    with pytest.raises(SwitchProfileError, match="2 interfaces"):
        validate_profile(
            replace(zero_info(), configurations=(replace(CONFIG_DESC, interfaces=CONFIG_DESC.interfaces[:1]),))
        )


def test_dry_run_plan_does_not_call_runner_eject_or_write_log(tmp_path):
    backend = FakeSwitchBackend()
    zero = summary()
    backend.add(zero, zero_info(zero))
    calls = []

    def fail_runner(argv, **kwargs):
        calls.append(argv)
        raise AssertionError("dry-run must not execute any command")

    log = tmp_path / "events.jsonl"
    switcher = make_switcher(backend, fail_runner, tmp_path, event_log=log)
    plan = switcher.plan()

    assert plan.profile is HUAWEI_ZEROCD_PROFILE
    assert plan.summary == zero
    assert plan.virtual_cds == (DISK,)
    assert plan.helper_path.is_file()
    assert plan.event_log == log
    assert calls == []
    assert not log.exists()


def test_plan_rejects_missing_or_multiple_or_non_zerocd_devices(tmp_path):
    empty = ModeSwitcher(
        FakeSwitchBackend(), helper_path=make_helper(tmp_path), event_log=tmp_path / "e.jsonl",
        cd_discoverer=lambda: (), runner=FakeRunner(),
    )
    with pytest.raises(SwitchError, match="no ZeroCD device"):
        empty.plan()

    backend = FakeSwitchBackend()
    first = summary(address=4)
    second = summary(address=5, ports=(3,))
    backend.add(first, zero_info(first))
    backend.add(second, zero_info(second))
    multiple = ModeSwitcher(
        backend, helper_path=make_helper(tmp_path), event_log=tmp_path / "e.jsonl",
        cd_discoverer=lambda: (), runner=FakeRunner(),
    )
    with pytest.raises(SwitchError, match="multiple ZeroCD devices"):
        multiple.plan()

    other = FakeSwitchBackend()
    other_summary = summary(pid=0x9999)
    other.add(other_summary, target_info(other_summary, pid=0x9999))
    wrong = ModeSwitcher(
        other, helper_path=make_helper(tmp_path), event_log=tmp_path / "e.jsonl",
        cd_discoverer=lambda: (), runner=FakeRunner(),
    )
    with pytest.raises(SwitchError, match="no ZeroCD device"):
        wrong.plan()


def test_confirm_happy_path_ejects_sends_verifies_and_logs(tmp_path):
    backend = FakeSwitchBackend()
    zero = summary()
    backend.add(zero, zero_info(zero))
    target_summary = summary(address=9, pid=0x1506)
    target = target_info(target_summary, pid=0x1506)
    runner = FakeRunner(on_helper=lambda: backend.add(target_summary, target))
    log = tmp_path / "state" / "events.jsonl"
    helper = make_helper(tmp_path)
    switcher = make_switcher(backend, runner, tmp_path, helper_path=helper, event_log=log)

    outcome = switcher.confirm(timeout=1.0, poll_interval=0.01)

    assert outcome.ok is True
    assert outcome.stage == "confirmed"
    assert outcome.after is not None
    assert outcome.after.descriptor.product_id == 0x1506
    assert outcome.ejected == ("disk2",)
    assert outcome.helper["send_ok"] is True
    assert outcome.helper["bytes_transferred"] == 31
    assert outcome.log_error is None
    assert runner.calls == [
        ["sudo", "-n", "true"],
        ["diskutil", "eject", "/dev/disk2"],
        ["sudo", "-n", str(helper)],
    ]
    assert outcome.comparison["product_id_changed"] is True
    assert outcome.comparison["interfaces_changed"] is True
    assert outcome.comparison["after_serial_present"] is True

    assert log.is_file()
    assert stat.S_IMODE(log.stat().st_mode) == 0o600
    raw_log = log.read_text()
    assert "sensitive-serial-value" not in raw_log
    record = json.loads(raw_log.strip())
    assert record["kind"] == "usb_mode_switch"
    assert record["outcome"] == "confirmed"
    assert record["profile"] == "huawei-zerocd-12d1-1446"
    assert record["message_hex"] == HUAWEI_ZEROCD_PROFILE.message.hex()
    assert record["target_pid_allowed"] is True
    assert record["before"]["descriptor"]["product_id"] == 0x1446
    assert record["after"]["descriptor"]["product_id"] == 0x1506
    assert record["after"]["serial_present"] is True
    assert record["ejected_disks"] == ["disk2"]


def test_confirm_sudo_unavailable_fails_before_eject_or_helper(tmp_path):
    backend = FakeSwitchBackend()
    zero = summary()
    backend.add(zero, zero_info(zero))
    runner = FakeRunner(sudo_rc=1)
    log = tmp_path / "events.jsonl"
    switcher = make_switcher(backend, runner, tmp_path, event_log=log, allow_admin_prompt=False)

    outcome = switcher.confirm(timeout=0.5)

    assert outcome.ok is False
    assert outcome.stage == "privilege"
    assert "sudo -v" in outcome.message
    assert runner.calls == [["sudo", "-n", "true"]]
    assert outcome.helper is None
    record = json.loads(log.read_text().splitlines()[-1])
    assert record["outcome"] == "failed"
    assert record["stage"] == "privilege"


def test_confirm_uses_native_admin_prompt_when_sudo_not_cached(tmp_path):
    backend = FakeSwitchBackend()
    zero = summary()
    backend.add(zero, zero_info(zero))
    target_summary = summary(address=9, pid=0x1506)
    target = target_info(target_summary, pid=0x1506)
    runner = FakeRunner(sudo_rc=1, on_helper=lambda: backend.add(target_summary, target))
    log = tmp_path / "events.jsonl"
    helper = make_helper(tmp_path)
    switcher = make_switcher(
        backend, runner, tmp_path, helper_path=helper, event_log=log, allow_admin_prompt=True
    )

    outcome = switcher.confirm(timeout=1.0, poll_interval=0.01)

    assert outcome.ok is True
    assert outcome.privilege == "osascript"
    assert runner.calls[0] == ["sudo", "-n", "true"]
    assert runner.calls[1] == ["diskutil", "eject", "/dev/disk2"]
    assert runner.calls[2][0] == "osascript"
    assert runner.calls[2][1] == "-e"
    assert str(helper) in runner.calls[2][2]
    assert "with administrator privileges" in runner.calls[2][2]
    assert json.loads(log.read_text().splitlines()[-1])["privilege"] == "osascript"


def test_confirm_eject_failure_aborts_before_helper(tmp_path):
    backend = FakeSwitchBackend()
    zero = summary()
    backend.add(zero, zero_info(zero))
    runner = FakeRunner(eject_rc=1)
    log = tmp_path / "events.jsonl"
    switcher = make_switcher(backend, runner, tmp_path, event_log=log)

    outcome = switcher.confirm(timeout=0.5)

    assert outcome.ok is False
    assert outcome.stage == "eject"
    assert "could not unmount" in outcome.message
    assert runner.calls == [["sudo", "-n", "true"], ["diskutil", "eject", "/dev/disk2"]]
    assert outcome.helper is None
    assert json.loads(log.read_text().splitlines()[-1])["outcome"] == "failed"


def test_confirm_helper_denied_before_send_fails_without_waiting(tmp_path):
    backend = FakeSwitchBackend()
    zero = summary()
    backend.add(zero, zero_info(zero))
    runner = FakeRunner(
        helper_result={
            "result": "error",
            "stage": "capture",
            "capture_acquired": False,
            "error": "capture denied",
        }
    )
    log = tmp_path / "events.jsonl"
    switcher = make_switcher(backend, runner, tmp_path, event_log=log)

    outcome = switcher.confirm(timeout=5.0, poll_interval=0.01)

    assert outcome.ok is False
    assert outcome.stage == "helper"
    assert "capture denied" in outcome.message
    assert outcome.elapsed_s < 1.0
    assert outcome.after is None


def test_confirm_send_failure_without_reenumeration_is_not_success(tmp_path):
    backend = FakeSwitchBackend()
    zero = summary()
    backend.add(zero, zero_info(zero))
    runner = FakeRunner(
        helper_result={
            "result": "message_attempted",
            "stage": "send",
            "capture_acquired": True,
            "transfer_attempted": True,
            "send_ok": False,
            "bytes_transferred": 0,
            "error": "stall",
        }
    )
    log = tmp_path / "events.jsonl"
    switcher = make_switcher(backend, runner, tmp_path, event_log=log)

    outcome = switcher.confirm(timeout=0.05, poll_interval=0.01)

    assert outcome.ok is False
    assert outcome.stage == "wait"
    assert outcome.after is None
    record = json.loads(log.read_text().splitlines()[-1])
    assert record["outcome"] == "failed"
    assert record["after"] is None
    assert record["helper"]["send_ok"] is False


def test_confirm_rejects_reenumeration_to_pid_outside_documented_target_list(tmp_path):
    backend = FakeSwitchBackend()
    zero = summary()
    backend.add(zero, zero_info(zero))
    unexpected_summary = summary(address=7, pid=0x1C05)
    unexpected = target_info(unexpected_summary, pid=0x1C05)
    runner = FakeRunner(on_helper=lambda: backend.add(unexpected_summary, unexpected))
    log = tmp_path / "events.jsonl"
    switcher = make_switcher(backend, runner, tmp_path, event_log=log)

    outcome = switcher.confirm(timeout=0.05, poll_interval=0.01)

    assert outcome.ok is False
    assert outcome.stage == "wait"
    assert outcome.after is None
    assert json.loads(log.read_text().splitlines()[-1])["target_pid_allowed"] is False


def test_confirm_does_not_require_cd_when_no_virtual_cd_mounted(tmp_path):
    backend = FakeSwitchBackend()
    zero = summary()
    backend.add(zero, zero_info(zero))
    target_summary = summary(address=9, pid=0x1001)
    target = target_info(target_summary, pid=0x1001)
    runner = FakeRunner(on_helper=lambda: backend.add(target_summary, target))
    switcher = make_switcher(backend, runner, tmp_path, cd_discoverer=lambda: ())

    outcome = switcher.confirm(timeout=1.0, poll_interval=0.01)

    assert outcome.ok is True
    assert outcome.ejected == ()
    assert [call[0] for call in runner.calls] == ["sudo", "sudo"]


def test_parse_system_profiler_finds_matching_usb_virtual_cd_only():
    payload = {
        "SPUSBDataType": [
            {
                "_items": [
                    {
                        "_name": "HUAWEI Mobile",
                        "vendor_id": "0x12d1  (Huawei Technologies Co., Ltd.)",
                        "product_id": "0x1446",
                        "Media": [
                            {
                                "_name": "Mass Storage",
                                "bsd_name": "disk2",
                                "volumes": [
                                    {"_name": "Internet Mobile", "bsd_name": "disk2s0s2", "mount_point": "/Volumes/Internet Mobile"}
                                ],
                            }
                        ],
                    },
                    {
                        "_name": "Other disk",
                        "vendor_id": "0x1234",
                        "product_id": "0x1446",
                        "Media": [{"_name": "Mass Storage", "bsd_name": "disk9", "volumes": []}],
                    },
                ]
            }
        ]
    }
    assert parse_system_profiler_usb(payload) == (DISK,)
    assert parse_system_profiler_usb({}) == ()


def test_discover_virtual_cds_surfaces_command_and_json_failures():
    def failing_runner(argv, **kwargs):
        return SimpleNamespace(returncode=1, stdout="", stderr="profiler failed")

    with pytest.raises(SwitchError, match="system_profiler failed"):
        discover_virtual_cds(runner=failing_runner)

    def bad_json_runner(argv, **kwargs):
        return SimpleNamespace(returncode=0, stdout="not json", stderr="")

    with pytest.raises(SwitchError, match="parse system_profiler JSON"):
        discover_virtual_cds(runner=bad_json_runner)


def test_helper_message_matches_shared_profile_message():
    source = (
        Path(__file__).resolve().parent.parent / "simscope" / "native" / "usb_capture_switch.m"
    ).read_text()
    block = source.split("kMessage[31] = {", 1)[1].split("};", 1)[0]
    helper_bytes = bytes(int(token.strip(), 16) for token in block.replace("\n", "").split(",") if token.strip())
    assert len(helper_bytes) == 31
    assert helper_bytes == HUAWEI_ZEROCD_PROFILE.message
    assert HUAWEI_ZEROCD_PROFILE.message.hex() in source
    assert len(HUAWEI_ZEROCD_PROFILE.target_product_ids) == 17
    assert 0x1003 in HUAWEI_ZEROCD_PROFILE.target_product_ids
    assert 0x1506 in HUAWEI_ZEROCD_PROFILE.target_product_ids
    assert 0x1C05 not in HUAWEI_ZEROCD_PROFILE.target_product_ids


def test_parse_helper_output_ignores_noise_and_requires_result_key():
    assert parse_helper_output('noise\n{"result":"message_sent"}\n') == {"result": "message_sent"}
    with pytest.raises(SwitchError, match="no JSON result"):
        parse_helper_output("just text")
    with pytest.raises(SwitchError, match="no JSON result"):
        parse_helper_output('{"not_result": true}')


def test_cli_switch_requires_exactly_one_mode_flag():
    from typer.testing import CliRunner

    from simscope.cli import app

    runner = CliRunner()
    result = runner.invoke(app, ["usb", "switch"])
    assert result.exit_code == 2
    result = runner.invoke(app, ["usb", "switch", "--dry-run", "--confirm"])
    assert result.exit_code == 2


def test_1446_to_1003_transition_and_already_switched_guard(tmp_path):
    backend = FakeSwitchBackend()
    zero = summary()
    backend.add(zero, zero_info(zero))
    target_summary = summary(address=4, pid=0x1003)
    target = target_info(target_summary, pid=0x1003)
    runner = FakeRunner(on_helper=lambda: backend.add(target_summary, target))
    switcher = make_switcher(backend, runner, tmp_path)

    outcome = switcher.confirm(timeout=1.0, poll_interval=0.01)
    assert outcome.ok is True
    assert outcome.after is not None
    assert outcome.after.descriptor.product_id == 0x1003

    # Once settled on 12d1:1003, plan() must refuse repeated ZeroCD switching
    backend.devices = [target_summary]
    with pytest.raises(SwitchError, match="already in switched modem mode"):
        switcher.plan()


def test_disable_libusb_exit_detaches_finalizer(monkeypatch):
    from usb.backend import libusb1

    from simscope.usb.libusb_backend import disable_libusb_exit

    class FakeFinalizer:
        def __init__(self):
            self.detached = False

        def detach(self):
            self.detached = True

    fake = FakeFinalizer()
    monkeypatch.setattr(libusb1, "_lib_object", SimpleNamespace(_finalizer=fake), raising=False)
    assert disable_libusb_exit() is True
    assert fake.detached is True


def test_disable_libusb_exit_tolerates_missing_backend(monkeypatch):
    from usb.backend import libusb1

    from simscope.usb.libusb_backend import disable_libusb_exit

    monkeypatch.setattr(libusb1, "_lib_object", None, raising=False)
    assert disable_libusb_exit() is False


def test_cli_switch_calls_disable_libusb_exit_on_error(monkeypatch):
    from typer.testing import CliRunner

    from simscope import cli

    called = []

    class FailingSwitcher:
        def __init__(self, *args, **kwargs):
            pass

        def plan(self):
            raise SwitchError("no device")

    monkeypatch.setattr(cli, "ModeSwitcher", FailingSwitcher)
    monkeypatch.setattr(cli, "disable_libusb_exit", lambda: called.append(True))
    result = CliRunner().invoke(cli.app, ["usb", "switch", "--dry-run"])
    assert result.exit_code == 1
    assert called == [True]


def test_cli_switch_timeout_default_is_60_seconds():
    from typer.testing import CliRunner

    from simscope.cli import app

    result = CliRunner().invoke(app, ["usb", "switch", "--help"])
    assert result.exit_code == 0
    assert "[default: 60.0]" in result.output
    assert "--timeout" in result.output

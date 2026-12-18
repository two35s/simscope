from dataclasses import replace

from simscope.usb import DeviceInfo, DeviceSummary, UsbEngine
from simscope.usb.descriptors import parse_configuration_descriptor, parse_device_descriptor
from simscope.usb.models import ConfigurationInfo, DeviceDescriptor, EndpointInfo, InterfaceInfo

DEVICE_DESC = parse_device_descriptor(bytes.fromhex("1201000200000040d1124614000003020001"))
CONFIG_DESC = parse_configuration_descriptor(
    bytes.fromhex(
        "09023700020101e0fa0904000002080650000705810200020007050102000200"
        "0904010002080650000705020200020007058202000200"
    )
)


def summary(address=4, ports=(2,), pid=0x1446, vid=0x12D1, bus=20):
    return DeviceSummary(bus=bus, address=address, port_numbers=ports, vendor_id=vid, product_id=pid, speed=3)


def info_for(device_summary, pid=None):
    descriptor = replace(DEVICE_DESC, product_id=pid) if pid is not None else DEVICE_DESC
    return DeviceInfo(
        summary=device_summary,
        descriptor=descriptor,
        manufacturer="HUAWEI Technology",
        product="HUAWEI Mobile",
        serial_number=None,
        configurations=(CONFIG_DESC,),
        raw_device_descriptor="",
        raw_configuration_descriptors=("",),
    )


class FakeBackend:
    def __init__(self, devices):
        self.devices = list(devices)

    def list_devices(self, vendor_id=None):
        return [d for d in self.devices if vendor_id is None or d.vendor_id == vendor_id]

    def inspect(self, device_summary):
        return info_for(device_summary)


def test_discover_filters_by_vendor():
    huawei, other = summary(), summary(vid=0x1234, pid=0x0001)
    engine = UsbEngine(FakeBackend([huawei, other]))
    assert engine.discover() == [huawei]


def test_identify_zerocd_from_interfaces():
    engine = UsbEngine(FakeBackend([]))
    ident = engine.identify(info_for(summary()))
    assert ident.vendor == "HUAWEI"
    assert ident.mode == "zerocd"
    assert any("mass-storage" in note.lower() for note in ident.notes)


def test_identify_non_zerocd_is_not_claimed_supported():
    engine = UsbEngine(FakeBackend([]))
    ident = engine.identify(info_for(summary(pid=0x1001), pid=0x1001))
    assert ident.vendor == "HUAWEI"
    assert ident.mode == "other"
    assert any("unverified" in note for note in ident.notes)


def test_poll_reports_connect_reconnect_mode_change_and_disconnect():
    first = summary(address=4)
    backend = FakeBackend([first])
    engine = UsbEngine(backend)

    assert [e.kind for e in engine.poll()] == ["connected"]
    assert engine.poll() == []

    reconnected = summary(address=5)
    backend.devices = [reconnected]
    events = engine.poll()
    assert [(e.kind, e.device, e.previous) for e in events] == [("reconnected", reconnected, first)]

    switched = summary(address=6, pid=0x1001)
    backend.devices = [switched]
    events = engine.poll()
    assert [(e.kind, e.device, e.previous) for e in events] == [("changed", switched, reconnected)]

    backend.devices = []
    events = engine.poll()
    assert [(e.kind, e.device) for e in events] == [("disconnected", switched)]

    events = engine.poll()
    assert events == []


def test_moving_to_another_port_is_disconnect_then_connect():
    first = summary(ports=(2,))
    moved = summary(address=5, ports=(3,))
    backend = FakeBackend([first])
    engine = UsbEngine(backend)
    engine.poll()
    backend.devices = [moved]
    events = engine.poll()
    assert [(e.kind, e.device) for e in events] == [("disconnected", first), ("connected", moved)]


def test_identify_12d1_1003_modem_profile():
    s = summary(pid=0x1003)
    i0 = InterfaceInfo(
        0, 0, 0xFF, 0xFF, 0xFF,
        (EndpointInfo(0x81, 0x02, 512, 32), EndpointInfo(0x01, 0x02, 512, 32)),
    )
    i1 = InterfaceInfo(
        1, 0, 0xFF, 0xFF, 0xFF,
        (EndpointInfo(0x82, 0x02, 512, 32), EndpointInfo(0x02, 0x02, 512, 32)),
    )
    info = DeviceInfo(
        s,
        DeviceDescriptor(0x0200, 0, 0, 0, 64, 0x12D1, 0x1003, 0, 3, 2, 0, 1),
        "HUAWEI Technology",
        "HUAWEI Mobile",
        None,
        (ConfigurationInfo(1, 0xE0, 500, (i0, i1)),),
        "00",
        ("00",),
    )
    ident = UsbEngine(FakeBackend([])).identify(info)
    assert ident.vendor == "HUAWEI"
    assert ident.mode == "modem"
    assert "12d1:1003" in ident.notes[0]

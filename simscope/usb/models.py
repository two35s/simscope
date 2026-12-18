from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class DeviceDescriptor:
    bcd_usb: int
    device_class: int
    device_subclass: int
    device_protocol: int
    max_packet_size0: int
    vendor_id: int
    product_id: int
    bcd_device: int
    manufacturer_index: int
    product_index: int
    serial_index: int
    num_configurations: int


@dataclass(frozen=True)
class EndpointInfo:
    address: int
    attributes: int
    max_packet_size: int
    interval: int

    @property
    def direction(self) -> str:
        return "IN" if self.address & 0x80 else "OUT"

    @property
    def transfer_type(self) -> str:
        return ("control", "isochronous", "bulk", "interrupt")[self.attributes & 0x03]


@dataclass(frozen=True)
class InterfaceInfo:
    number: int
    alternate_setting: int
    class_code: int
    subclass: int
    protocol: int
    endpoints: tuple[EndpointInfo, ...]


@dataclass(frozen=True)
class ConfigurationInfo:
    value: int
    attributes: int
    max_power_ma: int
    interfaces: tuple[InterfaceInfo, ...]


@dataclass(frozen=True)
class DeviceSummary:
    bus: int
    address: int
    port_numbers: tuple[int, ...]
    vendor_id: int
    product_id: int
    speed: int | None = None

    @property
    def location_key(self) -> tuple:
        # Physical port survives re-enumeration and mode switches.
        return (self.bus, self.port_numbers) if self.port_numbers else (self.bus, self.address)

    @property
    def speed_label(self) -> str:
        return {1: "low", 2: "full", 3: "high", 4: "super", 5: "super+"}.get(self.speed, "unknown")


@dataclass(frozen=True)
class DeviceInfo:
    summary: DeviceSummary
    descriptor: DeviceDescriptor
    manufacturer: str | None
    product: str | None
    serial_number: str | None
    configurations: tuple[ConfigurationInfo, ...]
    raw_device_descriptor: str
    raw_configuration_descriptors: tuple[str, ...]

    @property
    def interfaces(self) -> tuple[InterfaceInfo, ...]:
        return tuple(i for c in self.configurations for i in c.interfaces)


@dataclass(frozen=True)
class Identification:
    vendor: str
    model: str
    mode: str
    notes: tuple[str, ...]


@dataclass(frozen=True)
class UsbEvent:
    kind: str  # connected | disconnected | reconnected | changed
    device: DeviceSummary
    previous: DeviceSummary | None = None

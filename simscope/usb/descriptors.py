from __future__ import annotations

from .models import ConfigurationInfo, DeviceDescriptor, EndpointInfo, InterfaceInfo


class DescriptorError(ValueError):
    pass


def _u16(raw: bytes, offset: int) -> int:
    return raw[offset] | (raw[offset + 1] << 8)


def parse_device_descriptor(raw: bytes) -> DeviceDescriptor:
    if len(raw) < 18 or raw[0] != 18 or raw[1] != 0x01:
        raise DescriptorError("not an 18-byte USB device descriptor")
    return DeviceDescriptor(
        bcd_usb=_u16(raw, 2),
        device_class=raw[4],
        device_subclass=raw[5],
        device_protocol=raw[6],
        max_packet_size0=raw[7],
        vendor_id=_u16(raw, 8),
        product_id=_u16(raw, 10),
        bcd_device=_u16(raw, 12),
        manufacturer_index=raw[14],
        product_index=raw[15],
        serial_index=raw[16],
        num_configurations=raw[17],
    )


def parse_configuration_descriptor(raw: bytes) -> ConfigurationInfo:
    if len(raw) < 9 or raw[0] < 9 or raw[1] != 0x02:
        raise DescriptorError("not a USB configuration descriptor")
    end = min(_u16(raw, 2), len(raw))
    interfaces: list[InterfaceInfo] = []
    number = alt = class_code = subclass = protocol = 0
    endpoints: list[EndpointInfo] = []
    have_interface = False
    offset = raw[0]
    while offset < end:
        length = raw[offset]
        if length < 2 or offset + length > end:
            raise DescriptorError(f"invalid descriptor length {length} at offset {offset}")
        kind = raw[offset + 1]
        if kind == 0x04:
            if length < 9:
                raise DescriptorError("short interface descriptor")
            if have_interface:
                interfaces.append(InterfaceInfo(number, alt, class_code, subclass, protocol, tuple(endpoints)))
            number, alt, class_code, subclass, protocol = (
                raw[offset + 2], raw[offset + 3], raw[offset + 5], raw[offset + 6], raw[offset + 7]
            )
            endpoints = []
            have_interface = True
        elif kind == 0x05:
            if length < 7:
                raise DescriptorError("short endpoint descriptor")
            if not have_interface:
                raise DescriptorError("endpoint descriptor before interface descriptor")
            endpoints.append(
                EndpointInfo(
                    address=raw[offset + 2],
                    attributes=raw[offset + 3],
                    max_packet_size=_u16(raw, offset + 4) & 0x07FF,
                    interval=raw[offset + 6],
                )
            )
        offset += length
    if have_interface:
        interfaces.append(InterfaceInfo(number, alt, class_code, subclass, protocol, tuple(endpoints)))
    return ConfigurationInfo(
        value=raw[5],
        attributes=raw[7],
        max_power_ma=raw[8] * 2,
        interfaces=tuple(interfaces),
    )

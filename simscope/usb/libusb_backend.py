from __future__ import annotations

import usb.core

from .descriptors import parse_configuration_descriptor, parse_device_descriptor
from .models import DeviceInfo, DeviceSummary

_GET_DESCRIPTOR = 0x06
_DEVICE_IN = 0x80
_DESCRIPTOR_DEVICE = 0x01
_DESCRIPTOR_CONFIGURATION = 0x02
_DESCRIPTOR_STRING = 0x03


def disable_libusb_exit() -> bool:
    """Stop pyusb from calling libusb_exit() at interpreter shutdown.

    On macOS, libusb_exit() can deadlock after a device detaches and re-enumerates
    (upstream libusb Darwin hotplug shutdown deadlock). The OS frees the libusb
    context when the process exits, so skipping this finalizer is safe for a CLI
    command that is about to exit.

    pyusb has no public API for this, so the lookup is guarded: if pyusb internals
    change, the function does nothing and returns False. Returns True when a
    finalizer was detached.
    """
    try:
        from usb.backend import libusb1

        backend = getattr(libusb1, "_lib_object", None)
        finalizer = getattr(backend, "_finalizer", None)
        detach = getattr(finalizer, "detach", None)
        if not callable(detach):
            return False
        detach()
        return True
    except Exception:
        return False


class LibusbBackend:
    """Read-only USB backend using libusb via pyusb (no kext, no root on macOS)."""

    def __init__(self, timeout_ms: int = 2000) -> None:
        self._timeout_ms = timeout_ms

    def list_devices(self, vendor_id: int | None = None) -> list[DeviceSummary]:
        kwargs: dict = {"find_all": True}
        if vendor_id is not None:
            kwargs["idVendor"] = vendor_id
        summaries = []
        for dev in usb.core.find(**kwargs):
            ports = getattr(dev, "port_numbers", None)
            summaries.append(
                DeviceSummary(
                    bus=dev.bus,
                    address=dev.address,
                    port_numbers=tuple(ports) if ports else (),
                    vendor_id=dev.idVendor,
                    product_id=dev.idProduct,
                    speed=getattr(dev, "speed", None),
                )
            )
        return summaries

    def inspect(self, summary: DeviceSummary) -> DeviceInfo:
        dev = usb.core.find(
            idVendor=summary.vendor_id,
            idProduct=summary.product_id,
            bus=summary.bus,
            address=summary.address,
        )
        if dev is None:
            raise LookupError(f"device {summary.vendor_id:04x}:{summary.product_id:04x} at bus {summary.bus} address {summary.address} is gone")

        raw_device = self._get_descriptor(dev, _DESCRIPTOR_DEVICE, 0, 0, 18)
        descriptor = parse_device_descriptor(raw_device)
        langid = self._first_langid(dev)
        configurations = []
        raw_configs = []
        for index in range(descriptor.num_configurations):
            header = self._get_descriptor(dev, _DESCRIPTOR_CONFIGURATION, index, 0, 9)
            if len(header) < 4:
                raise ValueError("short configuration descriptor header")
            total = header[2] | (header[3] << 8)
            raw_config = header if total <= 9 else self._get_descriptor(dev, _DESCRIPTOR_CONFIGURATION, index, 0, total)
            raw_configs.append(raw_config.hex())
            configurations.append(parse_configuration_descriptor(raw_config))

        return DeviceInfo(
            summary=summary,
            descriptor=descriptor,
            manufacturer=self._get_string(dev, descriptor.manufacturer_index, langid),
            product=self._get_string(dev, descriptor.product_index, langid),
            serial_number=self._get_string(dev, descriptor.serial_index, langid),
            configurations=tuple(configurations),
            raw_device_descriptor=raw_device.hex(),
            raw_configuration_descriptors=tuple(raw_configs),
        )

    def _get_descriptor(self, dev, desc_type: int, index: int, langid: int, length: int) -> bytes:
        value = (desc_type << 8) | index
        return bytes(dev.ctrl_transfer(_DEVICE_IN, _GET_DESCRIPTOR, value, langid, length, timeout=self._timeout_ms))

    def _first_langid(self, dev) -> int | None:
        try:
            raw = self._get_descriptor(dev, _DESCRIPTOR_STRING, 0, 0, 4)
        except usb.core.USBError:
            return None
        return (raw[2] | (raw[3] << 8)) if len(raw) >= 4 else None

    def _get_string(self, dev, index: int, langid: int | None) -> str | None:
        if not index or langid is None:
            return None
        try:
            raw = self._get_descriptor(dev, _DESCRIPTOR_STRING, index, langid, 255)
        except usb.core.USBError:
            return None
        return raw[2:].decode("utf-16-le", errors="replace") if len(raw) > 2 else None

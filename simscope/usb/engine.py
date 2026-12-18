from __future__ import annotations

import time
from collections.abc import Iterator

from .backend import UsbBackend
from .models import DeviceInfo, DeviceSummary, Identification, UsbEvent

HUAWEI_VENDOR_ID = 0x12D1
HUAWEI_ZEROCD_PRODUCT_ID = 0x1446

_MASS_STORAGE = 0x08
_SERIAL_CANDIDATE_CLASSES = (0x02, 0x0A, 0xFF)


class UsbEngine:
    def __init__(self, backend: UsbBackend, vendor_id: int | None = HUAWEI_VENDOR_ID) -> None:
        self._backend = backend
        self._vendor_id = vendor_id
        self._snapshot: dict[tuple, DeviceSummary] = {}

    def discover(self) -> list[DeviceSummary]:
        return self._backend.list_devices(self._vendor_id)

    def inspect(self, summary: DeviceSummary) -> DeviceInfo:
        return self._backend.inspect(summary)

    def identify(self, info: DeviceInfo) -> Identification:
        descriptor = info.descriptor
        interfaces = info.interfaces
        has_mass_storage = any(i.class_code == _MASS_STORAGE for i in interfaces)
        has_serial_candidate = any(i.class_code in _SERIAL_CANDIDATE_CLASSES for i in interfaces)

        if descriptor.vendor_id == HUAWEI_VENDOR_ID and descriptor.product_id == HUAWEI_ZEROCD_PRODUCT_ID:
            notes = []
            if has_mass_storage:
                notes.append("Mass-storage interface present (ZeroCD virtual CD-ROM).")
            if not has_serial_candidate:
                notes.append("No serial/AT-capable interface class present in this mode.")
            return Identification("HUAWEI", "USB modem (ZeroCD)", "zerocd", tuple(notes))

        if descriptor.vendor_id == HUAWEI_VENDOR_ID and descriptor.product_id == 0x1003:
            ff_bulk = [
                i
                for i in interfaces
                if (i.class_code, i.subclass, i.protocol) == (0xFF, 0xFF, 0xFF)
                and any(e.transfer_type == "bulk" and (e.address & 0x80) for e in i.endpoints)
                and any(e.transfer_type == "bulk" and not (e.address & 0x80) for e in i.endpoints)
            ]
            if len(ff_bulk) == 2:
                return Identification(
                    "HUAWEI",
                    "USB modem (E220/1003)",
                    "modem",
                    ("Recognized post-switch 12d1:1003 profile (2x FF/FF/FF bulk interfaces).",),
                )
            return Identification(
                "HUAWEI",
                "USB device (1003)",
                "other",
                ("PID 0x1003 present but interface descriptor fingerprint did not match expected 2x FF/FF/FF bulk layout.",),
            )

        if descriptor.vendor_id == HUAWEI_VENDOR_ID:
            return Identification(
                "HUAWEI",
                "USB device",
                "other",
                ("Product ID is not the ZeroCD PID 0x1446; AT/APDU capability unverified (Phase 2).",),
            )

        return Identification("Unknown", "Unknown USB device", "unknown", ())

    def poll(self) -> list[UsbEvent]:
        current = {d.location_key: d for d in self.discover()}
        previous = self._snapshot
        events = [UsbEvent("disconnected", old) for key, old in previous.items() if key not in current]
        for key, dev in current.items():
            old = previous.get(key)
            if old is None:
                events.append(UsbEvent("connected", dev))
            elif (old.vendor_id, old.product_id) != (dev.vendor_id, dev.product_id):
                events.append(UsbEvent("changed", dev, old))
            elif old.address != dev.address:
                events.append(UsbEvent("reconnected", dev, old))
        self._snapshot = current
        return events

    def watch(self, interval: float = 1.0) -> Iterator[list[UsbEvent]]:
        while True:
            yield self.poll()
            time.sleep(interval)

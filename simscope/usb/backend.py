from __future__ import annotations

from typing import Protocol

from .models import DeviceInfo, DeviceSummary


class UsbBackend(Protocol):
    """Platform USB access. Implementations must never write to the device."""

    def list_devices(self, vendor_id: int | None = None) -> list[DeviceSummary]: ...

    def inspect(self, summary: DeviceSummary) -> DeviceInfo: ...

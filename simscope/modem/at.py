from __future__ import annotations

import re
import time
from dataclasses import dataclass
from typing import Protocol

import usb.core

from simscope.usb.models import DeviceInfo, DeviceSummary

# Fixed, read-only command allowlist. No PIN submission, SIM write, delete, or auth.
ALLOWED_COMMANDS: tuple[str, ...] = (
    "AT",
    "ATI",
    "AT+CGMI",
    "AT+CGMM",
    "AT+CGMR",
    "AT+CGSN",
    "AT+COPS?",
    "AT+CREG?",
    "AT+CPIN?",
    "AT+CIMI",
    "AT+CCID",
    "AT+CSIM=?",
    "AT+CRSM=?",
    'AT+CSIM=14,"00A4000C023F00"',
)
_ALLOWED = frozenset(ALLOWED_COMMANDS)

# Read-only CRSM instructions: 176=READ BINARY, 178=READ RECORD, 192=GET RESPONSE, 242=STATUS
_ALLOWED_CRSM_CMDS = frozenset({176, 178, 192, 242})
_CRSM_PATTERN = re.compile(
    r'^AT\+CRSM=(\d+),(\d+),(\d+),(\d+),(\d+)(?:,"([0-9A-Fa-f]+)")?\Z'
)

# Read-only CSIM INS bytes: B0=READ BINARY, B2=READ RECORD, C0=GET RESPONSE, F2=STATUS (Case 2, 5-byte APDU)
_ALLOWED_CSIM_READ_INS = frozenset({"B0", "B2", "C0", "F2"})
_ALLOWED_CSIM_CLA = frozenset({"00", "80"})
_ALLOWED_SELECT_APDUS = frozenset(
    {
        "00A4000C023F00",  # MF
        "00A4000C027F10",  # DF_TELECOM
        "00A4000C027F20",  # DF_GSM
    }
)
_CSIM_PATTERN = re.compile(r'^AT\+CSIM=(\d+),"([0-9A-Fa-f]+)"\Z')


def is_allowed_at_command(command: str) -> bool:
    """Return True only if *command* is strictly read-only and free of injection/chaining."""
    if any(ch in command for ch in ("\r", "\n", "\x00", ";")):
        return False
    if command in _ALLOWED:
        return True
    crsm_match = _CRSM_PATTERN.fullmatch(command)
    if crsm_match:
        cmd_code = int(crsm_match.group(1))
        file_id = int(crsm_match.group(2))
        p1, p2, p3 = int(crsm_match.group(3)), int(crsm_match.group(4)), int(crsm_match.group(5))
        path_id = crsm_match.group(6)
        if cmd_code not in _ALLOWED_CRSM_CMDS:
            return False
        if not (0 <= file_id <= 0xFFFF and 0 <= p1 <= 255 and 0 <= p2 <= 255 and 0 <= p3 <= 255):
            return False
        if path_id is not None and (len(path_id) % 4 != 0 or len(path_id) > 20):
            return False
        return True
    csim_match = _CSIM_PATTERN.fullmatch(command)
    if csim_match:
        length = int(csim_match.group(1))
        apdu_hex = csim_match.group(2).upper()
        if length != len(apdu_hex) or len(apdu_hex) < 10 or len(apdu_hex) % 2 != 0:
            return False
        cla = apdu_hex[0:2]
        ins = apdu_hex[2:4]
        if cla not in _ALLOWED_CSIM_CLA:
            return False
        if apdu_hex in _ALLOWED_SELECT_APDUS:
            return True
        # Allow selecting 3GPP USIM ADF by AID (00 A4 04 0C <Lc> <A0000000871002...>)
        if apdu_hex.startswith("00A4040C") and len(apdu_hex) >= 24:
            lc = int(apdu_hex[8:10], 16)
            aid = apdu_hex[10:]
            if len(aid) == lc * 2 and aid.startswith("A0000000871002"):
                return True
            return False
        if ins in _ALLOWED_CSIM_READ_INS and len(apdu_hex) == 10:
            return True
        return False
    return False

_LINE_SPLIT = re.compile(r"\r\n|\r|\n")
_SENSITIVE_LABEL = re.compile(r"(?i)\b(imei|imsi|iccid|msisdn|ccid|cimi)\b")
_SENSITIVE_VALUE = re.compile(r"(?i)\b(imei|imsi|iccid|msisdn|ccid|cimi)\b(\s*[:=]?\s*)([A-Za-z0-9]+)")
_LONG_DIGITS = re.compile(r"\d{10,}")


class AtError(RuntimeError):
    pass


def response_lines(text: str) -> list[str]:
    return [line.strip() for line in _LINE_SPLIT.split(text) if line.strip()]


def final_result(text: str) -> str | None:
    final: str | None = None
    for line in response_lines(text):
        if line in ("OK", "ERROR") or line.startswith(("+CME ERROR:", "+CMS ERROR:")):
            final = line
    return final


def redact_text(text: str, command: str | None = None) -> str:
    safe_lines = []
    for line in response_lines(text):
        line = _SENSITIVE_VALUE.sub(lambda m: f"{m.group(1)}{m.group(2)}[redacted]", line)
        if command in ("AT+CIMI", "AT+CCID") and re.fullmatch(r"[0-9A-Fa-f]{8,}", line):
            line = "[redacted]"
        line = _LONG_DIGITS.sub("[redacted]", line)
        if _SENSITIVE_LABEL.search(line) and not line.rstrip().endswith("[redacted]"):
            # Labels whose value was split across tokens still never pass raw digits.
            line = re.sub(r"[A-Za-z0-9]{8,}", "[redacted]", line)
        safe_lines.append(line)
    return "\n".join(safe_lines)


class AtTransport(Protocol):
    def exchange(self, command: str) -> str: ...


@dataclass(frozen=True)
class AtInterface:
    interface_number: int
    endpoint_in: int
    endpoint_out: int


def select_at_interface(info: DeviceInfo) -> AtInterface:
    candidates: list[tuple[tuple[int, int, int], AtInterface]] = []
    for config in info.configurations:
        for intf in config.interfaces:
            if intf.alternate_setting != 0 or intf.class_code == 0x08:
                continue
            # Never treat an interrupt endpoint as a bulk endpoint.
            # Collect only genuine bulk endpoints for IN and OUT.
            ep_in = [
                ep for ep in intf.endpoints
                if ep.transfer_type == "bulk" and ep.address & 0x80
            ]
            ep_out = [
                ep for ep in intf.endpoints
                if ep.transfer_type == "bulk" and not (ep.address & 0x80)
            ]
            if not ep_in or not ep_out:
                continue
            # Preference: vendor-specific (0xFF) first for Huawei modems,
            # then standard CDC ACM (0x02/0x0A), to avoid pairing decisions
            # based on enumeration order alone.
            preference = 0 if intf.class_code == 0xFF else (1 if intf.class_code in (0x02, 0x0A) else 2)
            key = (preference, config.value, intf.number)
            candidates.append(
                (key, AtInterface(intf.number, ep_in[0].address, ep_out[0].address))
            )
    if not candidates:
        raise AtError("no non-storage interface with bulk IN and OUT endpoints found")
    candidates.sort(key=lambda item: item[0])
    return candidates[0][1]


class UsbAtTransport:
    """AT-over-USB-bulk transport. Reads/writes only allowlisted fixed commands."""

    def __init__(
        self,
        summary: DeviceSummary,
        interface: AtInterface,
        *,
        timeout_ms: int = 2000,
        read_slice_ms: int = 300,
    ) -> None:
        self._summary = summary
        self._interface = interface
        self._timeout_ms = timeout_ms
        self._read_slice_ms = read_slice_ms
        self._dev = None
        self._claimed = False

    def __enter__(self) -> UsbAtTransport:
        dev = usb.core.find(
            idVendor=self._summary.vendor_id,
            idProduct=self._summary.product_id,
            bus=self._summary.bus,
            address=self._summary.address,
        )
        if dev is None:
            raise AtError("USB device disappeared before AT session could open")
        number = self._interface.interface_number
        try:
            self._detach_kernel_driver(dev)
            usb.util.claim_interface(dev, number)
        except usb.core.USBError as exc:
            raise AtError(f"could not claim interface {number}: {exc}") from exc
        self._dev = dev
        self._claimed = True
        return self

    def __exit__(self, *exc_info) -> None:
        if self._dev is not None:
            if self._claimed:
                try:
                    usb.util.release_interface(self._dev, self._interface.interface_number)
                except usb.core.USBError:
                    pass
            try:
                usb.util.dispose_resources(self._dev)
            except usb.core.USBError:
                pass
        self._dev = None
        self._claimed = False

    def _detach_kernel_driver(self, dev) -> None:
        try:
            if dev.is_kernel_driver_active(self._interface.interface_number):
                dev.detach_kernel_driver(self._interface.interface_number)
        except (NotImplementedError, usb.core.USBError):
            # macOS libusb cannot detach drivers; claim_interface reports a busy interface.
            pass

    def exchange(self, command: str) -> str:
        if not is_allowed_at_command(command):
            raise AtError(f"command is not in the read-only allowlist: {command!r}")
        if self._dev is None:
            raise AtError("AT transport is not open")
        dev = self._dev
        ep_in = self._interface.endpoint_in
        ep_out = self._interface.endpoint_out

        for _ in range(8):
            try:
                data = dev.read(ep_in, 512, timeout=40)
            except usb.core.USBTimeoutError:
                break
            except usb.core.USBError as exc:
                raise AtError(f"bulk IN drain failed: {exc}") from exc
            if not data:
                break

        payload = (command + "\r").encode("ascii")
        try:
            dev.write(ep_out, payload, timeout=self._timeout_ms)
        except usb.core.USBError as exc:
            raise AtError(f"bulk OUT write failed: {exc}") from exc

        deadline = time.monotonic() + self._timeout_ms / 1000.0
        buf = bytearray()
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            read_timeout = max(1, min(self._read_slice_ms, int(remaining * 1000)))
            try:
                data = dev.read(ep_in, 512, timeout=read_timeout)
            except usb.core.USBTimeoutError:
                continue
            except usb.core.USBError as exc:
                raise AtError(f"bulk IN read failed: {exc}") from exc
            if data:
                buf.extend(data)
                text = buf.decode("ascii", errors="replace")
                if final_result(text) is not None:
                    return text
        if buf:
            partial = redact_text(buf.decode("ascii", errors="replace"), command)
            raise AtError(f"timeout waiting for final result code; partial response: {partial}")
        raise AtError(f"timeout waiting for response to {command}")

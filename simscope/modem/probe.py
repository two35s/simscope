from __future__ import annotations

import re
from typing import Any

from simscope.usb.models import DeviceInfo

from .at import AtError, AtTransport, final_result, redact_text

_CSIM_RESPONSE = re.compile(r'\+CSIM:\s*\d+,\s*"([0-9A-Fa-f]+)"')
_SELECT_MF = 'AT+CSIM=14,"00A4000C023F00"'


def _exchange(transport: AtTransport, command: str) -> tuple[bool, str, str, str | None]:
    try:
        raw = transport.exchange(command)
    except AtError as exc:
        return False, "TRANSPORT_ERROR", "", str(exc)
    final = final_result(raw) or "NO_FINAL"
    return final == "OK", final, raw, None


def _entry(command: str, ok: bool, final: str, raw: str, error: str | None) -> dict[str, Any]:
    output = redact_text(raw, command) if error is None else f"transport error: {error}"
    return {"command": command, "ok": ok, "final": final, "output": output}


def run_at_probe(transport: AtTransport) -> dict[str, Any]:
    """AT -> ATI -> (only if those work) AT+CPIN?, AT+CIMI, AT+CCID."""
    commands: list[dict[str, Any]] = []
    ok, final, raw, error = _exchange(transport, "AT")
    commands.append(_entry("AT", ok, final, raw, error))
    if not ok:
        return {
            "at_working": False,
            "commands": commands,
            "note": "AT did not return OK; no further commands were sent",
        }

    ok, final, raw, error = _exchange(transport, "ATI")
    commands.append(_entry("ATI", ok, final, raw, error))
    if not ok:
        return {
            "at_working": True,
            "commands": commands,
            "note": "ATI did not return OK; SIM/identity commands were not sent",
        }

    for command in ("AT+CPIN?", "AT+CIMI", "AT+CCID"):
        ok, final, raw, error = _exchange(transport, command)
        commands.append(_entry(command, ok, final, raw, error))
    return {"at_working": True, "commands": commands, "note": "read-only AT probe complete"}


def run_apdu_probe(transport: AtTransport, info: DeviceInfo) -> dict[str, Any]:
    """Determine AT+CSIM / AT+CRSM / CCID availability without writing or authenticating."""
    commands: list[dict[str, Any]] = []

    csim_ok, csim_final, csim_raw, csim_error = _exchange(transport, "AT+CSIM=?")
    commands.append(_entry("AT+CSIM=?", csim_ok, csim_final, csim_raw, csim_error))
    csim_select: dict[str, Any] | None = None
    if csim_ok:
        ok, final, raw, error = _exchange(transport, _SELECT_MF)
        commands.append(_entry(_SELECT_MF, ok, final, raw, error))
        sw = None
        if error is None:
            match = _CSIM_RESPONSE.search(raw)
            if match and len(match.group(1)) >= 4:
                sw = match.group(1)[-4:].upper()
        csim_select = {"select_mf_ok": ok, "final": final, "sw": sw}

    crsm_ok, crsm_final, crsm_raw, crsm_error = _exchange(transport, "AT+CRSM=?")
    commands.append(_entry("AT+CRSM=?", crsm_ok, crsm_final, crsm_raw, crsm_error))

    ccid_interfaces = sorted({intf.number for intf in info.interfaces if intf.class_code == 0x0B})
    return {
        "commands": commands,
        "at_csim": {
            "test_ok": csim_ok,
            "select_mf": csim_select,
        },
        "at_crsm": {
            "test_ok": crsm_ok,
            "read_exercised": False,
            "note": "capability test only; no SIM file content read via CRSM",
        },
        "direct_apdu": {
            "ccid_interface_present": bool(ccid_interfaces),
            "ccid_interfaces": ccid_interfaces,
            "available": False,
            "note": "CCID direct APDU transport is not implemented in Phase 2",
        },
        "sim_write_or_auth_commands_sent": False,
        "note": "only the read-only SELECT MF APDU (00A4000C023F00) was sent via CSIM when available",
    }

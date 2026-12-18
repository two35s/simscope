import json
from types import SimpleNamespace

import pytest

from simscope.modem import (
    ALLOWED_COMMANDS,
    AtError,
    AtInterface,
    UsbAtTransport,
    redact_text,
    run_apdu_probe,
    run_at_probe,
    select_at_interface,
)
from simscope.modem.at import final_result
from simscope.usb.models import DeviceInfo, EndpointInfo, InterfaceInfo

ATI_REPLY = (
    "\r\nManufacturer: huawei\r\nModel: E1550\r\nRevision: 11.608.12.00.00\r\n"
    "IMEI: 861234567890123\r\n\r\nOK\r\n"
)


class FakeTransport:
    def __init__(self, responses):
        self.responses = responses
        self.sent = []

    def exchange(self, command):
        assert command in ALLOWED_COMMANDS, f"non-allowlisted command attempted: {command}"
        self.sent.append(command)
        value = self.responses.get(command, "\r\nERROR\r\n")
        if isinstance(value, Exception):
            raise value
        return value


def config_with_interfaces(*interfaces):
    return SimpleNamespace(value=1, interfaces=tuple(interfaces))


def minimal_info(*configs):
    return SimpleNamespace(
        configurations=tuple(configs),
        interfaces=tuple(intf for cfg in configs for intf in cfg.interfaces),
    )


def intf(number, class_code, subclass=0, protocol=0, endpoints=()):
    return InterfaceInfo(number, 0, class_code, subclass, protocol, tuple(endpoints))


def ep(address, transfer_type=2, max_packet_size=512):
    return EndpointInfo(address, transfer_type, max_packet_size, 0)


def test_at_probe_happy_path_is_ordered_redacted_and_never_submits_pin():
    transport = FakeTransport(
        {
            "AT": "\r\nOK\r\n",
            "ATI": ATI_REPLY,
            "AT+CPIN?": "\r\n+CPIN: READY\r\n\r\nOK\r\n",
            "AT+CIMI": "\r\n861234567890123\r\nOK\r\n",
            "AT+CCID": "\r\n+CCID: 89860012345678901234\r\n\r\nOK\r\n",
        }
    )
    result = run_at_probe(transport)

    assert transport.sent == ["AT", "ATI", "AT+CPIN?", "AT+CIMI", "AT+CCID"]
    assert result["at_working"] is True
    assert [c["ok"] for c in result["commands"]] == [True] * 5
    serialized = json.dumps(result)
    assert "861234567890123" not in serialized
    assert "89860012345678901234" not in serialized
    assert "[redacted]" in serialized
    assert "E1550" in serialized
    assert "READY" in serialized
    sent_text = "\n".join(transport.sent)
    assert "AT+CPIN=" not in sent_text
    assert "AT+CPIN?" in sent_text


def test_at_probe_stops_when_at_fails():
    transport = FakeTransport({"AT": "\r\nERROR\r\n"})
    result = run_at_probe(transport)
    assert transport.sent == ["AT"]
    assert result["at_working"] is False
    assert "no further commands" in result["note"]


def test_at_probe_stops_before_sim_commands_when_ati_fails():
    transport = FakeTransport({"AT": "\r\nOK\r\n", "ATI": "\r\nERROR\r\n"})
    result = run_at_probe(transport)
    assert transport.sent == ["AT", "ATI"]
    assert result["at_working"] is True
    assert "were not sent" in result["note"]


def test_at_probe_handles_transport_timeout_at_first_command():
    transport = FakeTransport({"AT": AtError("timeout waiting for response to AT")})
    result = run_at_probe(transport)
    assert transport.sent == ["AT"]
    assert result["at_working"] is False
    assert result["commands"][0]["final"] == "TRANSPORT_ERROR"
    assert "transport error" in result["commands"][0]["output"]


def test_redaction_masks_sensitive_labels_and_long_digit_runs():
    raw = (
        "\r\nIMEI: 861234567890123\r\n"
        "ICCID 89860012345678901234\r\n"
        "+CCID: 89860012345678901234\r\n"
        "+CPIN: READY\r\n"
        "Revision: 11.608.12.00.00\r\n"
        "861234567890123\r\nOK\r\n"
    )
    safe = redact_text(raw)
    assert "861234567890123" not in safe
    assert "89860012345678901234" not in safe
    assert "+CPIN: READY" in safe
    assert "Revision: 11.608.12.00.00" in safe
    assert "OK" in safe
    assert redact_text("\r\n861234567890123\r\nOK\r\n", "AT+CIMI") == "[redacted]\nOK"


def test_final_result_detection():
    assert final_result("\r\n+CPIN: READY\r\n\r\nOK\r\n") == "OK"
    assert final_result("\r\nERROR\r\n") == "ERROR"
    assert final_result("\r\n+CME ERROR: 10\r\n") == "+CME ERROR: 10"
    assert final_result("\r\n+CMS ERROR: 500\r\n") == "+CMS ERROR: 500"
    assert final_result("\r\n+CPIN: READY\r\n") is None


def test_transport_rejects_non_allowlisted_commands_before_touching_device():
    transport = UsbAtTransport(
        SimpleNamespace(vendor_id=0x12D1, product_id=0x1001, bus=20, address=5),
        AtInterface(0, 0x82, 0x01),
    )
    bad_commands = [
        'AT+CPIN="1234"',
        "AT+CMGS=1",
        "AT+CRSM=214,12258",
        'AT+CSIM=10,"00A4040000"',
        "AT+CRSM=220,28474",
        "AT+CLCK=\"SC\",2",
        "AT+CPWD=\"SC\",\"0000\",\"1111\"",
    ]
    for command in bad_commands:
        with pytest.raises(AtError, match="allowlist"):
            transport.exchange(command)
    assert not any(
        word in command for command in ALLOWED_COMMANDS for word in ("UPDATE", "DELETE", "VERIFY", "AUTH", "CPWD", "CLCK")
    )
    assert all(not command.startswith("AT+CPIN=") for command in ALLOWED_COMMANDS)


def test_select_at_interface_skips_mass_storage_and_prefers_vendor_bulk_interface():
    storage = intf(0, 0x08, 0x06, 0x50, (ep(0x81), ep(0x01)))
    cdc = intf(1, 0x02, 0x02, 0x01, (ep(0x83), ep(0x03)))
    vendor = intf(2, 0xFF, 0xFF, 0xFF, (ep(0x84), ep(0x04)))
    info = minimal_info(config_with_interfaces(storage, cdc, vendor))

    selected = select_at_interface(info)
    assert selected == AtInterface(2, 0x84, 0x04)

    with pytest.raises(AtError, match="no non-storage interface"):
        select_at_interface(minimal_info(config_with_interfaces(storage)))


def test_select_at_interface_rejects_interrupt_endpoints_as_bulk():
    """Verify that interrupt endpoints are never paired as bulk.

    An interrupt endpoint on Interface 0 (0x81) must not be selected
    when bulk endpoints are required for AT transport.
    """
    # Interface with an interrupt IN endpoint (attributes=3=interrupt)
    # and a bulk OUT endpoint. The code must not pair the interrupt IN
    # as a bulk IN endpoint.
    intf_interrupt = intf(0, 0x0F, 0x00, 0x00, (ep(0x81, 3), ep(0x01, 2)))
    # Interface with genuine bulk endpoints
    intf_bulk = intf(1, 0x02, 0x02, 0x01, (ep(0x82), ep(0x02)))
    info = minimal_info(config_with_interfaces(intf_interrupt, intf_bulk))

    selected = select_at_interface(info)
    # Should select the interface with genuine bulk endpoints, not the interrupt one
    assert selected.interface_number == 1


def test_select_at_interface_multiple_serial_interfaces():
    """Verify correct selection when multiple serial-capable interfaces are present.

    When multiple interfaces have bulk IN/OUT endpoints, the preference order
    is: vendor-specific (0xFF) > CDC ACM (0x02/0x0A) > other classes.
    """
    intf_ff = intf(0, 0xFF, 0xFF, 0xFF, (ep(0x81, 2), ep(0x01, 2)))
    intf_02 = intf(1, 0x02, 0x02, 0x01, (ep(0x83, 2), ep(0x03, 2)))
    info = minimal_info(config_with_interfaces(intf_ff, intf_02))

    selected = select_at_interface(info)
    # Vendor-specific (0xFF) should be preferred over CDC ACM (0x02)
    assert selected.interface_number == 0


def test_select_at_interface_no_valid_interface():
    """Verify that AtError is raised when no suitable interface is found."""
    # Only mass storage interface
    storage = intf(0, 0x08, 0x06, 0x50, (ep(0x81), ep(0x01)))
    info = minimal_info(config_with_interfaces(storage))

    with pytest.raises(AtError, match="no non-storage interface"):
        select_at_interface(info)


def test_select_at_interface_interface_number_is_from_descriptor():
    """Verify that the selected interface number comes from the actual descriptor,
    not from enumeration order assumed by position."""
    # Three interfaces: mass storage, CDC ACM, vendor-specific
    # Interface 5: mass storage (should be skipped)
    storage = intf(5, 0x08, 0x06, 0x50, (ep(0x81, 2), ep(0x01, 2)))
    # Interface 3: CDC ACM (attributes=2=bulk)
    cdc = intf(3, 0x02, 0x02, 0x01, (ep(0x83, 2), ep(0x03, 2)))
    # Interface 4: vendor-specific (should be preferred)
    vendor = intf(4, 0xFF, 0xFF, 0xFF, (ep(0x84, 2), ep(0x04, 2)))
    info = minimal_info(config_with_interfaces(storage, cdc, vendor))

    selected = select_at_interface(info)
    # Should select interface 4 (vendor-specific 0xFF), not interface 3 or 5
    assert selected.interface_number == 4


def test_select_at_interface_unexpected_config_descriptor():
    """Verify robustness when configuration descriptor has unexpected structure."""
    # Interface with only IN endpoint (no OUT) - attributes=2=bulk
    intf_no_out = intf(0, 0x02, 0x02, 0x01, (ep(0x81, 2),))
    # Interface with only OUT endpoint (no IN) - attributes=2=bulk
    intf_no_in = intf(1, 0x02, 0x02, 0x01, (ep(0x01, 2),))
    info = minimal_info(config_with_interfaces(intf_no_out, intf_no_in))

    with pytest.raises(AtError, match="no non-storage interface"):
        select_at_interface(info)


def test_apdu_probe_determines_csim_crsm_and_ccid_without_writes():
    transport = FakeTransport(
        {
            "AT+CSIM=?": '\r\n+CSIM: (1-255),(0-255)\r\n\r\nOK\r\n',
            'AT+CSIM=14,"00A4000C023F00"': '\r\n+CSIM: 4,"9000"\r\n\r\nOK\r\n',
            "AT+CRSM=?": "\r\n+CRSM: (176,192,214),(12258),(0-255)\r\n\r\nOK\r\n",
        }
    )
    info = minimal_info(
        config_with_interfaces(
            intf(0, 0xFF, 0xFF, 0xFF, (ep(0x81), ep(0x01))),
            intf(1, 0x0B, 0x00, 0x00, ()),
        )
    )

    result = run_apdu_probe(transport, info)

    assert transport.sent == ["AT+CSIM=?", 'AT+CSIM=14,"00A4000C023F00"', "AT+CRSM=?"]
    assert result["at_csim"]["test_ok"] is True
    assert result["at_csim"]["select_mf"] == {"select_mf_ok": True, "final": "OK", "sw": "9000"}
    assert result["at_crsm"]["test_ok"] is True
    assert result["at_crsm"]["read_exercised"] is False
    assert result["direct_apdu"]["ccid_interface_present"] is True
    assert result["direct_apdu"]["ccid_interfaces"] == [1]
    assert result["direct_apdu"]["available"] is False
    assert result["sim_write_or_auth_commands_sent"] is False
    for command in transport.sent:
        for forbidden in ("UPDATE", "DELETE", "VERIFY", "AUTH", "CPWD", "CLCK"):
            assert forbidden not in command


def test_apdu_probe_skips_select_mf_when_csim_test_unsupported():
    transport = FakeTransport({"AT+CSIM=?": "\r\nERROR\r\n", "AT+CRSM=?": "\r\nERROR\r\n"})
    info = minimal_info(config_with_interfaces(intf(0, 0xFF, 0xFF, 0xFF, (ep(0x81), ep(0x01)))))

    result = run_apdu_probe(transport, info)

    assert transport.sent == ["AT+CSIM=?", "AT+CRSM=?"]
    assert result["at_csim"] == {"test_ok": False, "select_mf": None}
    assert result["at_crsm"]["test_ok"] is False
    assert result["direct_apdu"]["ccid_interface_present"] is False

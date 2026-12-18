import pytest

from simscope.usb.descriptors import DescriptorError, parse_configuration_descriptor, parse_device_descriptor

# Captured read-only from the attached Huawei 12d1:1446 on macOS (Phase 1).
REAL_DEVICE_DESCRIPTOR = bytes.fromhex("1201000200000040d1124614000003020001")
REAL_CONFIG_DESCRIPTOR = bytes.fromhex(
    "09023700020101e0fa"
    "090400000208065000"
    "07058102000200"
    "07050102000200"
    "090401000208065000"
    "07050202000200"
    "07058202000200"
)


def test_parse_real_device_descriptor():
    desc = parse_device_descriptor(REAL_DEVICE_DESCRIPTOR)
    assert (desc.vendor_id, desc.product_id) == (0x12D1, 0x1446)
    assert desc.bcd_usb == 0x0200
    assert desc.bcd_device == 0x0000
    assert (desc.device_class, desc.device_subclass, desc.device_protocol) == (0, 0, 0)
    assert desc.max_packet_size0 == 64
    assert (desc.manufacturer_index, desc.product_index, desc.serial_index) == (3, 2, 0)
    assert desc.num_configurations == 1


def test_parse_real_configuration_descriptor():
    cfg = parse_configuration_descriptor(REAL_CONFIG_DESCRIPTOR)
    assert cfg.value == 1
    assert cfg.attributes == 0xE0
    assert cfg.max_power_ma == 500
    assert len(cfg.interfaces) == 2
    for number, intf in enumerate(cfg.interfaces):
        assert intf.number == number
        assert (intf.class_code, intf.subclass, intf.protocol) == (0x08, 0x06, 0x50)
        assert [ep.address for ep in intf.endpoints] == ([0x81, 0x01] if number == 0 else [0x02, 0x82])
        for ep in intf.endpoints:
            assert ep.transfer_type == "bulk"
            assert ep.max_packet_size == 512
    ep_in, ep_out = cfg.interfaces[0].endpoints
    assert (ep_in.direction, ep_out.direction) == ("IN", "OUT")


def test_parse_rejects_bad_descriptors():
    with pytest.raises(DescriptorError):
        parse_device_descriptor(b"\x12\x01")
    with pytest.raises(DescriptorError):
        parse_configuration_descriptor(b"\x09\x02\x0c\x00\x00\x00\x00\x00\x00\x01\x99")

import pytest

pytest.importorskip("usb.core")

from simscope.usb.engine import UsbEngine
from simscope.usb.libusb_backend import LibusbBackend


@pytest.mark.hardware
def test_real_huawei_device_read_only_inspection():
    engine = UsbEngine(LibusbBackend())
    summaries = engine.discover()
    if not summaries:
        pytest.skip("no Huawei USB device attached")

    summary = summaries[0]
    info = engine.inspect(summary)
    ident = engine.identify(info)

    assert info.descriptor.vendor_id == 0x12D1
    assert info.descriptor.product_id == summary.product_id
    assert len(info.raw_device_descriptor) == 36
    assert info.configurations
    assert info.manufacturer
    assert info.product
    if summary.product_id == 0x1446:
        assert ident.mode == "zerocd"
        assert any(intf.class_code == 0x08 for intf in info.interfaces)

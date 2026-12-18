from simscope.sim.efs import lookup_ef
from simscope.sim.reader import AtCrsmReader


class _FakeAtTransport:
    def __init__(self, responses: dict[str, str]) -> None:
        self._responses = responses
        self.calls: list[str] = []

    def exchange(self, command: str) -> str:
        self.calls.append(command)
        return self._responses[command]


def test_crsm_reader_transparent_ef():
    spec = lookup_ef("EF_ICCID")
    assert spec is not None
    # GSM GET RESPONSE: bytes 2..3 = 000A (10 bytes)
    meta = "0000000A2FE2040000FFFF01020000"
    iccid_hex = "98330121436587092143"
    transport = _FakeAtTransport(
        {
            'AT+CRSM=192,12258,0,0,15,"3F00"': f'+CRSM: 144,0,"{meta}"\r\nOK\r\n',
            'AT+CRSM=176,12258,0,0,10,"3F00"': f'+CRSM: 144,0,"{iccid_hex}"\r\nOK\r\n',
        }
    )
    cap = AtCrsmReader(transport).read_ef(spec)
    assert cap.ok is True
    assert cap.decoded["iccid"] == "89331012345678901234"


def test_crsm_reader_linear_fixed_ef():
    spec = lookup_ef("EF_ADN")
    assert spec is not None
    # 2 records of 28 bytes = 56 (0x0038), byte 14 = 0x1C (28)
    meta = "000000386F3A040011FFFF0102011C"
    rec1 = (b"Alice".ljust(14, b"\xff") + bytes.fromhex("07914151552512F1FFFFFFFFFFFF")).hex().upper()
    rec2 = ("FF" * 28)
    transport = _FakeAtTransport(
        {
            'AT+CRSM=192,28474,0,0,15,"3F007F10"': f'+CRSM: 144,0,"{meta}"\r\nOK\r\n',
            'AT+CRSM=178,28474,1,4,28,"3F007F10"': f'+CRSM: 144,0,"{rec1}"\r\nOK\r\n',
            'AT+CRSM=178,28474,2,4,28,"3F007F10"': f'+CRSM: 144,0,"{rec2}"\r\nOK\r\n',
        }
    )
    cap = AtCrsmReader(transport).read_ef(spec)
    assert cap.ok is True
    assert cap.decoded["active_count"] == 1
    assert cap.decoded["records"][0]["name"] == "Alice"


def test_crsm_reader_handles_sw_error():
    spec = lookup_ef("EF_FPLMN")
    assert spec is not None
    transport = _FakeAtTransport(
        {
            'AT+CRSM=192,28539,0,0,15,"3F007F20"': "+CRSM: 106,130\r\nOK\r\n",
            "AT+CRSM=192,28539,0,0,15": "+CRSM: 106,130\r\nOK\r\n",
        }
    )
    cap = AtCrsmReader(transport).read_ef(spec)
    assert cap.ok is False
    assert cap.sw1 == 0x6A and cap.sw2 == 0x82

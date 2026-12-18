from simscope.sim.decoders import (
    decode_ef,
    decode_ext1_record,
    decode_gsm7_unpacked,
    decode_pbr_record,
    decode_sms_record,
)
from simscope.sim.efs import EFSpec, lookup_ef
from simscope.sim.reader import AtCrsmReader


def test_context_aware_ef_lookup_sim_sst_vs_usim_ust():
    # 6F38 is ambiguous without path/app
    assert lookup_ef(0x6F38) is None
    sst = lookup_ef(0x6F38, path="3F007F20")
    ust = lookup_ef(0x6F38, path="3F007FFF")
    assert sst is not None and sst.name == "EF_SST"
    assert ust is not None and ust.name == "EF_UST"

    # EF_LND is cyclic per TS 51.011
    lnd = lookup_ef("EF_LND")
    assert lnd is not None and lnd.structure == "cyclic"

    # Verify SST (2 bits/service) vs UST (1 bit/service) decoding
    res_sst = decode_ef(0x6F38, bytes.fromhex("FF03"), path="3F007F20", app="SIM")
    assert res_sst["table_type"] == "SST"
    assert res_sst["active_service_numbers"] == [1, 2, 3, 4, 5]

    res_ust = decode_ef(0x6F38, bytes.fromhex("05"), path="3F007FFF", app="USIM")
    assert res_ust["table_type"] == "UST"
    assert res_ust["active_service_numbers"] == [1, 3]


def test_gsm7_extension_table():
    # 0x1B 0x65 = Euro sign '€', 0x1B 0x3C = '[', 0x1B 0x3E = ']'
    raw = bytes([0x1B, 0x65, 0x1B, 0x3C, 0x41, 0x1B, 0x3E])
    assert decode_gsm7_unpacked(raw) == "€[A]"


def test_ext1_and_usim_pbr_tlv():
    ext = bytes.fromhex("02032143F5FFFFFFFFFFFFFF02")
    res_ext = decode_ext1_record(ext, record_number=1)
    assert res_ext["status"] == "active"
    assert res_ext["digits"] == "12345"
    assert res_ext["next_record"] == 2

    # EF_PBR Type 1 (A8): EF_ADN (C0, len 3, FID 4F3A, SFI 01) + EF_EXT1 (C2, len 2, FID 4F4A)
    pbr_raw = bytes.fromhex("A809C0034F3A01C2024F4A") + b"\xff" * 10
    pbr = decode_pbr_record(pbr_raw, record_number=1)
    assert pbr["status"] == "active"
    assert len(pbr["files"]) == 2
    assert pbr["files"][0]["ef_name"] == "EF_ADN"
    assert pbr["files"][0]["file_id"] == "4F3A"
    assert pbr["files"][0]["sfi"] == "0x01"


def test_multipart_sms_udh_and_timezones():
    # TPDU with UDHI=1 (0x40 = deliver + udhi), sender +14155551234,
    # SCTS 26-12-17 14:30:00 +05:30 (22 quarters -> 0x22 -> nibble swapped 0x22)
    # Wait: +05:30 = 22 quarters -> digits 2, 2 -> byte 0x22; -05:00 = 20 quarters -> sign bit 0x08 -> 0x02 | 0x08 = 0x0A -> byte 0x02?
    # In TS 23.040: low nibble = tens? Let's match _decode_scts: ((tz & 0x07)*10 + ((tz>>4)&0x0F)) -> 22 = 2*10 + 2 -> 0x22
    # UDH: 05 00 03 7A 02 01 (6 bytes -> 7 septets including fill) + "Hi"
    # "Hi" shifted to septet 7: 7 septets of UDH + "Hi" (9 septets total = 0x09)
    # Let's encode UDH (6 bytes = 48 bits, + 1 fill bit = 49 bits = 7 septets) + "Hi" (H=0x48, i=0x69)
    # Bit 49..55: H (1001000), Bit 56..62: i (1101001)
    # Byte 6 (bits 48..55): fill(0) + H[0..6] << 1 = 0x90
    # Byte 7 (bits 56..63): i[0..6] = 0x69
    raw = bytes.fromhex(
        "01"
        "07914151550501F0"
        "40"
        "0B914151551532F4"
        "0000"
        "62217141030022"
        "09"
        "0500037A02019069"
    ).ljust(176, b"\xff")
    sms = decode_sms_record(raw, record_number=1)
    assert sms["classification"] == "active"
    assert sms["timestamp"] == "2026-12-17T14:30:00+05:30"
    assert sms["udh"] == {"concat_ref": 0x7A, "concat_total": 2, "concat_seq": 1}
    assert sms["text"] == "Hi"
    assert sms["parser_validation"]["scts_valid"] is True


def test_sms_forensic_classifications_and_malformed_pdu():
    # 1. All 0x00 -> overwritten
    overwritten = decode_sms_record(b"\x00" * 176, record_number=1)
    assert overwritten["classification"] == "overwritten"
    assert overwritten["confidence"] == "none"

    # 2. Free status 0x00 with FF body -> free_no_residual
    free_empty = decode_sms_record(b"\x00" + b"\xff" * 175, record_number=2)
    assert free_empty["classification"] == "free_no_residual"

    # 3. Invalid SCTS month (month=99) in free record -> overwritten / low confidence
    bad_scts = bytes.fromhex("0007914151550501F0040B914151551532F400006299714103000005C8329BFD06").ljust(176, b"\xff")
    res_bad = decode_sms_record(bad_scts, record_number=3)
    assert res_bad["classification"] == "overwritten"
    assert res_bad["parser_validation"]["scts_valid"] is False
    assert res_bad["confidence"] == "low"


def test_reader_rejects_ber_tlv_and_structure_mismatch():
    class _FakeTransport:
        def __init__(self, resp: str) -> None:
            self._resp = resp

        def exchange(self, command: str) -> str:
            return self._resp

    # FCP reporting BER-TLV (tag 82 = 39)
    ber_spec = EFSpec(0x4F00, "EF_BERTLV", "USIM", "3F007FFF", "ber_tlv", "config", False, "PIN1", "TS 31.102", "BER")
    cap_ber = AtCrsmReader(_FakeTransport('+CRSM: 144,0,"62078202392180020010"\r\nOK\r\n')).read_ef(ber_spec)
    assert cap_ber.ok is False
    assert "BER-TLV" in cap_ber.error

    # Structure mismatch: spec says transparent, card FCP says linear_fixed (0x02)
    trans_spec = EFSpec(0x2FE2, "EF_ICCID", "MF", "3F00", "transparent", "identity", True, "ALWAYS", "TS 102 221", "ICCID")
    cap_mis = AtCrsmReader(_FakeTransport('+CRSM: 144,0,"620B82050221001C018002001C"\r\nOK\r\n')).read_ef(trans_spec)
    assert cap_mis.ok is False
    assert "mismatch" in cap_mis.error

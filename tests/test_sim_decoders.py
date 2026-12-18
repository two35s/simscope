from simscope.sim.decoders import (
    decode_adn_record,
    decode_ef,
    decode_iccid,
    decode_imsi,
    decode_loci,
    decode_plmn_list,
    decode_psloci,
    decode_sms_record,
    decode_spn,
    luhn_valid,
)


def test_decode_iccid_and_luhn():
    # 8933101234567890123 (Luhn check digit 4 -> 89331012345678901234? Let's test a known valid Luhn)
    # 8944501234567890128 -> check: let's verify luhn_valid directly
    raw = bytes.fromhex("98330121436587092143")
    res = decode_iccid(raw)
    assert res["iccid"] == "89331012345678901234"
    assert isinstance(res["luhn_valid"], bool)
    assert luhn_valid("79927398713") is True
    assert luhn_valid("79927398714") is False


def test_decode_imsi():
    # IMSI 310150123456789
    raw = bytes.fromhex("083901511032547698")
    res = decode_imsi(raw)
    assert res["imsi"] == "310150123456789"
    assert res["mcc"] == "310"


def test_decode_spn_and_ucs2_alpha():
    raw = bytes([0x01]) + b"TestCarrier" + b"\xff" * 4
    res = decode_spn(raw)
    assert res["spn"] == "TestCarrier"
    assert res["display_hplmn_required"] is True

    # UCS-2 alpha tag in ADN
    ucs2_name = b"\x80" + "Alice".encode("utf-16-be")
    rec = ucs2_name.ljust(14, b"\xff") + bytes.fromhex("07914151552512F1FFFFFFFFFFFF")
    adn = decode_adn_record(rec, record_number=1)
    assert adn["status"] == "active"
    assert adn["name"] == "Alice"
    assert adn["number"] == "+14155552211"


def test_decode_loci_and_psloci_and_fplmn():
    loci = bytes.fromhex("A1B2C3D41300511A2B0A00")
    res = decode_loci(loci)
    assert res["tmsi"] == "A1B2C3D4"
    assert res["plmn"]["plmn"] == "310-150"
    assert res["lac"] == "1A2B"
    assert res["location_update_status"] == "updated"

    psloci = bytes.fromhex("D4C3B2A10102031300511A2B0500")
    ps = decode_psloci(psloci)
    assert ps["p_tmsi"] == "D4C3B2A1"
    assert ps["rac"] == "05"

    fplmn = decode_plmn_list(bytes.fromhex("130014FFFFFF"))
    assert fplmn["count"] == 1
    assert fplmn["plmns"][0]["plmn"] == "310-410"


def test_decode_active_and_deleted_sms():
    active_raw = bytes.fromhex("0107914151550501F0040B914151551532F400006221714103000005C8329BFD06").ljust(176, b"\xff")
    active = decode_sms_record(active_raw, record_number=1)
    assert active["status"] == "received_read"
    assert active["deleted"] is False
    assert active["peer"] == "+14155551234"
    assert active["text"] == "Hello"

    deleted_raw = bytes.fromhex("0007914151550501F0040B914151559988F700006221619051000009CD72990E0AD34139").ljust(176, b"\xff")
    deleted = decode_sms_record(deleted_raw, record_number=2)
    assert deleted["status"] == "free_or_deleted"
    assert deleted["classification"] == "residual_sms_candidate"
    assert deleted["deleted"] is True
    assert deleted["has_residual_data"] is True
    assert deleted["text"] == "Meet at 9"

    ef_sms = decode_ef("EF_SMS", [active_raw, deleted_raw, b"\xff" * 176])
    assert ef_sms["active_count"] == 1
    assert ef_sms["residual_candidate_count"] == 1

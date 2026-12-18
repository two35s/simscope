from __future__ import annotations

from typing import Any

from .efs import lookup_ef

# GSM 03.38 default 7-bit alphabet (basic character set).
_GSM7_BASIC = (
    "@£$¥èéùìòÇ\nØø\rÅå"
    "Δ_ΦΓΛΩΠΨΣΘΞ\x1bÆæßÉ"
    " !\"#¤%&'()*+,-./"
    "0123456789:;<=>?"
    "¡ABCDEFGHIJKLMNO"
    "PQRSTUVWXYZÄÖÑÜ§"
    "¿abcdefghijklmno"
    "pqrstuvwxyzäöñüà"
)

_GSM7_EXT: dict[int, str] = {
    0x0A: "\f",
    0x14: "^",
    0x28: "{",
    0x29: "}",
    0x2F: "\\",
    0x3C: "[",
    0x3D: "~",
    0x3E: "]",
    0x40: "|",
    0x65: "€",
}

_LOCI_STATUS = {
    0x00: "updated",
    0x01: "not_updated",
    0x02: "plmn_not_allowed",
    0x03: "location_area_not_allowed",
    0x07: "reserved",
}

_SMS_STATUS = {
    0x00: "free_or_deleted",
    0x01: "received_read",
    0x03: "received_unread",
    0x05: "originated_sent",
    0x07: "originated_unsent",
}

_PBR_FILE_TAGS = {
    0xC0: "EF_ADN",
    0xC1: "EF_IAP",
    0xC2: "EF_EXT1",
    0xC3: "EF_SNE",
    0xC4: "EF_ANR",
    0xC5: "EF_PBC",
    0xC6: "EF_GRP",
    0xC7: "EF_AAS",
    0xC8: "EF_GAS",
    0xC9: "EF_UID",
    0xCA: "EF_EMAIL",
}


def decode_bcd_swapped(data: bytes, *, stop_on_f: bool = True) -> str:
    """Decode nibble-swapped BCD digits (low nibble first, then high nibble)."""
    digits: list[str] = []
    for byte in data:
        low = byte & 0x0F
        high = (byte >> 4) & 0x0F
        if low == 0x0F and stop_on_f:
            break
        if low < 10:
            digits.append(str(low))
        elif low <= 0x0E:
            digits.append("*#abc"[low - 0x0A])
        if high == 0x0F and stop_on_f:
            break
        if high < 10:
            digits.append(str(high))
        elif high <= 0x0E:
            digits.append("*#abc"[high - 0x0A])
    return "".join(digits)


def luhn_valid(digits: str) -> bool:
    """Verify Luhn check digit for numeric strings such as ICCID."""
    if not digits.isdigit():
        return False
    total = 0
    for idx, ch in enumerate(reversed(digits)):
        val = int(ch)
        if idx % 2 == 1:
            val *= 2
            if val > 9:
                val -= 9
        total += val
    return total % 10 == 0


def decode_plmn(data: bytes) -> dict[str, str] | None:
    """Decode a 3-byte 3GPP PLMN (MCC + MNC). Returns None if unallocated (FFFFFF)."""
    if len(data) < 3 or data[:3] == b"\xff\xff\xff":
        return None
    b0, b1, b2 = data[0], data[1], data[2]
    mcc = f"{b0 & 0x0F}{(b0 >> 4) & 0x0F}{b1 & 0x0F}"
    mnc_d3 = (b1 >> 4) & 0x0F
    mnc = f"{b2 & 0x0F}{(b2 >> 4) & 0x0F}" + ("" if mnc_d3 == 0x0F else str(mnc_d3))
    return {"mcc": mcc, "mnc": mnc, "plmn": f"{mcc}-{mnc}"}


def decode_gsm7_unpacked(data: bytes) -> str:
    """Decode 8-bit unpacked GSM 03.38 bytes (used in SIM alpha tags)."""
    out: list[str] = []
    escape = False
    for b in data:
        if b == 0xFF:
            break
        if escape:
            out.append(_GSM7_EXT.get(b, "?"))
            escape = False
            continue
        if b == 0x1B:
            escape = True
            continue
        if b < len(_GSM7_BASIC):
            out.append(_GSM7_BASIC[b])
        else:
            out.append("?")
    return "".join(out).rstrip("\x00")


def decode_alpha_tag(data: bytes) -> str:
    """Decode a SIM alpha identifier (GSM-7 or 0x80/0x81/0x82 UCS-2 per TS 51.011 Annex B)."""
    trimmed = data.rstrip(b"\xff")
    if not trimmed:
        return ""
    if trimmed[0] == 0x80:
        raw = trimmed[1:]
        if len(raw) % 2 == 1:
            raw = raw[:-1]
        return raw.decode("utf-16-be", errors="replace").rstrip("\uffff\x00")
    if trimmed[0] == 0x81 and len(trimmed) >= 3:
        length = trimmed[1]
        base = trimmed[2] << 7
        chars = []
        for b in trimmed[3 : 3 + length]:
            if b & 0x80:
                chars.append(chr(base + (b & 0x7F)))
            elif b < len(_GSM7_BASIC):
                chars.append(_GSM7_BASIC[b])
        return "".join(chars)
    if trimmed[0] == 0x82 and len(trimmed) >= 4:
        length = trimmed[1]
        base = int.from_bytes(trimmed[2:4], "big")
        chars = []
        for b in trimmed[4 : 4 + length]:
            if b & 0x80:
                chars.append(chr(base + (b & 0x7F)))
            elif b < len(_GSM7_BASIC):
                chars.append(_GSM7_BASIC[b])
        return "".join(chars)
    return decode_gsm7_unpacked(trimmed)


def decode_gsm7_packed(data: bytes, septet_count: int, *, skip_septets: int = 0) -> str:
    """Unpack 7-bit GSM-7 septets from SMS User Data, optionally skipping leading UDH septets."""
    septets: list[int] = []
    bit_pos = skip_septets * 7
    for _ in range(max(0, septet_count - skip_septets)):
        byte_idx = bit_pos // 8
        bit_offset = bit_pos % 8
        if byte_idx >= len(data):
            break
        val = (data[byte_idx] >> bit_offset) & 0x7F
        if bit_offset > 1 and byte_idx + 1 < len(data):
            val |= (data[byte_idx + 1] << (8 - bit_offset)) & 0x7F
        septets.append(val)
        bit_pos += 7
    return decode_gsm7_unpacked(bytes(septets))


def _decode_ton_npi_number(ton_npi: int, bcd_bytes: bytes) -> str:
    digits = decode_bcd_swapped(bcd_bytes)
    ton = (ton_npi >> 4) & 0x07
    if ton == 1 and digits and not digits.startswith("+"):
        return f"+{digits}"
    return digits


def decode_iccid(data: bytes) -> dict[str, Any]:
    iccid = decode_bcd_swapped(data[:10])
    return {
        "iccid": iccid,
        "luhn_valid": luhn_valid(iccid) if iccid else False,
        "raw_hex": data.hex(),
    }


def decode_imsi(data: bytes) -> dict[str, Any]:
    if not data or data[0] == 0xFF:
        return {"imsi": None, "empty": True}
    length = data[0]
    body = data[1 : 1 + length]
    if not body:
        return {"imsi": None, "empty": True}
    first_digit = (body[0] >> 4) & 0x0F
    rest = decode_bcd_swapped(body[1:])
    imsi = f"{first_digit}{rest}"
    return {
        "imsi": imsi,
        "mcc": imsi[:3] if len(imsi) >= 3 else None,
        "mnc_prefix": imsi[3:5] if len(imsi) >= 5 else None,
    }


def decode_spn(data: bytes) -> dict[str, Any]:
    if not data or all(b == 0xFF for b in data):
        return {"spn": None, "empty": True}
    display_condition = data[0]
    name = decode_alpha_tag(data[1:])
    return {
        "spn": name,
        "display_condition": f"0x{display_condition:02X}",
        "display_hplmn_required": bool(display_condition & 0x01),
    }


def decode_loci(data: bytes) -> dict[str, Any]:
    if len(data) < 11 or all(b == 0xFF for b in data[:11]):
        return {"empty": True}
    tmsi = data[0:4].hex().upper()
    plmn = decode_plmn(data[4:7])
    lac = data[7:9].hex().upper()
    update_status = data[10]
    return {
        "empty": False,
        "tmsi": None if tmsi == "FFFFFFFF" else tmsi,
        "plmn": plmn,
        "lac": None if lac == "FFFF" else lac,
        "t3212_value": data[9],
        "location_update_status": _LOCI_STATUS.get(update_status, f"unknown(0x{update_status:02x})"),
    }


def decode_psloci(data: bytes) -> dict[str, Any]:
    if len(data) < 14 or all(b == 0xFF for b in data[:14]):
        return {"empty": True}
    ptmsi = data[0:4].hex().upper()
    ptmsi_sig = data[4:7].hex().upper()
    plmn = decode_plmn(data[7:10])
    lac = data[10:12].hex().upper()
    rac = f"{data[12]:02X}"
    status = data[13]
    return {
        "empty": False,
        "p_tmsi": None if ptmsi == "FFFFFFFF" else ptmsi,
        "p_tmsi_signature": None if ptmsi_sig == "FFFFFF" else ptmsi_sig,
        "plmn": plmn,
        "lac": None if lac == "FFFF" else lac,
        "rac": None if rac == "FF" else rac,
        "routing_area_update_status": _LOCI_STATUS.get(status, f"unknown(0x{status:02x})"),
    }


def decode_plmn_list(data: bytes, *, with_act: bool = False) -> dict[str, Any]:
    step = 5 if with_act else 3
    plmns: list[dict[str, Any]] = []
    for offset in range(0, len(data) - step + 1, step):
        chunk = data[offset : offset + step]
        plmn = decode_plmn(chunk[:3])
        if plmn is None:
            continue
        if with_act:
            act = int.from_bytes(chunk[3:5], "big")
            techs = []
            if act & 0x8000:
                techs.append("UTRAN")
            if act & 0x4000:
                techs.append("E-UTRAN")
            if act & 0x0080:
                techs.append("GSM")
            plmn["access_technologies"] = techs or [f"0x{act:04X}"]
        plmns.append(plmn)
    return {"count": len(plmns), "plmns": plmns}


def decode_adn_record(data: bytes, record_number: int = 1) -> dict[str, Any]:
    """Decode an EF_ADN / EF_MSISDN / EF_LND linear-fixed/cyclic record (TS 51.011 §10.5.1)."""
    if len(data) < 14 or all(b == 0xFF for b in data):
        return {"record": record_number, "status": "empty", "name": "", "number": "", "ext1_record": None}
    alpha_len = len(data) - 14
    alpha_bytes = data[:alpha_len]
    bcd_len = data[alpha_len]
    ton_npi = data[alpha_len + 1]
    ext1_id = data[alpha_len + 13]
    ext1_record = None if ext1_id == 0xFF else ext1_id
    if bcd_len == 0xFF or bcd_len == 0:
        return {
            "record": record_number,
            "status": "empty",
            "name": decode_alpha_tag(alpha_bytes),
            "number": "",
            "ext1_record": ext1_record,
        }
    num_bytes_len = min(max(bcd_len - 1, 0), 10)
    num_bytes = data[alpha_len + 2 : alpha_len + 2 + num_bytes_len]
    name = decode_alpha_tag(alpha_bytes)
    number = _decode_ton_npi_number(ton_npi, num_bytes)
    return {
        "record": record_number,
        "status": "active",
        "name": name,
        "number": number,
        "ext1_record": ext1_record,
    }


def decode_ext1_record(data: bytes, record_number: int = 1) -> dict[str, Any]:
    """Decode an EF_EXT1 record (13 bytes: rec_type, ext_len, 10-byte BCD, next_ext_rec)."""
    if len(data) < 13 or all(b == 0xFF for b in data) or data[0] == 0xFF:
        return {"record": record_number, "status": "empty"}
    rec_type = data[0] & 0x0F
    ext_len = min(data[1], 10)
    digits = decode_bcd_swapped(data[2 : 2 + ext_len])
    next_rec = None if data[12] == 0xFF else data[12]
    return {
        "record": record_number,
        "status": "active",
        "record_type": rec_type,
        "digits": digits,
        "next_record": next_rec,
    }


def decode_pbr_record(data: bytes, record_number: int = 1) -> dict[str, Any]:
    """Decode USIM EF_PBR TLV record (3GPP TS 31.102 §4.4.2.1)."""
    if not data or all(b == 0xFF for b in data):
        return {"record": record_number, "status": "empty", "files": []}
    files: list[dict[str, Any]] = []
    idx = 0
    while idx + 2 <= len(data):
        outer_tag = data[idx]
        if outer_tag == 0xFF:
            break
        outer_len = data[idx + 1]
        outer_val = data[idx + 2 : idx + 2 + outer_len]
        idx += 2 + outer_len
        if outer_tag not in (0xA8, 0xA9, 0xAA):
            continue
        pbr_type = {0xA8: "type1", 0xA9: "type2", 0xAA: "type3"}[outer_tag]
        inner_idx = 0
        while inner_idx + 2 <= len(outer_val):
            tag = outer_val[inner_idx]
            length = outer_val[inner_idx + 1]
            val = outer_val[inner_idx + 2 : inner_idx + 2 + length]
            inner_idx += 2 + length
            if length >= 2:
                fid = int.from_bytes(val[:2], "big")
                sfi = val[2] if length >= 3 else None
                files.append(
                    {
                        "pbr_type": pbr_type,
                        "tag": f"0x{tag:02X}",
                        "ef_name": _PBR_FILE_TAGS.get(tag, f"TAG_0x{tag:02X}"),
                        "file_id": f"{fid:04X}",
                        "sfi": f"0x{sfi:02X}" if sfi is not None else None,
                    }
                )
    return {"record": record_number, "status": "active", "files": files}


def _decode_scts(data: bytes) -> tuple[str, bool]:
    """Decode 7-byte SMS Service Centre Timestamp and return (iso_str, is_valid)."""
    if len(data) < 7:
        return "", False
    vals = [((b & 0x0F) * 10 + ((b >> 4) & 0x0F)) for b in data[:6]]
    year, month, day, hour, minute, second = vals
    valid = (1 <= month <= 12) and (1 <= day <= 31) and (0 <= hour <= 23) and (0 <= minute <= 59) and (0 <= second <= 59)
    tz_byte = data[6]
    sign = "-" if (tz_byte & 0x08) else "+"
    tz_quarters = ((tz_byte & 0x07) * 10) + ((tz_byte >> 4) & 0x0F)
    tz_hours, tz_mins = divmod(tz_quarters * 15, 60)
    if tz_hours > 14:
        valid = False
    return f"20{year:02d}-{month:02d}-{day:02d}T{hour:02d}:{minute:02d}:{second:02d}{sign}{tz_hours:02d}:{tz_mins:02d}", valid


def _decode_tp_address(data: bytes, offset: int) -> tuple[str, int, bool]:
    if offset + 2 > len(data):
        return "", offset, False
    digits_len = data[offset]
    ton_npi = data[offset + 1]
    byte_len = (digits_len + 1) // 2
    if offset + 2 + byte_len > len(data):
        return "", len(data), False
    addr_bytes = data[offset + 2 : offset + 2 + byte_len]
    ton = (ton_npi >> 4) & 0x07
    if ton == 5:  # Alphanumeric
        text = decode_gsm7_packed(addr_bytes, (byte_len * 8) // 7)
        return text, offset + 2 + byte_len, True
    digits = decode_bcd_swapped(addr_bytes)[:digits_len]
    if ton == 1 and digits and not digits.startswith("+"):
        digits = f"+{digits}"
    return digits, offset + 2 + byte_len, True


def _parse_udh(udh_bytes: bytes) -> dict[str, Any]:
    """Parse User Data Header Information Elements (TS 23.040 §9.2.3.24)."""
    info: dict[str, Any] = {}
    idx = 0
    while idx + 2 <= len(udh_bytes):
        iei = udh_bytes[idx]
        iel = udh_bytes[idx + 1]
        ied = udh_bytes[idx + 2 : idx + 2 + iel]
        idx += 2 + iel
        if iei == 0x00 and len(ied) == 3:
            info["concat_ref"] = ied[0]
            info["concat_total"] = ied[1]
            info["concat_seq"] = ied[2]
        elif iei == 0x08 and len(ied) == 4:
            info["concat_ref"] = int.from_bytes(ied[:2], "big")
            info["concat_total"] = ied[2]
            info["concat_seq"] = ied[3]
    return info


def decode_sms_record(data: bytes, record_number: int = 1) -> dict[str, Any]:
    """Decode an EF_SMS record with forensic classification and parser validation."""
    if not data or all(b == 0xFF for b in data):
        return {"record": record_number, "classification": "empty", "status": "empty", "deleted": False, "confidence": "none"}
    if all(b == 0x00 for b in data):
        return {"record": record_number, "classification": "overwritten", "status": "overwritten_zero", "deleted": True, "confidence": "none"}

    status_byte = data[0]
    status_label = _SMS_STATUS.get(status_byte & 0x07, f"unknown(0x{status_byte:02x})")
    is_free_or_deleted = (status_byte & 0x01) == 0
    warnings: list[str] = []

    smsc_len = data[1] if len(data) > 1 else 0xFF
    if smsc_len == 0xFF or len(data) < 4:
        return {
            "record": record_number,
            "classification": "free_no_residual" if is_free_or_deleted else "invalid_pdu",
            "status": status_label,
            "deleted": is_free_or_deleted,
            "has_residual_data": False,
            "confidence": "none",
        }

    idx = 2
    smsc = ""
    smsc_valid = True
    if smsc_len > 0:
        if idx + smsc_len > len(data):
            smsc_valid = False
            warnings.append("smsc_length_exceeds_record")
        else:
            smsc = _decode_ton_npi_number(data[idx], data[idx + 1 : idx + smsc_len])
            idx += smsc_len

    if idx >= len(data) or all(b == 0xFF for b in data[idx:]):
        return {
            "record": record_number,
            "classification": "free_no_residual" if is_free_or_deleted else "invalid_pdu",
            "status": status_label,
            "deleted": is_free_or_deleted,
            "smsc": smsc,
            "has_residual_data": False,
            "confidence": "none",
        }

    tpdu_first = data[idx]
    mti = tpdu_first & 0x03
    udhi = bool(tpdu_first & 0x40)
    idx += 1

    direction = "deliver" if mti == 0 else "submit" if mti == 1 else f"mti_{mti}"
    if mti not in (0, 1):
        warnings.append(f"unexpected_mti_{mti}")
    if mti == 1 and idx < len(data):
        idx += 1  # TP-MR

    peer, idx, addr_valid = _decode_tp_address(data, idx)
    if not addr_valid:
        warnings.append("invalid_tp_address")

    if idx + 2 > len(data) or not smsc_valid or not addr_valid:
        return {
            "record": record_number,
            "classification": "overwritten" if is_free_or_deleted else "invalid_pdu",
            "status": status_label,
            "deleted": is_free_or_deleted,
            "smsc": smsc,
            "direction": direction,
            "peer": peer,
            "has_residual_data": True,
            "confidence": "low",
            "parser_validation": {
                "smsc_valid": smsc_valid,
                "tpdu_valid": False,
                "scts_valid": False,
                "udl_consistent": False,
                "warnings": warnings,
            },
        }

    _pid = data[idx]
    dcs = data[idx + 1]
    idx += 2

    timestamp = ""
    scts_valid = True
    if mti == 0 and idx + 7 <= len(data):
        timestamp, scts_valid = _decode_scts(data[idx : idx + 7])
        if not scts_valid:
            warnings.append("invalid_scts_timestamp")
        idx += 7
    elif mti == 1:
        vpf = (tpdu_first >> 3) & 0x03
        vp_len = {0: 0, 1: 7, 2: 1, 3: 7}.get(vpf, 0)
        idx += vp_len

    text = ""
    udh_info: dict[str, Any] = {}
    udl_consistent = False
    if idx < len(data):
        udl = data[idx]
        ud = data[idx + 1 :]
        coding_group = (dcs >> 2) & 0x03
        if coding_group == 2:  # UCS2
            udl_consistent = udl <= len(ud)
            offset = 0
            if udhi and len(ud) >= 1:
                udhl = ud[0]
                udh_info = _parse_udh(ud[1 : 1 + udhl])
                offset = 1 + udhl
            text = ud[offset:udl].decode("utf-16-be", errors="replace")
        elif coding_group == 1:  # 8-bit
            udl_consistent = udl <= len(ud)
            offset = 0
            if udhi and len(ud) >= 1:
                udhl = ud[0]
                udh_info = _parse_udh(ud[1 : 1 + udhl])
                offset = 1 + udhl
            text = ud[offset:udl].decode("latin-1", errors="replace")
        else:  # GSM-7
            needed_bytes = (udl * 7 + 7) // 8
            udl_consistent = needed_bytes <= len(ud)
            skip_septets = 0
            if udhi and len(ud) >= 1:
                udhl = ud[0]
                udh_info = _parse_udh(ud[1 : 1 + udhl])
                skip_septets = ((1 + udhl) * 8 + 6) // 7
            text = decode_gsm7_packed(ud, udl, skip_septets=skip_septets)
        if not udl_consistent:
            warnings.append("udl_exceeds_remaining_record")

    tpdu_valid = (mti in (0, 1)) and addr_valid and scts_valid and udl_consistent
    if is_free_or_deleted:
        classification = "residual_sms_candidate" if tpdu_valid else "overwritten"
        confidence = "high" if tpdu_valid else "low"
    else:
        classification = "active" if tpdu_valid else "invalid_pdu"
        confidence = "high" if tpdu_valid else "low"

    result: dict[str, Any] = {
        "record": record_number,
        "classification": classification,
        "status": status_label,
        "deleted": is_free_or_deleted,
        "has_residual_data": True,
        "confidence": confidence,
        "direction": direction,
        "smsc": smsc,
        "peer": peer,
        "timestamp": timestamp,
        "text": text,
        "parser_validation": {
            "smsc_valid": smsc_valid,
            "tpdu_valid": tpdu_valid,
            "scts_valid": scts_valid,
            "udl_consistent": udl_consistent,
            "warnings": warnings,
        },
    }
    if udh_info:
        result["udh"] = udh_info
    return result


def decode_service_table(data: bytes, *, table_type: str = "SST") -> dict[str, Any]:
    """Decode EF_SST (2 bits/service, TS 51.011) or EF_UST (1 bit/service, TS 31.102)."""
    if not data or all(b == 0xFF for b in data):
        return {"table_type": table_type, "empty": True, "services": []}
    services: list[int] = []
    if table_type == "UST":
        for byte_idx, byte in enumerate(data):
            for bit in range(8):
                if byte & (1 << bit):
                    services.append(byte_idx * 8 + bit + 1)
    else:
        for byte_idx, byte in enumerate(data):
            for slot in range(4):
                bits = (byte >> (slot * 2)) & 0x03
                if bits == 0x03:  # allocated and activated
                    services.append(byte_idx * 4 + slot + 1)
    return {"table_type": table_type, "empty": False, "active_service_numbers": services}


def decode_phase(data: bytes) -> dict[str, Any]:
    if not data:
        return {"phase": None}
    val = data[0]
    labels = {0x00: "Phase 1", 0x02: "Phase 2", 0x03: "Phase 2+"}
    return {"phase_byte": f"0x{val:02X}", "phase": labels.get(val, f"0x{val:02X}")}


def decode_ad(data: bytes) -> dict[str, Any]:
    if len(data) < 3:
        return {"raw_hex": data.hex()}
    op_modes = {0x00: "normal", 0x80: "type_approval", 0x01: "cell_test", 0x02: "manufacturer_specific"}
    return {
        "ue_operation_mode": op_modes.get(data[0], f"0x{data[0]:02X}"),
        "additional_info": data[1:3].hex().upper(),
        "mnc_length": (data[3] & 0x0F) if len(data) >= 4 else None,
    }


def decode_ef(
    identifier: str | int,
    raw: bytes | list[bytes],
    *,
    path: str | None = None,
    app: str | None = None,
) -> dict[str, Any]:
    """Decode any supported EF using full (app, path, file_id) context."""
    spec = lookup_ef(identifier, path=path, app=app)
    fid = spec.file_id if spec else (int(identifier, 16) if isinstance(identifier, str) else identifier)
    resolved_app = spec.app if spec else (app or "SIM")

    if isinstance(raw, list):
        records = raw
        flat = b"".join(raw)
    else:
        records = [raw]
        flat = raw

    if fid == 0x2FE2:
        return decode_iccid(flat)
    if fid == 0x6F07:
        return decode_imsi(flat)
    if fid == 0x6F46:
        return decode_spn(flat)
    if fid == 0x6F7E:
        return decode_loci(flat)
    if fid == 0x6F73:
        return decode_psloci(flat)
    if fid in (0x6F30, 0x6F7B):
        return decode_plmn_list(flat, with_act=False)
    if fid == 0x6F60:
        return decode_plmn_list(flat, with_act=True)
    if fid == 0x6F38:
        return decode_service_table(flat, table_type="UST" if resolved_app == "USIM" else "SST")
    if fid in (0x6F3A, 0x6F40, 0x6F44):
        decoded_records = [decode_adn_record(rec, idx + 1) for idx, rec in enumerate(records)]
        active = [r for r in decoded_records if r["status"] == "active"]
        return {
            "total_records": len(decoded_records),
            "active_count": len(active),
            "records": decoded_records,
        }
    if fid == 0x6F4A:
        decoded_ext = [decode_ext1_record(rec, idx + 1) for idx, rec in enumerate(records)]
        return {
            "total_records": len(decoded_ext),
            "active_count": sum(1 for r in decoded_ext if r["status"] == "active"),
            "records": decoded_ext,
        }
    if fid == 0x4F30:
        decoded_pbr = [decode_pbr_record(rec, idx + 1) for idx, rec in enumerate(records)]
        return {"total_records": len(decoded_pbr), "records": decoded_pbr}
    if fid == 0x6F3C:
        decoded_sms = [decode_sms_record(rec, idx + 1) for idx, rec in enumerate(records)]
        active = [r for r in decoded_sms if r.get("classification") == "active"]
        candidates = [r for r in decoded_sms if r.get("classification") == "residual_sms_candidate"]
        return {
            "total_records": len(decoded_sms),
            "active_count": len(active),
            "residual_candidate_count": len(candidates),
            "records": decoded_sms,
        }
    if fid == 0x6FAE:
        return decode_phase(flat)
    if fid == 0x6FAD:
        return decode_ad(flat)
    return {"raw_hex": flat.hex(), "byte_length": len(flat)}

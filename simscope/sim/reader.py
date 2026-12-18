from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Protocol

from simscope.modem.at import AtError, AtTransport

from .decoders import decode_ef
from .efs import EF_CATALOG, EFSpec

_CRSM_RESP = re.compile(r'\+CRSM:\s*(\d+)\s*,\s*(\d+)(?:\s*,\s*"([0-9A-Fa-f]*)")?')


class SimReadError(RuntimeError):
    pass


@dataclass(frozen=True)
class EFCapture:
    spec: EFSpec
    ok: bool
    sw1: int | None
    sw2: int | None
    raw_hex: str
    raw_records_hex: tuple[str, ...] = ()
    decoded: dict[str, Any] | None = None
    error: str | None = None


class SimReader(Protocol):
    def read_ef(self, spec: EFSpec) -> EFCapture: ...


def _parse_crsm(response: str) -> tuple[int, int, bytes]:
    match = _CRSM_RESP.search(response)
    if not match:
        raise SimReadError(f"unparseable +CRSM response: {response!r}")
    sw1 = int(match.group(1))
    sw2 = int(match.group(2))
    data = bytes.fromhex(match.group(3) or "")
    return sw1, sw2, data


def _sw_ok(sw1: int, sw2: int) -> bool:
    """Check if status words indicate success.

    Accepts both decimal and hex representations:
    - 0x90 / 0x00 (144, 0) = success
    - 0x91 (145) = success with warnings
    """
    return (sw1 == 0x90 and sw2 == 0x00) or sw1 == 0x91 or (sw1 == 90 and sw2 == 0) or (sw1 == 144 and sw2 == 0)


def _parse_fcp_or_gsm_metadata(meta: bytes, expected_structure: str) -> tuple[int, int | None, str | None]:
    """Extract (file_size, record_length, detected_structure) from GSM 51.011 GET RESPONSE or UICC FCP TLV."""
    if not meta:
        return (0, None, None)
    # UICC FCP template starts with 0x62
    if meta[0] == 0x62 and len(meta) > 2:
        idx = 2
        file_size = 0
        record_len: int | None = None
        detected_structure: str | None = None
        while idx + 2 <= len(meta):
            tag = meta[idx]
            length = meta[idx + 1]
            val = meta[idx + 2 : idx + 2 + length]
            if tag == 0x80 and len(val) >= 2:
                file_size = int.from_bytes(val[:2], "big")
            elif tag == 0x82 and len(val) >= 1:
                fdb = val[0] & 0x3F
                if fdb == 0x39:
                    detected_structure = "ber_tlv"
                elif (fdb & 0x07) == 0x01:
                    detected_structure = "transparent"
                elif (fdb & 0x07) == 0x02:
                    detected_structure = "linear_fixed"
                elif (fdb & 0x07) == 0x06:
                    detected_structure = "cyclic"
                if len(val) >= 5:
                    record_len = int.from_bytes(val[2:4], "big")
            idx += 2 + length
        return file_size, record_len, detected_structure
    # Classic GSM 11.11 / 51.011 response: bytes 2..3 = file size, byte 13 = structure, byte 14 = record length
    if len(meta) >= 4:
        file_size = int.from_bytes(meta[2:4], "big")
        gsm_struct = {0x00: "transparent", 0x01: "linear_fixed", 0x03: "cyclic"}.get(meta[13]) if len(meta) >= 14 else None
        record_len = (
            meta[14]
            if expected_structure in ("linear_fixed", "cyclic") and len(meta) >= 15
            else None
        )
        return file_size, record_len, gsm_struct
    return (0, None, None)


class AtCrsmReader:
    """Read-only SIM Elementary File reader over AT+CRSM (192/176/178 only)."""

    def __init__(self, transport: AtTransport, *, max_chunk: int = 240) -> None:
        self._transport = transport
        self._max_chunk = max_chunk

    def _crsm(self, cmd: int, file_id: int, p1: int, p2: int, p3: int, path: str) -> tuple[int, int, bytes]:
        if cmd not in (176, 178, 192, 242):
            raise SimReadError(f"blocked non-read CRSM command: {cmd}")
        command = f'AT+CRSM={cmd},{file_id},{p1},{p2},{p3},"{path}"' if path else f"AT+CRSM={cmd},{file_id},{p1},{p2},{p3}"
        try:
            raw = self._transport.exchange(command)
        except AtError as exc:
            raise SimReadError(str(exc)) from exc
        return _parse_crsm(raw)

    def read_ef(self, spec: EFSpec) -> EFCapture:
        try:
            sw1, sw2, meta = self._crsm(192, spec.file_id, 0, 0, 15, spec.path)
            if not _sw_ok(sw1, sw2):
                # Some modems reject pathid on MF-level files like 2FE2; retry without path.
                if spec.path:
                    sw1, sw2, meta = self._crsm(192, spec.file_id, 0, 0, 15, "")
                    path_to_use = "" if _sw_ok(sw1, sw2) else spec.path
                else:
                    path_to_use = spec.path
            else:
                path_to_use = spec.path

            if not _sw_ok(sw1, sw2):
                return EFCapture(
                    spec=spec,
                    ok=False,
                    sw1=sw1,
                    sw2=sw2,
                    raw_hex="",
                    error=f"GET RESPONSE failed with SW={sw1:02X}{sw2:02X}",
                )

            if spec.structure == "ber_tlv":
                return EFCapture(spec=spec, ok=False, sw1=None, sw2=None, raw_hex="", error="BER-TLV EF structure is not supported")

            file_size, record_len, detected_structure = _parse_fcp_or_gsm_metadata(meta, spec.structure)
            if detected_structure == "ber_tlv":
                return EFCapture(spec=spec, ok=False, sw1=sw1, sw2=sw2, raw_hex="", error="BER-TLV EF structure is not supported")
            if detected_structure is not None and detected_structure != spec.structure:
                return EFCapture(
                    spec=spec,
                    ok=False,
                    sw1=sw1,
                    sw2=sw2,
                    raw_hex="",
                    error=f"EF structure mismatch: expected {spec.structure}, card reported {detected_structure}",
                )
            if file_size == 0:
                return EFCapture(spec=spec, ok=False, sw1=sw1, sw2=sw2, raw_hex="", error="empty file size in metadata")

            if spec.structure == "transparent":
                buf = bytearray()
                offset = 0
                while offset < file_size:
                    chunk = min(self._max_chunk, file_size - offset)
                    p1 = (offset >> 8) & 0xFF
                    p2 = offset & 0xFF
                    r_sw1, r_sw2, data = self._crsm(176, spec.file_id, p1, p2, chunk, path_to_use)
                    if not _sw_ok(r_sw1, r_sw2):
                        return EFCapture(
                            spec=spec,
                            ok=False,
                            sw1=r_sw1,
                            sw2=r_sw2,
                            raw_hex=bytes(buf).hex(),
                            error=f"READ BINARY failed at offset {offset} with SW={r_sw1:02X}{r_sw2:02X}",
                        )
                    buf.extend(data[:chunk])
                    if not data:
                        break
                    offset += len(data[:chunk])
                raw_bytes = bytes(buf)
                return EFCapture(
                    spec=spec,
                    ok=True,
                    sw1=0x90,
                    sw2=0x00,
                    raw_hex=raw_bytes.hex(),
                    decoded=decode_ef(spec.file_id, raw_bytes, path=spec.path, app=spec.app),
                )

            # linear_fixed or cyclic
            if spec.structure not in ("linear_fixed", "cyclic"):
                return EFCapture(
                    spec=spec,
                    ok=False,
                    sw1=sw1,
                    sw2=sw2,
                    raw_hex="",
                    error=f"unsupported EF structure: {spec.structure}",
                )
            if not record_len or record_len <= 0:
                return EFCapture(
                    spec=spec,
                    ok=False,
                    sw1=sw1,
                    sw2=sw2,
                    raw_hex="",
                    error=f"record length unavailable for {spec.structure} EF",
                )
            if file_size % record_len != 0:
                return EFCapture(
                    spec=spec,
                    ok=False,
                    sw1=sw1,
                    sw2=sw2,
                    raw_hex="",
                    error=f"invalid metadata: file_size {file_size} not divisible by record_len {record_len}",
                )
            num_records = file_size // record_len
            records: list[bytes] = []
            for rec_idx in range(1, num_records + 1):
                r_sw1, r_sw2, data = self._crsm(178, spec.file_id, rec_idx, 4, record_len, path_to_use)
                if not _sw_ok(r_sw1, r_sw2):
                    return EFCapture(
                        spec=spec,
                        ok=False,
                        sw1=r_sw1,
                        sw2=r_sw2,
                        raw_hex=b"".join(records).hex(),
                        raw_records_hex=tuple(r.hex() for r in records),
                        error=f"READ RECORD {rec_idx} failed with SW={r_sw1:02X}{r_sw2:02X}",
                    )
                if len(data) != record_len:
                    return EFCapture(
                        spec=spec,
                        ok=False,
                        sw1=r_sw1,
                        sw2=r_sw2,
                        raw_hex=b"".join(records).hex(),
                        raw_records_hex=tuple(r.hex() for r in records),
                        error=f"READ RECORD {rec_idx} returned {len(data)} bytes, expected {record_len}",
                    )
                records.append(data)
            return EFCapture(
                spec=spec,
                ok=True,
                sw1=0x90,
                sw2=0x00,
                raw_hex=b"".join(records).hex(),
                raw_records_hex=tuple(r.hex() for r in records),
                decoded=decode_ef(spec.file_id, records, path=spec.path, app=spec.app),
            )
        except SimReadError as exc:
            return EFCapture(spec=spec, ok=False, sw1=None, sw2=None, raw_hex="", error=str(exc))


class PcscAtReader:
    """PC/SC-like SIM reader using AT+CRSM over USB (software emulation).

    Uses the existing AtTransport infrastructure to communicate with
    SIM/USIM cards over Huawei USB modems or any device with AT+CRSM
    support. Provides a SimReader interface compatible with the same
    EF_CATALOG and decoding logic as a real PC/SC reader.

    This is a software emulation layer — it does not require a kernel
    PC/SC smart card service, but presents the same read_ef() interface
    and data output format as a real PC/SC reader would.
    """

    def __init__(self, transport: AtTransport, *, max_chunk: int = 240) -> None:
        self._transport = transport
        self._max_chunk = max_chunk

    def _crsm(self, cmd: int, file_id: int, p1: int, p2: int, p3: int, path: str) -> tuple[int, int, bytes]:
        if cmd not in (176, 178, 192, 242):
            raise SimReadError(f"blocked non-read CRSM command: {cmd}")
        command = f'AT+CRSM={cmd},{file_id},{p1},{p2},{p3},"{path}"' if path else f"AT+CRSM={cmd},{file_id},{p1},{p2},{p3}"
        try:
            raw = self._transport.exchange(command)
        except AtError as exc:
            raise SimReadError(str(exc)) from exc
        return _parse_crsm(raw)

    def read_ef(self, spec: EFSpec) -> EFCapture:
        """Read an Elementary File using AT+CRSM (software PC/SC emulation)."""
        try:
            sw1, sw2, meta = self._crsm(192, spec.file_id, 0, 0, 15, spec.path)
            if not _sw_ok(sw1, sw2):
                # Some modems reject pathid on MF-level files like 2FE2; retry without path.
                if spec.path:
                    sw1, sw2, meta = self._crsm(192, spec.file_id, 0, 0, 15, "")
                    path_to_use = "" if _sw_ok(sw1, sw2) else spec.path
                else:
                    path_to_use = spec.path
            else:
                path_to_use = spec.path

            if not _sw_ok(sw1, sw2):
                return EFCapture(
                    spec=spec,
                    ok=False,
                    sw1=sw1,
                    sw2=sw2,
                    raw_hex="",
                    error=f"GET RESPONSE failed with SW={sw1:02X}{sw2:02X}",
                )

            if spec.structure == "ber_tlv":
                return EFCapture(spec=spec, ok=False, sw1=None, sw2=None, raw_hex="", error="BER-TLV EF structure is not supported")

            file_size, record_len, detected_structure = _parse_fcp_or_gsm_metadata(meta, spec.structure)
            if detected_structure == "ber_tlv":
                return EFCapture(spec=spec, ok=False, sw1=sw1, sw2=sw2, raw_hex="", error="BER-TLV EF structure is not supported")
            if detected_structure is not None and detected_structure != spec.structure:
                return EFCapture(
                    spec=spec,
                    ok=False,
                    sw1=sw1,
                    sw2=sw2,
                    raw_hex="",
                    error=f"EF structure mismatch: expected {spec.structure}, card reported {detected_structure}",
                )
            if file_size == 0:
                return EFCapture(spec=spec, ok=False, sw1=sw1, sw2=sw2, raw_hex="", error="empty file size in metadata")

            if spec.structure == "transparent":
                buf = bytearray()
                offset = 0
                while offset < file_size:
                    chunk = min(self._max_chunk, file_size - offset)
                    p1 = (offset >> 8) & 0xFF
                    p2 = offset & 0xFF
                    r_sw1, r_sw2, data = self._crsm(176, spec.file_id, p1, p2, chunk, path_to_use)
                    if not _sw_ok(r_sw1, r_sw2):
                        return EFCapture(
                            spec=spec,
                            ok=False,
                            sw1=r_sw1,
                            sw2=r_sw2,
                            raw_hex=bytes(buf).hex(),
                            error=f"READ BINARY failed at offset {offset} with SW={r_sw1:02X}{r_sw2:02X}",
                        )
                    buf.extend(data[:chunk])
                    if not data:
                        break
                    offset += len(data[:chunk])
                raw_bytes = bytes(buf)
                return EFCapture(
                    spec=spec,
                    ok=True,
                    sw1=0x90,
                    sw2=0x00,
                    raw_hex=raw_bytes.hex(),
                    decoded=decode_ef(spec.file_id, raw_bytes, path=spec.path, app=spec.app),
                )

            # linear_fixed or cyclic
            if spec.structure not in ("linear_fixed", "cyclic"):
                return EFCapture(
                    spec=spec,
                    ok=False,
                    sw1=sw1,
                    sw2=sw2,
                    raw_hex="",
                    error=f"unsupported EF structure: {spec.structure}",
                )
            if not record_len or record_len <= 0:
                return EFCapture(
                    spec=spec,
                    ok=False,
                    sw1=sw1,
                    sw2=sw2,
                    raw_hex="",
                    error=f"record length unavailable for {spec.structure} EF",
                )
            if file_size % record_len != 0:
                return EFCapture(
                    spec=spec,
                    ok=False,
                    sw1=sw1,
                    sw2=sw2,
                    raw_hex="",
                    error=f"invalid metadata: file_size {file_size} not divisible by record_len {record_len}",
                )
            num_records = file_size // record_len
            records: list[bytes] = []
            for rec_idx in range(1, num_records + 1):
                r_sw1, r_sw2, data = self._crsm(178, spec.file_id, rec_idx, 4, record_len, path_to_use)
                if not _sw_ok(r_sw1, r_sw2):
                    return EFCapture(
                        spec=spec,
                        ok=False,
                        sw1=r_sw1,
                        sw2=r_sw2,
                        raw_hex=b"".join(records).hex(),
                        raw_records_hex=tuple(r.hex() for r in records),
                        error=f"READ RECORD {rec_idx} failed with SW={r_sw1:02X}{r_sw2:02X}",
                    )
                if len(data) != record_len:
                    return EFCapture(
                        spec=spec,
                        ok=False,
                        sw1=r_sw1,
                        sw2=r_sw2,
                        raw_hex=b"".join(records).hex(),
                        raw_records_hex=tuple(r.hex() for r in records),
                        error=f"READ RECORD {rec_idx} returned {len(data)} bytes, expected {record_len}",
                    )
                records.append(data)
            return EFCapture(
                spec=spec,
                ok=True,
                sw1=0x90,
                sw2=0x00,
                raw_hex=b"".join(records).hex(),
                raw_records_hex=tuple(r.hex() for r in records),
                decoded=decode_ef(spec.file_id, records, path=spec.path, app=spec.app),
            )
        except SimReadError as exc:
            return EFCapture(spec=spec, ok=False, sw1=None, sw2=None, raw_hex="", error=str(exc))


class MockSimReader:
    """Deterministic in-memory SIM dataset for offline testing and forensic demonstrations."""

    def __init__(self) -> None:
        # 8933101234567890123 -> nibble swapped
        iccid = bytes.fromhex("98330121436587092143")
        # IMSI 310150123456789
        imsi = bytes.fromhex("083901511032547698")
        # SPN "SIMScope Tel"
        spn = bytes([0x01]) + b"SIMScope Tel" + b"\xff" * 4
        # LOCI: TMSI A1B2C3D4, PLMN 310-150 (13 00 51), LAC 1A2B, T3212 0A, status 00 (updated)
        loci = bytes.fromhex("A1B2C3D41300511A2B0A00")
        # PSLOCI: P-TMSI D4C3B2A1, sig 010203, PLMN 310-150, LAC 1A2B, RAC 05, status 00
        psloci = bytes.fromhex("D4C3B2A10102031300511A2B0500")
        # FPLMN: 310-410 (13 00 14) + FFFFFF
        fplmn = bytes.fromhex("130014FFFFFF")
        # AD: normal (00), 0000, mnc len 3
        ad = bytes.fromhex("00000003")
        phase = bytes.fromhex("03")

        # ADN records (28 bytes each: 14 alpha + 14 BCD block)
        adn1 = b"Alice".ljust(14, b"\xff") + bytes.fromhex("07914151552512F1FFFFFFFFFFFF")
        adn2 = b"Bob".ljust(14, b"\xff") + bytes.fromhex("068155501029FFFFFFFFFFFFFFFF")
        adn3 = b"\xff" * 28

        # MSISDN (28 bytes)
        msisdn1 = b"My Line".ljust(14, b"\xff") + bytes.fromhex("07914151550099F1FFFFFFFFFFFF")

        # LND (28 bytes)
        lnd1 = b"Dispatch".ljust(14, b"\xff") + bytes.fromhex("068199112233FFFFFFFFFFFFFFFF")

        # SMS records: 1 active received_read, 1 deleted (status 0x00) with residual recoverable text!
        # SMSC: +14155550100 (len=7, ton=91, 41 51 55 05 01 F0)
        # Deliver TPDU: 04, sender len 0B ton 91 +14155551234 (41 51 55 15 32 F4), pid 00, dcs 00,
        # SCTS 26-12-17 14:30:00 +00 (62 21 71 41 03 00 00), UDL 05, "Hello" -> C8329BFD06
        sms1_body = bytes.fromhex("0107914151550501F0040B914151551532F400006221714103000005C8329BFD06")
        sms1 = sms1_body.ljust(176, b"\xff")

        # Deleted SMS (status 0x00): "Meet at 9" -> CD72990E0AD34139 -> 09 septets
        sms2_body = bytes.fromhex("0007914151550501F0040B914151559988F700006221619051000009CD72990E0AD34139")
        sms2 = sms2_body.ljust(176, b"\xff")
        sms3 = b"\xff" * 176

        self._transparent: dict[tuple[str, int], bytes] = {
            ("3F00", 0x2FE2): iccid,
            ("3F007F20", 0x6F07): imsi,
            ("3F007F20", 0x6F46): spn,
            ("3F007F20", 0x6F7E): loci,
            ("3F007F20", 0x6F73): psloci,
            ("3F007F20", 0x6F7B): fplmn,
            ("3F007F20", 0x6F38): bytes.fromhex("FF0F"),
            ("3F007FFF", 0x6F38): bytes.fromhex("07"),
            ("3F007F20", 0x6FAD): ad,
            ("3F007F20", 0x6FAE): phase,
        }
        self._records: dict[tuple[str, int], list[bytes]] = {
            ("3F007F10", 0x6F3A): [adn1, adn2, adn3],
            ("3F007F10", 0x6F40): [msisdn1],
            ("3F007F10", 0x6F44): [lnd1],
            ("3F007F10", 0x6F3C): [sms1, sms2, sms3],
        }

    def read_ef(self, spec: EFSpec) -> EFCapture:
        key = (spec.path, spec.file_id)
        if spec.structure == "transparent":
            data = self._transparent.get(key)
            if data is None:
                return EFCapture(spec=spec, ok=False, sw1=0x6A, sw2=0x82, raw_hex="", error="EF not present in mock SIM")
            return EFCapture(
                spec=spec,
                ok=True,
                sw1=0x90,
                sw2=0x00,
                raw_hex=data.hex(),
                decoded=decode_ef(spec.file_id, data, path=spec.path, app=spec.app),
            )
        recs = self._records.get(key)
        if recs is None:
            return EFCapture(spec=spec, ok=False, sw1=0x6A, sw2=0x82, raw_hex="", error="EF not present in mock SIM")
        return EFCapture(
            spec=spec,
            ok=True,
            sw1=0x90,
            sw2=0x00,
            raw_hex=b"".join(recs).hex(),
            raw_records_hex=tuple(r.hex() for r in recs),
            decoded=decode_ef(spec.file_id, recs, path=spec.path, app=spec.app),
        )


def read_ef_catalog(reader: SimReader, catalog: tuple[EFSpec, ...] = EF_CATALOG) -> list[EFCapture]:
    return [reader.read_ef(spec) for spec in catalog]

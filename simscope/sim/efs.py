from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class EFSpec:
    """Metadata describing a standard SIM/USIM Elementary File (3GPP TS 51.011 / 31.102 / ETSI TS 102 221)."""

    file_id: int
    name: str
    app: str        # "MF" | "SIM" | "USIM" | "TELECOM"
    path: str
    structure: str  # "transparent" | "linear_fixed" | "cyclic" | "ber_tlv"
    category: str   # "identity" | "network" | "location" | "contacts" | "messages" | "config"
    mandatory: bool
    access_read: str  # "ALWAYS" | "PIN1" | "ADM"
    standard: str
    description: str

    @property
    def file_id_hex(self) -> str:
        return f"{self.file_id:04X}"

    @property
    def full_key(self) -> tuple[str, str, int]:
        return (self.app, self.path, self.file_id)


EF_CATALOG: tuple[EFSpec, ...] = (
    # MF (3F00)
    EFSpec(0x2FE2, "EF_ICCID", "MF", "3F00", "transparent", "identity", True, "ALWAYS", "ETSI TS 102 221", "Integrated Circuit Card Identifier"),
    # DF_GSM (3F007F20) - 3GPP TS 51.011
    EFSpec(0x6F07, "EF_IMSI", "SIM", "3F007F20", "transparent", "identity", True, "PIN1", "TS 51.011", "International Mobile Subscriber Identity"),
    EFSpec(0x6F46, "EF_SPN", "SIM", "3F007F20", "transparent", "identity", False, "ALWAYS", "TS 51.011", "Service Provider Name"),
    EFSpec(0x6F7E, "EF_LOCI", "SIM", "3F007F20", "transparent", "location", True, "PIN1", "TS 51.011", "Circuit-Switched Location Information (TMSI, MCC, MNC, LAC)"),
    EFSpec(0x6F73, "EF_PSLOCI", "SIM", "3F007F20", "transparent", "location", False, "PIN1", "TS 51.011", "Packet-Switched Location Information (P-TMSI, RAI)"),
    EFSpec(0x6F30, "EF_PLMNsel", "SIM", "3F007F20", "transparent", "network", False, "PIN1", "TS 51.011", "Preferred PLMN Selector"),
    EFSpec(0x6F60, "EF_PLMNwAcT", "SIM", "3F007F20", "transparent", "network", False, "PIN1", "TS 51.011", "User-Controlled PLMN Selector with Access Technology"),
    EFSpec(0x6F7B, "EF_FPLMN", "SIM", "3F007F20", "transparent", "network", True, "PIN1", "TS 51.011", "Forbidden PLMNs"),
    EFSpec(0x6F38, "EF_SST", "SIM", "3F007F20", "transparent", "config", True, "PIN1", "TS 51.011", "SIM Service Table"),
    EFSpec(0x6FAD, "EF_AD", "SIM", "3F007F20", "transparent", "config", True, "ALWAYS", "TS 51.011", "Administrative Data"),
    EFSpec(0x6FAE, "EF_PHASE", "SIM", "3F007F20", "transparent", "config", True, "ALWAYS", "TS 51.011", "SIM Phase Identification"),
    EFSpec(0x6F78, "EF_ACC", "SIM", "3F007F20", "transparent", "config", True, "PIN1", "TS 51.011", "Access Control Class"),
    # ADF_USIM (3F007FFF) - 3GPP TS 31.102
    EFSpec(0x6F38, "EF_UST", "USIM", "3F007FFF", "transparent", "config", True, "PIN1", "TS 31.102", "USIM Service Table"),
    # DF_TELECOM (3F007F10) - 3GPP TS 51.011 / 31.102
    EFSpec(0x6F40, "EF_MSISDN", "TELECOM", "3F007F10", "linear_fixed", "identity", False, "PIN1", "TS 51.011", "Subscriber Phone Number(s)"),
    EFSpec(0x6F3A, "EF_ADN", "TELECOM", "3F007F10", "linear_fixed", "contacts", False, "PIN1", "TS 51.011", "Abbreviated Dialling Numbers (SIM Phonebook)"),
    EFSpec(0x6F4A, "EF_EXT1", "TELECOM", "3F007F10", "linear_fixed", "contacts", False, "PIN1", "TS 51.011", "Extension1 (ADN/MSISDN/LND Overflow Digits)"),
    EFSpec(0x6F44, "EF_LND", "TELECOM", "3F007F10", "cyclic", "contacts", False, "PIN1", "TS 51.011", "Last Number Dialled (Cyclic)"),
    EFSpec(0x6F3C, "EF_SMS", "TELECOM", "3F007F10", "linear_fixed", "messages", False, "PIN1", "TS 51.011", "Short Messages (Active and Deleted SMS Records)"),
    # DF_PHONEBOOK (3F007F105F3A) - 3GPP TS 31.102
    EFSpec(0x4F30, "EF_PBR", "USIM", "3F007F105F3A", "linear_fixed", "contacts", False, "PIN1", "TS 31.102", "Phone Book Reference File (TLV)"),
)

_BY_NAME: dict[str, EFSpec] = {ef.name.upper(): ef for ef in EF_CATALOG}
_BY_PATH_FID: dict[tuple[str, int], EFSpec] = {(ef.path.upper(), ef.file_id): ef for ef in EF_CATALOG}
_BY_APP_FID: dict[tuple[str, int], EFSpec] = {(ef.app.upper(), ef.file_id): ef for ef in EF_CATALOG}


def lookup_ef(identifier: str | int, *, path: str | None = None, app: str | None = None) -> EFSpec | None:
    """Look up an EFSpec by name or by (path/app, file_id). Never resolves ambiguous FIDs without context."""
    if isinstance(identifier, str):
        token = identifier.strip().upper()
        if token in _BY_NAME:
            return _BY_NAME[token]
        if f"EF_{token}" in _BY_NAME:
            return _BY_NAME[f"EF_{token}"]
        try:
            fid = int(token, 16)
        except ValueError:
            return None
    else:
        fid = identifier

    if path:
        found = _BY_PATH_FID.get((path.strip().upper(), fid))
        if found is not None:
            return found
    if app:
        found = _BY_APP_FID.get((app.strip().upper(), fid))
        if found is not None:
            return found
    matches = [ef for ef in EF_CATALOG if ef.file_id == fid]
    if len(matches) == 1:
        return matches[0]
    return None

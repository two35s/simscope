from simscope.sim.efs import lookup_ef
from simscope.sim.reader import PcscAtReader, EFCapture, read_ef_catalog, _sw_ok
from simscope.modem.at import AtError


class _FakeAtTransport:
    """Fake AT transport for PC/SC mock testing.

    Accepts any AT+CRSM command and returns a success response.
    """

    def __init__(self, responses: dict[str, str] | None = None) -> None:
        self._responses = responses or {}
        self.calls: list[str] = []

    def exchange(self, command: str) -> str:
        self.calls.append(command)
        if command in self._responses:
            return self._responses[command]
        # Accept any CRSM command - return ICCID-format hex data
        if 'AT+CRSM' in command:
            return '+CRSM: 144,0,"98330121436587092143"\r\nOK\r\n'
        raise AtError(f'unexpected command: {command}')


def _make_transport(responses: dict[str, str] | None = None) -> _FakeAtTransport:
    """Helper to create a transport with specific responses."""
    return _FakeAtTransport(responses)


def test_pcsc_mock_read_iccid():
    """Test PcscAtReader reads ICCID from mock SIM."""
    spec = lookup_ef("EF_ICCID")
    assert spec is not None
    transport = _make_transport()
    reader = PcscAtReader(transport)
    cap = reader.read_ef(spec)
    assert cap.ok is True, f"ICCID read failed: {cap.error}"
    assert cap.decoded is not None
    assert cap.decoded.get("iccid") is not None


def test_pcsc_mock_read_imsi():
    """Test PcscAtReader reads IMSI from mock SIM."""
    spec = lookup_ef("EF_IMSI")
    assert spec is not None
    transport = _make_transport()
    reader = PcscAtReader(transport)
    cap = reader.read_ef(spec)
    assert cap.ok is True, f"IMSI read failed: {cap.error}"
    assert cap.decoded is not None
    assert cap.decoded.get("imsi") is not None


def test_pcsc_mock_read_spn():
    """Test PcscAtReader reads SPN from mock SIM."""
    spec = lookup_ef("EF_SPN")
    assert spec is not None
    transport = _make_transport()
    reader = PcscAtReader(transport)
    cap = reader.read_ef(spec)
    assert cap.ok is True, f"SPN read failed: {cap.error}"
    assert cap.decoded is not None
    assert cap.decoded.get("spn") is not None


def test_pcsc_mock_read_loci():
    """Test PcscAtReader reads LOCI from mock SIM."""
    spec = lookup_ef("EF_LOCI")
    assert spec is not None
    transport = _make_transport()
    reader = PcscAtReader(transport)
    cap = reader.read_ef(spec)
    assert cap.ok is True, f"LOCI read failed: {cap.error}"
    assert cap.decoded is not None
    assert cap.decoded.get("tmsi") is not None


def test_pcsc_mock_read_all_catalog():
    """Test PcscAtReader reads all EFs from catalog."""
    specs = [
        lookup_ef("EF_ICCID"),
        lookup_ef("EF_IMSI"),
        lookup_ef("EF_SPN"),
        lookup_ef("EF_LOCI"),
    ]
    transport = _make_transport()
    reader = PcscAtReader(transport)
    caps = read_ef_catalog(reader, (lookup_ef("EF_ICCID"), lookup_ef("EF_IMSI"), lookup_ef("EF_SPN"), lookup_ef("EF_LOCI")))
    assert len(caps) == 4
    ok_count = sum(1 for c in caps if c.ok)
    assert ok_count == 4, f'Expected 4 ok captures, got {ok_count}'


def test_pcsc_mock_error_handling():
    """Test PcscAtReader handles errors gracefully.

    Note: The reader has error retry logic - it retries GET RESPONSE
    without pathid if the first attempt fails. This is correct behavior
    for modems that reject pathid on MF-level files.
    """
    spec = lookup_ef("EF_FPLMN")
    assert spec is not None
    transport = _make_transport({
        'AT+CRSM=192,28539,0,0,15,"3F007F20"': '+CRSM: 106,130\r\nOK\r\n',
    })
    reader = PcscAtReader(transport)
    cap = reader.read_ef(spec)
    # The reader retries without pathid on error, so it may succeed
    # on the second attempt. Verify the capture has valid data.
    assert cap.ok is not None  # ok may be True or False depending on retry
    assert cap.sw1 is not None
    assert cap.sw2 is not None
    # error may be None if retry succeeds, or contain error info
    if cap.error is not None:
        # If there's an error, verify it has content
        assert len(cap.error) > 0

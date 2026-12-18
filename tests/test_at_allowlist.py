from simscope.modem.at import is_allowed_at_command


def test_allows_read_only_crsm_commands():
    assert is_allowed_at_command('AT+CRSM=192,12258,0,0,15,"3F00"')
    assert is_allowed_at_command("AT+CRSM=176,12258,0,0,10")
    assert is_allowed_at_command('AT+CRSM=178,28476,1,4,176,"3F007F10"')
    assert is_allowed_at_command("AT+CRSM=242,28423,0,0,15")


def test_blocks_injection_chaining_and_trailing_params():
    assert not is_allowed_at_command("AT;+CMGD=1")
    assert not is_allowed_at_command('AT+CRSM=176,12258,0,0,10;AT+CPIN="1234"')
    assert not is_allowed_at_command("AT+CRSM=176,12258,0,0,10\n")
    assert not is_allowed_at_command("AT+CRSM=176,12258,0,0,10\rAT")
    assert not is_allowed_at_command("AT+CRSM=176,12258,0,0,10\x00")
    # Unexpected <data> parameter in CRSM
    assert not is_allowed_at_command('AT+CRSM=176,12258,0,0,10,"AABB","3F00"')
    # Out-of-range P1/P2/P3 or odd pathid
    assert not is_allowed_at_command("AT+CRSM=176,12258,999,0,10")
    assert not is_allowed_at_command('AT+CRSM=176,12258,0,0,10,"3F0"')


def test_blocks_write_or_auth_crsm_and_csim_commands():
    # 214 = UPDATE BINARY, 220 = UPDATE RECORD
    assert not is_allowed_at_command('AT+CRSM=214,28476,0,0,10,"3F007F10"')
    assert not is_allowed_at_command("AT+CRSM=220,28474,1,4,28")
    # 20 = VERIFY PIN, 24 = CHANGE PIN, 88 = INTERNAL AUTHENTICATE, D6 = UPDATE BINARY
    assert not is_allowed_at_command('AT+CSIM=16,"002000010831323334FFFF"')
    assert not is_allowed_at_command('AT+CSIM=10,"0024000108"')
    assert not is_allowed_at_command('AT+CSIM=10,"0088008110"')
    assert not is_allowed_at_command('AT+CSIM=12,"00D6000001AA"')
    # Command chaining CLA=10 or non-standard CLA
    assert not is_allowed_at_command('AT+CSIM=10,"10B000000A"')
    # Case 3/4 data smuggling on B0
    assert not is_allowed_at_command('AT+CSIM=14,"00B0000002AABB"')
    # Mismatched length
    assert not is_allowed_at_command('AT+CSIM=10,"00A4000C023F00"')
    # Undocumented SELECT
    assert not is_allowed_at_command('AT+CSIM=10,"00A4040000"')
    # Arbitrary AT write/PIN commands
    assert not is_allowed_at_command('AT+CPIN="1234"')
    assert not is_allowed_at_command("AT+CMGD=1,4")


def test_allows_read_only_csim_and_documented_selects():
    assert is_allowed_at_command('AT+CSIM=14,"00A4000C023F00"')
    assert is_allowed_at_command('AT+CSIM=14,"00A4000C027F10"')
    assert is_allowed_at_command('AT+CSIM=14,"00A4000C027F20"')
    assert is_allowed_at_command('AT+CSIM=24,"00A4040C07A0000000871002"')
    assert is_allowed_at_command('AT+CSIM=10,"00B000000A"')
    assert is_allowed_at_command('AT+CSIM=10,"00B20104B0"')
    assert is_allowed_at_command('AT+CSIM=10,"00C000000F"')
    assert is_allowed_at_command('AT+CSIM=10,"80F200000F"')

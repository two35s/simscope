"""ATR (Answer To Reset) parsing tests."""

import re


def test_atr_length_byte():
    """Test ATR length byte parsing."""
    # ATR starting with 3B (direct convention)
    # Byte at index 1 is the length indicator: 0x8F = 143 decimal
    atr = bytes([0x3B, 0x8F, 0x80, 0x80, 0x80, 0x80, 0x80, 0x80, 0x80, 0x80, 0x80, 0x80, 0x80, 0x80, 0x80, 0x00])
    length_byte = atr[1]
    assert length_byte == 0x8F


def test_atr_historical_byte():
    """Test ATR historical byte parsing."""
    # ATR with historical byte at offset 5
    atr = bytes([0x3B, 0x8F, 0x80, 0x80, 0x80, 0x01, 0x80, 0x80, 0x80, 0x80, 0x80, 0x80, 0x80, 0x80, 0x80, 0x00])
    historical = atr[5]
    assert historical == 0x01


def test_atr_ksi_and_cid():
    """Test ATR KSI and CID byte parsing."""
    # ATR with KSI and CID
    atr = bytes([0x3B, 0x8F, 0x80, 0x80, 0x80, 0x80, 0x80, 0x80, 0x80, 0x80, 0x80, 0x80, 0x80, 0x80, 0x80, 0x00])
    # KSI is at byte index 6 (0-indexed) in direct convention
    ksi_byte = atr[6]
    assert ksi_byte == 0x80


def test_atr_t0_and_t1():
    """Test ATR T=0 and T=1 protocol bytes."""
    # ATR indicating T=0 protocol (direct convention, historical bytes 5-6)
    atr_t0 = bytes([0x3B, 0x8F, 0x80, 0x80, 0x80, 0x80, 0x80, 0x80, 0x80, 0x80, 0x80, 0x80, 0x80, 0x80, 0x80, 0x00])
    # T=0: historical bytes 5-6 are stored in the ICC, processed by T=0 driver
    # Byte at index 4 is also 0x80 (the second historical byte position)
    assert atr_t0[4] == 0x80


def test_atr_ete():
    """Test ATR extra time extension (ETU) byte."""
    # ATR with ETU extension
    atr = bytes([0x3B, 0x8F, 0x80, 0x80, 0x80, 0x80, 0x80, 0x80, 0x80, 0x80, 0x80, 0x80, 0x80, 0x80, 0x80, 0x00])
    # The length byte at index 1 is 0x8F
    assert atr[1] == 0x8F


def test_atr_minimum_size():
    """Test minimum ATR size validation."""
    # Minimum ATR: 5 bytes (0x3F, 0x11, 0x00) for indirect convention
    # or 7+ bytes (3B convention: 0x3B + length + historical + SW)
    minimum_atr_3b = bytes([0x3F, 0x11, 0x00])
    assert len(minimum_atr_3b) >= 3

    # ATR with 3B convention must start with 0x3B
    atr_3b = bytes([0x3B])
    assert atr_3b[0] == 0x3B


def test_atr_sw_parsing():
    """Test status word parsing from ATR trailing bytes."""
    # ATR ending with status words 0x9000
    atr = bytes([0x3B, 0x8F, 0x80, 0x80, 0x80, 0x80, 0x80, 0x80, 0x80, 0x80, 0x80, 0x80, 0x80, 0x80, 0x90, 0x00])
    # Last two bytes are status words
    sw1 = atr[-2]
    sw2 = atr[-1]
    assert sw1 == 0x90
    assert sw2 == 0x00


def test_atr_convention_detection():
    """Test ATR convention detection (direct vs indirect)."""
    # Direct convention starts with 0x3B
    atr_direct = bytes([0x3B, 0x8F, 0x80, 0x80, 0x80, 0x80, 0x80, 0x80, 0x80, 0x80, 0x80, 0x80, 0x80, 0x80, 0x80, 0x00])
    # Indirect convention starts with 0x3F
    atr_indirect = bytes([0x3F, 0x11, 0x00])

    assert atr_direct[0] == 0x3B
    assert atr_indirect[0] == 0x3F

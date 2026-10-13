import dis
from types import SimpleNamespace

import pytest

from scripts.audit_caopanshou_e01 import parse_table


def test_exception_starts_are_absolute_not_cumulative():
    # Two disjoint protected ranges; second start must remain 20, not 26.
    blob = bytes([0x81, 2, 8, 0, 0x8A, 3, 15, 3])
    assert parse_table(blob) == [
        dict(start=2, end=6, target=16, depth=0, lasti=False),
        dict(start=20, end=26, target=30, depth=1, lasti=True),
    ]
    assert parse_table(blob) == [dict(e._asdict()) for e in
                                 dis._parse_exception_table(SimpleNamespace(co_exceptiontable=blob))]


def test_real_captured_first_entry_and_multibyte_values():
    assert parse_table(bytes.fromhex("8e4a126a1c00")) == [
        dict(start=28, end=1344, target=5432, depth=0, lasti=False)
    ]


def test_truncated_entry_does_not_silently_pass():
    with pytest.raises(IndexError):
        parse_table(bytes([0x81, 2]))

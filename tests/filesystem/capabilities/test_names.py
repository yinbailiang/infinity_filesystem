"""名称语义预设的行为契约。"""

from __future__ import annotations

import pytest

from infinity_filesystem import InfFsInvalidPathError
from infinity_filesystem.filesystem.capabilities import (
    CASEFOLD_NAMES,
    NFD_CASEFOLD_NAMES,
    POSIX_NAMES,
    WINDOWS_NAMES,
)


def test_posix_names_is_case_sensitive() -> None:
    assert POSIX_NAMES.fold('A.infd') == 'A.infd'
    assert POSIX_NAMES.fold('A.infd') != POSIX_NAMES.fold('a.infd')
    POSIX_NAMES.validate('a.infd')
    for bad in ('', '.', '..', 'a/b', 'a\x00b'):
        with pytest.raises(InfFsInvalidPathError):
            POSIX_NAMES.validate(bad)


def test_casefold_names_equates_case_variants() -> None:
    assert CASEFOLD_NAMES.fold('STRASSE') == CASEFOLD_NAMES.fold('Straße')
    assert CASEFOLD_NAMES.fold('A.infd') == CASEFOLD_NAMES.fold('a.infd')


def test_nfd_casefold_names_is_normalization_insensitive() -> None:
    composed = '\u00e9'
    decomposed = 'e\u0301'
    assert NFD_CASEFOLD_NAMES.fold(composed) == NFD_CASEFOLD_NAMES.fold(decomposed)
    assert NFD_CASEFOLD_NAMES.fold('\u00c9') == NFD_CASEFOLD_NAMES.fold(decomposed)


def test_windows_names_strips_trailing_dots_and_spaces() -> None:
    assert WINDOWS_NAMES.fold('a. ') == WINDOWS_NAMES.fold('A')
    WINDOWS_NAMES.validate('a.infd')
    for bad in ('con.txt', 'PRN', 'a:b', 'a\x01b'):
        with pytest.raises(InfFsInvalidPathError):
            WINDOWS_NAMES.validate(bad)

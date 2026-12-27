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
    for bad in ('', '.', '..', 'a/b', 'a\x00b', 'a' * 256):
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


def test_windows_names_is_normalization_sensitive() -> None:
    assert WINDOWS_NAMES.fold('\u00e9') != WINDOWS_NAMES.fold('e\u0301')
    assert WINDOWS_NAMES.fold('\u00c9') != WINDOWS_NAMES.fold('E\u0301')


def test_windows_names_uses_simple_pairwise_upcase() -> None:
    assert WINDOWS_NAMES.fold('\u00e9') == '\u00c9'
    assert WINDOWS_NAMES.fold('\u03bc') == '\u039c'  # μ → Μ
    assert WINDOWS_NAMES.fold('\u1f80') == '\u1f88'  # ᾀ → ᾈ（title 单字符回退）
    assert WINDOWS_NAMES.fold('\u01c6') == '\u01c4'  # ǆ → Ǆ


def test_windows_names_does_not_fully_fold_special_cases() -> None:
    assert WINDOWS_NAMES.fold('Stra\u00dfe') != WINDOWS_NAMES.fold('STRASSE')
    assert WINDOWS_NAMES.fold('\u00df') == '\u00df'
    assert WINDOWS_NAMES.fold('\u1e9e') == '\u1e9e'
    assert WINDOWS_NAMES.fold('\u00b5') != WINDOWS_NAMES.fold('\u03bc')  # µ 不映射到 Μ
    assert WINDOWS_NAMES.fold('\u03c2') != WINDOWS_NAMES.fold('\u03c3')  # ς 不映射到 Σ
    assert WINDOWS_NAMES.fold('\u0131') != WINDOWS_NAMES.fold('i')  # ı 不映射到 I
    assert WINDOWS_NAMES.fold('\u0130') != WINDOWS_NAMES.fold('i')
    assert WINDOWS_NAMES.fold('\u017f') != WINDOWS_NAMES.fold('s')  # ſ 不映射到 S
    assert WINDOWS_NAMES.fold('\u212a') != WINDOWS_NAMES.fold('K')  # Kelvin 等符号不映射
    assert WINDOWS_NAMES.fold('\u212b') != WINDOWS_NAMES.fold('\u00c5')
    assert WINDOWS_NAMES.fold('\ufb01le') != WINDOWS_NAMES.fold('file')
    assert WINDOWS_NAMES.fold('\u01c5') == '\u01c5'  # 标题体 ǅ 不映射
    assert WINDOWS_NAMES.fold('\u01c5') != WINDOWS_NAMES.fold('\u01c4')


def test_windows_names_keeps_unicode_51_freeze() -> None:
    assert WINDOWS_NAMES.fold('\u10d0') != WINDOWS_NAMES.fold('\u1c90')  # 格鲁吉亚字母后增大写
    assert WINDOWS_NAMES.fold('\u019b') != WINDOWS_NAMES.fold('\ua7dc')  # ƛ / Ƛ
    assert WINDOWS_NAMES.fold('\U00010428') != WINDOWS_NAMES.fold('\U00010400')  # 补充平面不在表内


def test_windows_names_validation_uses_utf16_code_units() -> None:
    WINDOWS_NAMES.validate('\u6c49' * 200)  # 600 UTF-8 字节，但仅 200 个 UTF-16 码元
    WINDOWS_NAMES.validate('a' * 255)
    WINDOWS_NAMES.validate('\U00010428' * 127)  # 254 个 UTF-16 码元
    with pytest.raises(InfFsInvalidPathError):
        WINDOWS_NAMES.validate('a' * 256)
    with pytest.raises(InfFsInvalidPathError):
        WINDOWS_NAMES.validate('\U00010428' * 128)


def test_windows_names_validation_rejects_superscript_reserved_names() -> None:
    for bad in ('COM\u00b9', 'com\u00b2.txt', 'LPT\u00b3', 'NUL.tar.gz'):
        with pytest.raises(InfFsInvalidPathError):
            WINDOWS_NAMES.validate(bad)
    for good in ('COM10', 'conifer', 'native.txt'):
        WINDOWS_NAMES.validate(good)


def test_windows_names_validation_rejects_invalid_path_syntax() -> None:
    for bad in ('', '.', '..', 'a/b', 'a\x00b'):
        with pytest.raises(InfFsInvalidPathError):
            WINDOWS_NAMES.validate(bad)

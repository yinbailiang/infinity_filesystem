"""InfFs 异常层次：路径 / 访问 / 能力三族。"""

from __future__ import annotations

from typing import Any, cast

import pytest

from infinity_filesystem import (
    InfFsAccessError,
    InfFsCapabilityError,
    InfFsDirectoryNotEmptyError,
    InfFsError,
    InfFsInvalidPathError,
    InfFsIOError,
    InfFsIsADirectoryError,
    InfFsMountConflictError,
    InfFsMountNotFoundError,
    InfFsNotADirectoryError,
    InfFsNotFoundError,
    InfFsPathError,
    InfFsPathEscapeError,
    InfFsPermissionError,
    InfFsReadOnlyError,
    InfFsUnknownCapabilityError,
    InfFsUnsupportedCapabilityError,
)
from infinity_filesystem.filesystem import Absent


def test_path_errors_share_a_base() -> None:
    for error in (
        InfFsInvalidPathError,
        InfFsNotFoundError,
        InfFsNotADirectoryError,
        InfFsIsADirectoryError,
        InfFsPathEscapeError,
        InfFsMountNotFoundError,
        InfFsMountConflictError,
        InfFsDirectoryNotEmptyError,
    ):
        assert issubclass(error, InfFsPathError)
        assert not issubclass(error, InfFsAccessError)


def test_access_errors_share_a_base() -> None:
    assert issubclass(InfFsPermissionError, InfFsAccessError)
    assert issubclass(InfFsReadOnlyError, InfFsAccessError)
    assert not issubclass(InfFsPermissionError, InfFsPathError)


def test_capability_errors_share_a_base() -> None:
    assert issubclass(InfFsUnsupportedCapabilityError, InfFsCapabilityError)
    assert issubclass(InfFsUnknownCapabilityError, InfFsCapabilityError)
    assert not issubclass(InfFsUnknownCapabilityError, InfFsPathError)


def test_io_error_is_standalone() -> None:
    assert issubclass(InfFsIOError, InfFsError)
    assert not issubclass(InfFsIOError, InfFsPathError)
    assert not issubclass(InfFsIOError, InfFsCapabilityError)


def test_absent_requires_path_or_access_error() -> None:
    absent = Absent(error=InfFsNotFoundError('missing'))
    assert isinstance(absent.error, InfFsPathError)
    assert isinstance(Absent(error=InfFsPermissionError('denied')).error, InfFsAccessError)
    with pytest.raises(TypeError):
        Absent(error=cast(Any, InfFsIOError('boom')))

"""InfFs 异常层次测试。"""

from __future__ import annotations

from infinity_filesystem.errors import (
    InfFsAlreadyExistsError,
    InfFsDirectoryNotEmptyError,
    InfFsError,
    InfFsInvalidPathError,
    InfFsIOError,
    InfFsIsADirectoryError,
    InfFsMountConflictError,
    InfFsMountNotFoundError,
    InfFsNotADirectoryError,
    InfFsNotFoundError,
    InfFsPathEscapeError,
    InfFsPermissionError,
    InfFsReadOnlyError,
    InfFsUnsupportedOperationError,
)
from infinity_filesystem.path import StandardPath

ERROR_TYPES = [
    InfFsInvalidPathError,
    InfFsMountNotFoundError,
    InfFsMountConflictError,
    InfFsPathEscapeError,
    InfFsReadOnlyError,
    InfFsPermissionError,
    InfFsIOError,
    InfFsNotFoundError,
    InfFsAlreadyExistsError,
    InfFsDirectoryNotEmptyError,
    InfFsNotADirectoryError,
    InfFsIsADirectoryError,
    InfFsUnsupportedOperationError,
]


def test_all_errors_inherit_base() -> None:
    for error_type in ERROR_TYPES:
        assert issubclass(error_type, InfFsError)


def test_error_carries_path_and_message() -> None:
    path = StandardPath('/project/app.infd')
    error = InfFsNotFoundError('路径不存在', path=path)
    assert str(error) == '路径不存在'
    assert error.path == path


def test_error_path_defaults_to_none() -> None:
    assert InfFsError('boom').path is None


def test_errors_are_not_oserror() -> None:
    assert not issubclass(InfFsError, OSError)


def test_with_path_rebases_type_message_and_path() -> None:
    error = InfFsPermissionError('拒绝', path=StandardPath('/a'))
    rebased = error.with_path(StandardPath('/b'))
    assert type(rebased) is InfFsPermissionError
    assert str(rebased) == '拒绝'
    assert rebased.path == StandardPath('/b')

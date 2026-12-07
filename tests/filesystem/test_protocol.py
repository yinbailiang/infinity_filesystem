"""文件系统能力协议测试：注册、探测、获取与 acquire DSL。"""

from dataclasses import dataclass
from typing import Any, cast

import pytest

from infinity_filesystem import InfFsNotFoundError, InfFsUnsupportedOperationError, StandardPath
from infinity_filesystem.filesystem import (
    Absent,
    Capability,
    FileSystemMixin,
    Known,
    Unknown,
    Unsupported,
    acquire,
    capability,
)

PATH = StandardPath('/probe')


@dataclass(frozen=True)
class ReadBytesCapability(Capability):
    data: bytes


@dataclass(frozen=True)
class SizeCapability(Capability):
    size: int


@dataclass(frozen=True)
class RejectedCapability(Capability):
    reason: str


class FakeFileSystem(FileSystemMixin):
    @capability
    def _read_bytes(self, path: StandardPath) -> ReadBytesCapability:
        return ReadBytesCapability(kind='read-bytes', data=str(path).encode())

    @capability
    def _size(self, path: StandardPath) -> SizeCapability:
        return SizeCapability(kind='size', size=len(str(path)))

    @capability
    def _rejected(self, path: StandardPath) -> RejectedCapability:
        raise InfFsUnsupportedOperationError('backend rejects', path=path)


class DerivedFileSystem(FakeFileSystem):
    """继承已注册的能力 handler。"""


def test_probe_returns_known_for_registered_handler() -> None:
    result = FakeFileSystem().probe_capability(PATH, ReadBytesCapability)
    assert isinstance(result, Known)
    assert result.capability == ReadBytesCapability(kind='read-bytes', data=b'/probe')


def test_probe_returns_unknown_for_unregistered_capability() -> None:
    assert isinstance(FakeFileSystem().probe_capability(PATH, Capability), Unknown)


def test_probe_returns_unsupported_when_handler_rejects() -> None:
    assert isinstance(FakeFileSystem().probe_capability(PATH, RejectedCapability), Unsupported)


def test_probe_returns_absent_when_path_missing() -> None:
    class MissingFileSystem(FileSystemMixin):
        @capability
        def _read_bytes(self, path: StandardPath) -> ReadBytesCapability:
            raise InfFsNotFoundError('missing', path=path)

    assert isinstance(MissingFileSystem().probe_capability(PATH, ReadBytesCapability), Absent)


def test_probe_sees_inherited_handlers() -> None:
    result = DerivedFileSystem().probe_capability(PATH, SizeCapability)
    assert isinstance(result, Known)
    assert result.capability.size == len('/probe')


def test_acquire_returns_bound_capability() -> None:
    assert FakeFileSystem().acquire_capability(PATH, ReadBytesCapability).data == b'/probe'


def test_acquire_raises_for_unregistered_capability() -> None:
    with pytest.raises(InfFsUnsupportedOperationError) as excinfo:
        FakeFileSystem().acquire_capability(PATH, Capability)
    assert excinfo.value.path == PATH


def test_acquire_propagates_handler_rejection() -> None:
    with pytest.raises(InfFsUnsupportedOperationError):
        FakeFileSystem().acquire_capability(PATH, RejectedCapability)


def test_acquire_dsl_returns_tuple_in_request_order() -> None:
    read, size = acquire[ReadBytesCapability, SizeCapability](FakeFileSystem())(PATH)
    assert read.data == b'/probe'
    assert size.size == len('/probe')


def test_capability_decorator_rejects_non_capability_return() -> None:
    def bad_handler(self: object, path: StandardPath) -> bytes:
        return b''

    with pytest.raises(TypeError):
        capability(cast(Any, bad_handler))


def test_functional_subclass_cannot_be_instantiated_directly() -> None:
    with pytest.raises(NotImplementedError):
        cast(Any, acquire)(FakeFileSystem())

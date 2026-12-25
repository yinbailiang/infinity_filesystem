"""文件系统能力协议测试：注册、解析、探测与获取。"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any, ClassVar, TypeForm, cast

import pytest

from infinity_filesystem import (
    InfFsNotFoundError,
    InfFsUnknownCapabilityError,
    InfFsUnsupportedCapabilityError,
    StandardPath,
)
from infinity_filesystem.filesystem import (
    Absent,
    Capability,
    FileSystem,
    Resolved,
    Unknown,
    Unsupported,
    acquire,
    resolve,
)
from infinity_filesystem.filesystem.capabilities import POSIX_NAMES, NameSemantics
from infinity_filesystem.filesystem.protocol import GenericFunctional

PATH = StandardPath('/probe')


class NoopHandler:
    """记录激活与释放次数的最小处理器。"""

    def __init__(self) -> None:
        self.opened = 0
        self.closed = 0

    def open(self) -> None:
        self.opened += 1

    def close(self) -> None:
        self.closed += 1


class ReadBytesCapability(Capability):
    kind: ClassVar[str] = 'read-bytes'

    def __init__(self, data: bytes) -> None:
        self.data = data
        self.handler = NoopHandler()

    def __enter__(self) -> NoopHandler:
        self.handler.open()
        return self.handler

    def __exit__(self, *exc: object) -> None:
        self.handler.close()


class SizeCapability(Capability):
    kind: ClassVar[str] = 'size'

    def __init__(self, size: int) -> None:
        self.size = size

    def __enter__(self) -> NoopHandler:
        return NoopHandler()

    def __exit__(self, *exc: object) -> None:
        pass


class RejectedCapability(Capability):
    kind: ClassVar[str] = 'rejected'

    def __enter__(self) -> NoopHandler:
        return NoopHandler()

    def __exit__(self, *exc: object) -> None:
        pass


class DuplicateKindCapability(Capability):
    kind: ClassVar[str] = 'duplicate-kind'


class FakeInode:
    f_pos: int = 0

    @property
    def canonical_path(self) -> StandardPath:
        return PATH

    @property
    def name_semantics(self) -> NameSemantics:
        return POSIX_NAMES

    def probe[CapabilityType: Capability](
        self, capability: TypeForm[CapabilityType]
    ) -> CapabilityType | Unsupported | Unknown:
        cap_type = cast(type[Capability], capability)
        if cap_type is ReadBytesCapability:
            return cast(CapabilityType, ReadBytesCapability(str(PATH).encode()))
        if cap_type is SizeCapability:
            return cast(CapabilityType, SizeCapability(len(str(PATH))))
        if cap_type is RejectedCapability:
            return Unsupported
        return Unknown


class FakeFileSystem:
    def resolve(self, path: StandardPath) -> Resolved:
        return FakeInode()


class MissingFileSystem:
    def resolve(self, path: StandardPath) -> Resolved:
        return Absent(InfFsNotFoundError('missing', path=path))


def test_capability_registers_by_kind() -> None:
    assert Capability.get_capability('read-bytes') is ReadBytesCapability
    assert dict(Capability.list_capabilities())['read-bytes'] is ReadBytesCapability
    assert Capability.require_capabilities('read-bytes', 'size') == (ReadBytesCapability, SizeCapability)


def test_require_capabilities_rejects_unknown_kind() -> None:
    with pytest.raises(RuntimeError, match='missing-kind'):
        Capability.require_capabilities('missing-kind')


def test_capability_requires_non_empty_kind() -> None:
    with pytest.raises(TypeError):
        type('MissingKind', (Capability,), {})
    with pytest.raises(TypeError):
        type('BlankKind', (Capability,), {'kind': '   '})


def test_capability_kind_must_be_unique() -> None:
    assert Capability.get_capability('duplicate-kind') is DuplicateKindCapability
    with pytest.raises(ValueError):
        type('DuplicateKind', (Capability,), {'kind': 'duplicate-kind'})
    assert Capability.get_capability('duplicate-kind') is DuplicateKindCapability


def test_resolve_returns_inode_or_absent() -> None:
    assert isinstance(FakeFileSystem().resolve(PATH), FakeInode)
    absent = MissingFileSystem().resolve(PATH)
    assert isinstance(absent, Absent)
    assert isinstance(absent.error, InfFsNotFoundError)


def test_resolve_helper_preserves_order() -> None:
    file_system = FakeFileSystem()
    first, second = resolve(file_system, PATH, PATH)
    assert isinstance(first, FakeInode)
    assert isinstance(second, FakeInode)


def test_probe_returns_capability_unknown_or_unsupported() -> None:
    resolved = FakeFileSystem().resolve(PATH)
    assert not isinstance(resolved, Absent)
    read = resolved.probe(ReadBytesCapability)
    assert isinstance(read, ReadBytesCapability)
    assert read.data == b'/probe'
    assert resolved.probe(Capability) is Unknown
    assert resolved.probe(RejectedCapability) is Unsupported


def test_acquire_returns_capability_tuple_in_request_order() -> None:
    read, size = acquire[ReadBytesCapability, SizeCapability](FakeFileSystem(), PATH)
    assert read.data == b'/probe'
    assert size.size == len('/probe')


def test_acquire_does_not_activate_capability() -> None:
    (read,) = acquire[ReadBytesCapability](FakeFileSystem(), PATH)
    assert read.handler.opened == 0
    with read as handler:
        assert handler is read.handler
        assert read.handler.opened == 1
    assert read.handler.closed == 1


def test_acquire_raises_unknown_for_unregistered_capability() -> None:
    with pytest.raises(InfFsUnknownCapabilityError) as excinfo:
        acquire[Capability](FakeFileSystem(), PATH)
    assert excinfo.value.path == PATH


def test_acquire_propagates_unsupported_capability() -> None:
    with pytest.raises(InfFsUnsupportedCapabilityError):
        acquire[RejectedCapability](FakeFileSystem(), PATH)


def test_acquire_reraises_absent_error() -> None:
    with pytest.raises(InfFsNotFoundError):
        acquire[ReadBytesCapability](MissingFileSystem(), PATH)


def test_acquire_rejects_invalid_requests() -> None:
    with pytest.raises(TypeError):
        cast(Any, acquire)[()]
    with pytest.raises(TypeError):
        cast(Any, acquire)[42]


def test_functional_subclass_cannot_be_instantiated_directly() -> None:
    with pytest.raises(NotImplementedError):
        cast(Any, acquire)(FakeFileSystem())


def test_generic_functional_accepts_runtime_subscription() -> None:
    class Acceptable(GenericFunctional[[FileSystem, StandardPath], tuple[Capability]]):
        __slots__ = ()

        def __class_getitem__(cls, item: Any) -> Callable[[FileSystem, StandardPath], tuple[Capability]]:
            raise NotImplementedError

    assert Acceptable.__class_getitem__ is not None


def test_generic_functional_requires_runtime_subscription() -> None:
    with pytest.raises(TypeError):
        type(
            'MissingSubscription',
            (GenericFunctional[[FileSystem, StandardPath], tuple[Capability]],),
            {},
        )


def test_generic_functional_rejects_wrong_subscription_arity() -> None:
    def subscribe(cls: object) -> Callable[[FileSystem, StandardPath], tuple[Capability]]:
        raise NotImplementedError

    with pytest.raises(TypeError):
        type(
            'WrongArity',
            (GenericFunctional[[FileSystem, StandardPath], tuple[Capability]],),
            {'__class_getitem__': subscribe},
        )


def test_generic_functional_rejects_non_callable_return_annotation() -> None:
    def subscribe(cls: object, item: object) -> bytes:
        return b''

    with pytest.raises(TypeError):
        type(
            'NonCallable',
            (GenericFunctional[[FileSystem, StandardPath], tuple[Capability]],),
            {'__class_getitem__': subscribe},
        )


def test_generic_functional_rejects_new_override() -> None:
    def subscribe(cls: object, item: object) -> Callable[[FileSystem, StandardPath], tuple[Capability]]:
        raise NotImplementedError

    def construct(cls: object, *args: object, **kwargs: object) -> object:
        raise NotImplementedError

    with pytest.raises(TypeError):
        type(
            'NewOverride',
            (GenericFunctional[[FileSystem, StandardPath], tuple[Capability]],),
            {'__class_getitem__': subscribe, '__new__': construct},
        )

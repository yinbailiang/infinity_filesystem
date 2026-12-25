"""能力类别判定：写类能力与已知能力族。"""

from __future__ import annotations

from types import TracebackType
from typing import ClassVar

from infinity_filesystem.filesystem import Capability
from infinity_filesystem.filesystem.capabilities import (
    KNOWN_CAPABILITIES,
    AclReadCapability,
    AclWriteCapability,
    PosixModeReadCapability,
    PosixModeWriteCapability,
    ReadableDirectoryCapability,
    ReadableFileCapability,
    ReadableMountCapability,
    SeekableFileCapability,
    StatCapability,
    SyncCapability,
    TruncateFileCapability,
    WritableDirectoryCapability,
    WritableFileCapability,
    WritableMountCapability,
    is_known_capability,
)
from infinity_filesystem.filesystem.protocol import CapabilityHandler

KNOWN = (
    ReadableFileCapability,
    WritableFileCapability,
    SeekableFileCapability,
    TruncateFileCapability,
    ReadableDirectoryCapability,
    WritableDirectoryCapability,
    StatCapability,
    SyncCapability,
    ReadableMountCapability,
    WritableMountCapability,
    PosixModeReadCapability,
    PosixModeWriteCapability,
    AclReadCapability,
    AclWriteCapability,
)


class ForeignCapability(Capability):
    kind: ClassVar[str] = 'classification-foreign'

    def __enter__(self) -> CapabilityHandler:
        raise NotImplementedError

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        return None


def test_known_capabilities_cover_the_library_families() -> None:
    assert frozenset(KNOWN) == KNOWN_CAPABILITIES
    for capability in KNOWN:
        assert is_known_capability(capability)


def test_foreign_capability_is_not_known() -> None:
    assert not is_known_capability(ForeignCapability)

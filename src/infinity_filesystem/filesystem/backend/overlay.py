"""Overlay 文件系统：上层可写、下层只读，按策略合并视图。"""

from __future__ import annotations

import hashlib
import logging
from collections.abc import Iterator
from enum import StrEnum
from typing import cast

from ...errors import (
    InfFsAlreadyExistsError,
    InfFsDirectoryNotEmptyError,
    InfFsError,
    InfFsInvalidPathError,
    InfFsIsADirectoryError,
    InfFsNotADirectoryError,
    InfFsNotFoundError,
    InfFsUnsupportedOperationError,
)
from ...path import AnyPath, StandardPath
from ..capabilities import (
    Capability,
    CapabilityAwareMixin,
    CaseSensitivity,
    CaseSensitivityCapability,
    is_write_capability,
    probe_capability,
)
from ..helpers import read_bytes, write_bytes
from ..protocol import (
    FileHandle,
    FileInfo,
    FileKind,
    OpenMode,
    ReadableFileSystem,
    WritableFileSystem,
    is_case_sensitive,
    split_backend_path,
    validate_open_mode,
)

__all__ = ['OverlayFileSystem', 'OverlayStrategy']

logger = logging.getLogger(__name__)

_WINDOWS_RESERVED_NAMES = frozenset(
    ['con', 'prn', 'aux', 'nul', *(f'com{i}' for i in range(1, 10)), *(f'lpt{i}' for i in range(1, 10))]
)
_WINDOWS_INVALID_CHARS = frozenset('<>:"/\\|?*')


def _normalize_whiteout_dir(value: AnyPath) -> StandardPath:
    """校验并规范 whiteout 保留目录：upper 根下的单段可移植名称。"""
    raw = StandardPath(value)
    parts = raw.parts[1:] if raw.parts[:1] == ('/',) else raw.parts
    if len(parts) != 1:
        raise InfFsInvalidPathError('whiteout_dir 必须是 upper 根下的单段目录名', path=raw)
    name = parts[0]
    if (
        name in {'.', '..'}
        or name.endswith(('.', ' '))
        or name.split('.', 1)[0].lower() in _WINDOWS_RESERVED_NAMES
        or any(char in _WINDOWS_INVALID_CHARS or ord(char) < 32 for char in name)
    ):
        raise InfFsInvalidPathError('whiteout_dir 名称不可移植', path=raw)
    return StandardPath('/', name)


class OverlayStrategy(StrEnum):
    """同路径同时存在时，读取优先采用哪一层。"""

    UPPER_WINS = 'upper_wins'
    LOWER_WINS = 'lower_wins'


class OverlayFileSystem(CapabilityAwareMixin):
    """两层合并视图：写入只落到上层，删除下层条目时在上层保留 whiteout 标记。

    - 目录始终合并，文件/目录类型冲突时由 ``strategy`` 决定可见层；
    - 写入前会把下层父目录 copy-up 到上层；
    - whiteout 以哈希命名的标记文件存放在 ``whiteout_dir``（默认 ``/.whiteouts``），
      构造时从上层加载，删除下层条目时写入；
    - ``whiteout_dir`` 是保留命名空间，在合并视图中整体隐藏且不可访问；
    - whiteout 键按 ``lower`` 的大小写语义归一化，``case_sensitive`` 为两层均区分时才为 True；
    - 同一 upper 不应被多个 Overlay 实例并发写入，标记写入不保证崩溃一致性。
    """

    __slots__ = (
        '_lower',
        '_strategy',
        '_upper',
        '_whiteout_dir',
        '_whiteouts',
        '_case_sensitive',
        '_whiteout_casefold',
    )

    def __init__(
        self,
        upper: WritableFileSystem,
        lower: ReadableFileSystem,
        *,
        strategy: OverlayStrategy = OverlayStrategy.UPPER_WINS,
        whiteout_dir: AnyPath = '.whiteouts',
    ) -> None:
        """``upper`` 必须可写，``lower`` 只需可读。

        ``whiteout_dir`` 是相对 upper 根的目录名，也接受等价的绝对语言路径；
        多段路径、宿主语义路径与不可移植名称会被拒绝。
        """
        self._upper = upper
        self._lower = lower
        self._strategy = strategy
        self._whiteout_dir = _normalize_whiteout_dir(whiteout_dir)
        self._case_sensitive = is_case_sensitive(upper) and is_case_sensitive(lower)
        self._whiteout_casefold = not is_case_sensitive(lower)
        self._whiteouts: set[tuple[str, ...]] = set()
        self._load_whiteouts()

    @property
    def whiteout_dir(self) -> StandardPath:
        """whiteout 标记目录在 upper 内的绝对语言路径。"""
        return self._whiteout_dir

    @property
    def case_sensitive(self) -> bool:
        """合并视图是否区分大小写（两层均区分时才为 True）。"""
        return self._case_sensitive

    # ---- whiteout 持久化 ----

    @staticmethod
    def _join_parts(parts: tuple[str, ...]) -> StandardPath:
        return StandardPath('/' + '/'.join(parts))

    def _whiteout_key(self, parts: tuple[str, ...]) -> tuple[str, ...]:
        """whiteout 集合的键：仅在下层不区分大小写时折叠。"""
        return tuple(part.casefold() for part in parts) if self._whiteout_casefold else parts

    def _whiteout_marker(self, parts: tuple[str, ...]) -> StandardPath:
        digest = hashlib.sha256(str(self._join_parts(parts)).encode('utf-8')).hexdigest()
        return self._whiteout_dir / digest

    def _load_whiteouts(self) -> None:
        try:
            info = self._upper.stat(self._whiteout_dir)
        except InfFsNotFoundError:
            return
        if info.kind is not FileKind.DIRECTORY:
            raise InfFsNotADirectoryError('whiteout 保留路径不是目录', path=self._whiteout_dir)
        for entry in self._upper.iterdir(self._whiteout_dir):
            if entry.kind is not FileKind.FILE:
                logger.warning('忽略非文件 whiteout 标记: %s', entry.name)
                continue
            try:
                raw = read_bytes(self._upper, self._whiteout_dir / entry.name)
            except InfFsError:
                logger.warning('忽略无法读取的 whiteout 标记: %s', entry.name)
                continue
            try:
                parts = split_backend_path(StandardPath(raw.decode('utf-8')))
            except (UnicodeDecodeError, InfFsInvalidPathError):
                logger.warning('忽略无法解析的 whiteout 标记: %s', entry.name)
                continue
            if (
                not parts
                or parts[0].casefold() == self._whiteout_dir.name.casefold()
                or self._whiteout_marker(parts).name != entry.name
            ):
                logger.warning('忽略与内容不匹配的 whiteout 标记: %s', entry.name)
                continue
            self._whiteouts.add(self._whiteout_key(parts))

    def _persist_whiteout(self, parts: tuple[str, ...]) -> None:
        self._upper.mkdir(self._whiteout_dir, parents=True, exist_ok=True)
        write_bytes(self._upper, self._whiteout_marker(parts), str(self._join_parts(parts)).encode('utf-8'))

    # ---- 图层查询 ----

    @staticmethod
    def _stat_or_none(fs: ReadableFileSystem, path: StandardPath) -> FileInfo | None:
        try:
            return fs.stat(path)
        except InfFsNotFoundError:
            return None

    def _lower_visible(self, path: StandardPath) -> bool:
        parts = path.parts[1:]
        return not any(self._whiteout_key(parts[:index]) in self._whiteouts for index in range(1, len(parts) + 1))

    def _lower_entry(self, path: StandardPath) -> FileInfo | None:
        if not self._lower_visible(path):
            return None
        return self._stat_or_none(self._lower, path)

    def _reject_reserved(self, parts: tuple[str, ...], path: StandardPath) -> None:
        # HostDirectory 在大小写不敏感平台上会折叠变体，保留名必须按同一规则匹配。
        if parts and parts[0].casefold() == self._whiteout_dir.name.casefold():
            raise InfFsInvalidPathError('路径属于 Overlay 保留命名空间', path=path)

    def _resolve(self, path: StandardPath) -> tuple[ReadableFileSystem, FileInfo] | None:
        parts = split_backend_path(path)
        self._reject_reserved(parts, path)
        if self._strategy is OverlayStrategy.UPPER_WINS:
            upper_entry = self._stat_or_none(self._upper, path)
            if upper_entry is not None:
                return self._upper, upper_entry
            lower_entry = self._lower_entry(path)
            if lower_entry is not None:
                return self._lower, lower_entry
            return None
        lower_entry = self._lower_entry(path)
        if lower_entry is not None:
            return self._lower, lower_entry
        upper_entry = self._stat_or_none(self._upper, path)
        if upper_entry is not None:
            return self._upper, upper_entry
        return None

    def _directory_entries(
        self, fs: ReadableFileSystem, path: StandardPath, *, filter_whiteouts: bool
    ) -> dict[str, FileInfo]:
        entries: dict[str, FileInfo] = {}
        for info in fs.iterdir(path):
            if path.parts == ('/',) and info.name.casefold() == self._whiteout_dir.name.casefold():
                continue
            if filter_whiteouts and not self._lower_visible(path / info.name):
                continue
            entries[info.name] = info
        return entries

    # ---- 协议实现 ----

    def stat(self, path: StandardPath) -> FileInfo:
        resolved = self._resolve(path)
        if resolved is None:
            raise InfFsNotFoundError('路径不存在', path=path)
        info = resolved[1]
        return FileInfo(name=path.name, kind=info.kind, size=info.size, mtime_ns=info.mtime_ns)

    def iterdir(self, path: StandardPath) -> Iterator[FileInfo]:
        resolved = self._resolve(path)
        if resolved is None:
            raise InfFsNotFoundError('路径不存在', path=path)
        if resolved[1].kind is not FileKind.DIRECTORY:
            raise InfFsNotADirectoryError('目标不是目录', path=path)
        upper_entry = self._stat_or_none(self._upper, path)
        lower_entry = self._lower_entry(path)
        upper_is_dir = upper_entry is not None and upper_entry.kind is FileKind.DIRECTORY
        lower_is_dir = lower_entry is not None and lower_entry.kind is FileKind.DIRECTORY
        entries: dict[str, FileInfo] = {}
        if self._strategy is OverlayStrategy.UPPER_WINS:
            if lower_is_dir:
                entries.update(self._directory_entries(self._lower, path, filter_whiteouts=True))
            if upper_is_dir:
                entries.update(self._directory_entries(self._upper, path, filter_whiteouts=False))
        else:
            if upper_is_dir:
                entries.update(self._directory_entries(self._upper, path, filter_whiteouts=False))
            if lower_is_dir:
                entries.update(self._directory_entries(self._lower, path, filter_whiteouts=True))
        for name in sorted(entries):
            yield entries[name]

    def open(self, path: StandardPath, *, mode: OpenMode = OpenMode.READ) -> FileHandle:
        validate_open_mode(mode)
        parts = split_backend_path(path)
        self._reject_reserved(parts, path)
        if not mode & OpenMode.WRITE:
            resolved = self._resolve(path)
            if resolved is None:
                raise InfFsNotFoundError('路径不存在', path=path)
            source, info = resolved
            if info.kind is FileKind.DIRECTORY:
                raise InfFsIsADirectoryError('目标是目录', path=path)
            if info.kind is not FileKind.FILE:
                raise InfFsUnsupportedOperationError('目标不是普通文件', path=path)
            return source.open(path, mode=mode)
        if not parts:
            raise InfFsIsADirectoryError('根目录不可打开', path=path)
        self._materialize_parents(path, create_missing=False)
        resolved = self._resolve(path)
        if resolved is not None:
            kind = resolved[1].kind
            if kind is FileKind.DIRECTORY:
                raise InfFsIsADirectoryError('目标是目录', path=path)
            if kind is not FileKind.FILE:
                raise InfFsUnsupportedOperationError('目标不是普通文件', path=path)
        upper_entry = self._stat_or_none(self._upper, path)
        lower_entry = self._lower_entry(path)
        if mode & OpenMode.EXCLUSIVE and resolved is not None:
            raise InfFsAlreadyExistsError('目标已存在', path=path)
        if upper_entry is None and lower_entry is not None and not mode & OpenMode.TRUNCATE:
            write_bytes(self._upper, path, read_bytes(self._lower, path))
        return self._upper.open(path, mode=mode)

    def probe[TCap: Capability](self, path: StandardPath, capability: type[TCap]) -> TCap:
        if capability is CaseSensitivityCapability:
            upper = probe_capability(self._upper, path, CaseSensitivityCapability).value
            lower = probe_capability(self._lower, path, CaseSensitivityCapability).value
            if CaseSensitivity.INSENSITIVE in (upper, lower):
                value = CaseSensitivity.INSENSITIVE
            elif upper is CaseSensitivity.SENSITIVE and lower is CaseSensitivity.SENSITIVE:
                value = CaseSensitivity.SENSITIVE
            else:
                value = CaseSensitivity.UNKNOWN
            return cast(TCap, CaseSensitivityCapability(value))
        if is_write_capability(capability):
            return probe_capability(self._upper, path, capability)
        resolved = self._resolve(path)
        if resolved is None:
            return capability.unsupported()
        return probe_capability(resolved[0], path, capability)

    def _materialize_parents(self, path: StandardPath, *, create_missing: bool) -> None:
        parts = split_backend_path(path)
        for index in range(1, len(parts)):
            sub = StandardPath('/' + '/'.join(parts[:index]))
            entry = self._resolve(sub)
            if entry is None:
                if not create_missing:
                    raise InfFsNotFoundError('父目录不存在', path=path)
                self._upper.mkdir(sub, parents=False, exist_ok=True)
                continue
            if entry[1].kind is not FileKind.DIRECTORY:
                raise InfFsNotADirectoryError('父路径不是目录', path=path)
            try:
                self._upper.mkdir(sub, parents=False, exist_ok=True)
            except InfFsAlreadyExistsError as exc:
                raise InfFsNotADirectoryError('上层路径不是目录', path=path) from exc

    def mkdir(self, path: StandardPath, *, parents: bool = False, exist_ok: bool = False) -> None:
        parts = split_backend_path(path)
        if not parts:
            if exist_ok:
                return
            raise InfFsAlreadyExistsError('根目录已存在', path=path)
        self._materialize_parents(path, create_missing=parents)
        resolved = self._resolve(path)
        if resolved is not None:
            if resolved[1].kind is FileKind.DIRECTORY and exist_ok:
                return
            raise InfFsAlreadyExistsError('目标已存在', path=path)
        self._upper.mkdir(path, parents=False, exist_ok=False)

    def unlink(self, path: StandardPath, *, missing_ok: bool = False) -> None:
        parts = split_backend_path(path)
        if not parts:
            raise InfFsIsADirectoryError('目标是目录', path=path)
        resolved = self._resolve(path)
        if resolved is None:
            if missing_ok:
                return
            raise InfFsNotFoundError('路径不存在', path=path)
        if resolved[1].kind is FileKind.DIRECTORY:
            raise InfFsIsADirectoryError('目标是目录', path=path)
        upper_entry = self._stat_or_none(self._upper, path)
        if upper_entry is not None and upper_entry.kind is FileKind.DIRECTORY:
            raise InfFsIsADirectoryError('目标是目录', path=path)
        if upper_entry is not None:
            self._upper.unlink(path)
        lower_entry = self._lower_entry(path)
        if lower_entry is not None:
            self._persist_whiteout(parts)
            self._whiteouts.add(self._whiteout_key(parts))

    def rmdir(self, path: StandardPath) -> None:
        parts = split_backend_path(path)
        if not parts:
            raise InfFsUnsupportedOperationError('根目录不可删除', path=path)
        resolved = self._resolve(path)
        if resolved is None:
            raise InfFsNotFoundError('路径不存在', path=path)
        if resolved[1].kind is not FileKind.DIRECTORY:
            raise InfFsNotADirectoryError('目标不是目录', path=path)
        upper_entry = self._stat_or_none(self._upper, path)
        if upper_entry is not None and upper_entry.kind is not FileKind.DIRECTORY:
            raise InfFsNotADirectoryError('上层路径不是目录', path=path)
        if any(True for _ in self.iterdir(path)):
            raise InfFsDirectoryNotEmptyError('目录非空', path=path)
        if upper_entry is not None:
            self._upper.rmdir(path)
        lower_entry = self._lower_entry(path)
        if lower_entry is not None:
            self._persist_whiteout(parts)
            self._whiteouts.add(self._whiteout_key(parts))

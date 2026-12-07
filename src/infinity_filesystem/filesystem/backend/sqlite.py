"""SQLite 数据库的只读文件视图。"""

from __future__ import annotations

import base64
import io
import json
import sqlite3
import threading
from collections.abc import Buffer, Collection, Iterator
from dataclasses import dataclass
from typing import Any
from urllib.parse import quote

from ...errors import (
    InfFsError,
    InfFsIOError,
    InfFsIsADirectoryError,
    InfFsNotADirectoryError,
    InfFsNotFoundError,
    InfFsUnsupportedOperationError,
)
from ...path import StandardPath
from ..capabilities import (
    AppendCapability,
    AtomicityCapability,
    CapabilityAwareMixin,
    CaseSensitivity,
    CaseSensitivityCapability,
    ClockKind,
    MtimeCapability,
    RandomWriteCapability,
    Support,
    SymlinkCapability,
    WritableCapability,
    XattrCapability,
    capability,
)
from ..protocol import FileHandle, FileInfo, FileKind, OpenMode, split_backend_path, validate_open_mode

__all__ = ['SqliteFileSystem']

_META_DIR = '_meta'
_SCHEMA_FILE = 'schema.sql'
_TABLES_FILE = 'tables.json'
_ROW_SUFFIX = '.json'
_ROWID_ALIAS = '__inf_rowid__'


def _quote_ident(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def _encode_segment(text: str) -> str:
    return quote(text, safe='') or '%00'


def _encode_key(values: Collection[Any]) -> str:
    return '!'.join(_encode_component(value) for value in values)


def _encode_component(value: Any) -> str:
    if isinstance(value, bytes):
        return '%b64-' + base64.urlsafe_b64encode(value).decode('ascii')
    return _encode_segment(str(value))


def _encode_value(value: Any) -> Any:
    if isinstance(value, bytes):
        return {'$blob': base64.b64encode(value).decode('ascii')}
    return value


@dataclass(frozen=True, slots=True)
class _Column:
    name: str
    declared_type: str
    pk: int


@dataclass(frozen=True, slots=True)
class _Table:
    name: str
    dir_name: str
    columns: tuple[_Column, ...]
    pk_indices: tuple[int, ...]
    rowid_expr: str | None
    key_sql: str
    row_sql: str

    @property
    def pk_columns(self) -> tuple[_Column, ...]:
        return tuple(self.columns[index] for index in self.pk_indices)


class _SqliteHandle(FileHandle):
    """基于内存字节的只读行句柄。"""

    __slots__ = ('_buffer', '_info')

    def __init__(self, data: bytes, name: str, mtime_ns: int | None) -> None:
        super().__init__()
        self._buffer = io.BytesIO(data)
        self._info = FileInfo(name=name, kind=FileKind.FILE, size=len(data), mtime_ns=mtime_ns)

    def _ensure_open(self) -> None:
        if self.closed:
            raise ValueError('I/O operation on closed file')

    def readable(self) -> bool:
        return True

    def writable(self) -> bool:
        return False

    def seekable(self) -> bool:
        return True

    def read(self, size: int = -1) -> bytes:
        self._ensure_open()
        return self._buffer.read(size)

    def readinto(self, buffer: Buffer) -> int:
        self._ensure_open()
        return self._buffer.readinto(buffer) or 0

    def write(self, data: Buffer) -> int:
        raise io.UnsupportedOperation('not writable')

    def seek(self, offset: int, whence: int = io.SEEK_SET) -> int:
        self._ensure_open()
        return self._buffer.seek(offset, whence)

    def tell(self) -> int:
        self._ensure_open()
        return self._buffer.tell()

    def truncate(self, size: int | None = None) -> int:
        raise io.UnsupportedOperation('not writable')

    def flush(self) -> None:
        self._ensure_open()

    def stat(self) -> FileInfo:
        self._ensure_open()
        return self._info

    def close(self) -> None:
        if self.closed:
            return
        try:
            super().close()
        finally:
            self._buffer.close()


class SqliteFileSystem(CapabilityAwareMixin):
    """把 SQLite 数据库映射成只读文件系统。

    布局::

        /
        ├── _meta/
        │   ├── schema.sql
        │   └── tables.json
        └── <table>/<row-key>.json

    表名和行键会做 percent 编码；有主键的表用主键值作行键，否则用 rowid。
    ``database`` 只接受 :class:`StandardPath`；第一版只读，且不映射视图。
    """

    case_sensitive = True

    __slots__ = (
        '_connection',
        '_database',
        '_lock',
        '_mtime_ns',
        '_schema_bytes',
        '_tables',
        '_tables_bytes',
    )

    def __init__(self, database: StandardPath, *, tables: Collection[str] | None = None) -> None:
        self._database = database.to_native()
        if not self._database.exists():
            raise InfFsNotFoundError('SQLite 数据库不存在')
        if not self._database.is_file():
            raise InfFsNotADirectoryError('SQLite 数据库路径不是文件')
        self._mtime_ns = self._database.stat().st_mtime_ns
        self._lock = threading.RLock()
        uri = f'file:{quote(self._database.as_posix(), safe="/")}?mode=ro'
        try:
            self._connection = sqlite3.connect(uri, uri=True, check_same_thread=False)
        except sqlite3.Error as exc:
            raise InfFsIOError(str(exc)) from exc
        try:
            self._connection.execute('PRAGMA query_only = ON')
            self._tables = self._load_tables(set(tables) if tables is not None else None)
            self._schema_bytes = self._build_schema()
            self._tables_bytes = self._build_tables_json()
        except InfFsError:
            self._connection.close()
            raise
        except sqlite3.Error as exc:
            self._connection.close()
            raise InfFsIOError(str(exc)) from exc

    def close(self) -> None:
        """关闭底层 SQLite 连接。"""
        with self._lock:
            self._connection.close()

    def __enter__(self) -> SqliteFileSystem:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    # ---- 初始化与元信息 ----

    def _execute(self, sql: str, params: tuple[Any, ...] = ()) -> sqlite3.Cursor:
        try:
            return self._connection.execute(sql, params)
        except sqlite3.Error as exc:
            raise InfFsIOError(str(exc)) from exc

    def _load_tables(self, allowed: set[str] | None) -> dict[str, _Table]:
        tables: dict[str, _Table] = {}
        cursor = self._execute(
            "SELECT name, sql FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
        )
        for name, sql in cursor.fetchall():
            table_name = str(name)
            if allowed is not None and table_name not in allowed:
                continue
            columns = self._table_columns(table_name)
            pk_indices = tuple(index for index, column in enumerate(columns) if column.pk > 0)
            without_rowid = 'WITHOUT ROWID' in str(sql or '').upper()
            rowid_expr = None
            if not pk_indices:
                if without_rowid:
                    continue
                rowid_expr = self._pick_rowid(columns)
                if rowid_expr is None:
                    continue
            select_columns = ', '.join(_quote_ident(column.name) for column in columns)
            table_ref = _quote_ident(table_name)
            if rowid_expr is None:
                key_columns = ', '.join(_quote_ident(column.name) for column in columns if column.pk > 0)
                key_sql = f'SELECT {key_columns} FROM {table_ref}'
                row_sql = f'SELECT {select_columns} FROM {table_ref}'
            else:
                key_sql = f'SELECT {rowid_expr} FROM {table_ref}'
                row_sql = f'SELECT {rowid_expr}, {select_columns} FROM {table_ref}'
            dir_name = _encode_segment(table_name)
            if dir_name == _META_DIR:
                dir_name = '%5Fmeta'
            while dir_name in tables:
                dir_name += '%5F'
            tables[dir_name] = _Table(
                name=table_name,
                dir_name=dir_name,
                columns=columns,
                pk_indices=pk_indices,
                rowid_expr=rowid_expr,
                key_sql=key_sql,
                row_sql=row_sql,
            )
        return tables

    def _table_columns(self, table: str) -> tuple[_Column, ...]:
        cursor = self._execute(f'PRAGMA table_info({_quote_ident(table)})')
        return tuple(_Column(name=str(row[1]), declared_type=str(row[2]), pk=int(row[5])) for row in cursor.fetchall())

    @staticmethod
    def _pick_rowid(columns: tuple[_Column, ...]) -> str | None:
        names = {column.name.casefold() for column in columns}
        for candidate in ('rowid', '_rowid_', 'oid'):
            if candidate not in names:
                return candidate
        return None

    def _build_schema(self) -> bytes:
        cursor = self._execute('SELECT sql FROM sqlite_master WHERE sql IS NOT NULL ORDER BY type, name')
        statements = [str(row[0]).rstrip().rstrip(';') + ';' for row in cursor.fetchall()]
        return ('\n\n'.join(statements) + '\n').encode('utf-8') if statements else b''

    def _build_tables_json(self) -> bytes:
        payload = [
            {
                'name': table.name,
                'directory': table.dir_name,
                'columns': [
                    {'name': column.name, 'type': column.declared_type, 'pk': column.pk} for column in table.columns
                ],
                'rowid': table.rowid_expr,
            }
            for table in sorted(self._tables.values(), key=lambda item: item.name)
        ]
        return (json.dumps(payload, ensure_ascii=False, indent=2) + '\n').encode('utf-8')

    # ---- 行访问 ----

    def _iter_keys(self, table: _Table) -> Iterator[str]:
        with self._lock:
            rows = self._execute(table.key_sql).fetchall()
        if table.rowid_expr is not None:
            for row in rows:
                yield str(row[0])
            return
        for row in rows:
            yield _encode_key(row)

    def _iter_rows(self, table: _Table) -> Iterator[tuple[str, tuple[Any, ...]]]:
        with self._lock:
            rows = self._execute(table.row_sql).fetchall()
        if table.rowid_expr is not None:
            for row in rows:
                yield str(row[0]), tuple(row[1:])
            return
        for row in rows:
            values = tuple(row)
            yield _encode_key(tuple(values[index] for index in table.pk_indices)), values

    def _row_bytes(self, table: _Table, values: tuple[Any, ...]) -> bytes:
        payload = {column.name: _encode_value(value) for column, value in zip(table.columns, values, strict=True)}
        return json.dumps(payload, ensure_ascii=False, separators=(',', ':')).encode('utf-8')

    def _find_row(self, table: _Table, key: str) -> tuple[Any, ...] | None:
        for row_key, values in self._iter_rows(table):
            if row_key == key:
                return values
        return None

    def _row_info(self, table: _Table, name: str, key: str) -> FileInfo | None:
        values = self._find_row(table, key)
        if values is None:
            return None
        data = self._row_bytes(table, values)
        return FileInfo(name=name, kind=FileKind.FILE, size=len(data), mtime_ns=self._mtime_ns)

    def _row_data(self, table: _Table, key: str, path: StandardPath) -> bytes:
        values = self._find_row(table, key)
        if values is None:
            raise InfFsNotFoundError('行不存在', path=path)
        return self._row_bytes(table, values)

    # ---- 路径解析 ----

    @staticmethod
    def _not_a_directory(path: StandardPath) -> InfFsNotADirectoryError:
        return InfFsNotADirectoryError('目标不是目录', path=path)

    def _table_for(self, parts: tuple[str, ...], path: StandardPath) -> _Table:
        table = self._tables.get(parts[0])
        if table is None:
            raise InfFsNotFoundError('表不存在', path=path)
        return table

    def _row_key(self, name: str, path: StandardPath) -> str:
        if not name.endswith(_ROW_SUFFIX):
            raise InfFsNotFoundError('文件不存在', path=path)
        return name[: -len(_ROW_SUFFIX)]

    def _stat_meta(self, parts: tuple[str, ...], path: StandardPath) -> FileInfo:
        if len(parts) == 1:
            return FileInfo(name=_META_DIR, kind=FileKind.DIRECTORY, size=None, mtime_ns=self._mtime_ns)
        if len(parts) == 2 and parts[1] == _SCHEMA_FILE:
            return FileInfo(
                name=_SCHEMA_FILE, kind=FileKind.FILE, size=len(self._schema_bytes), mtime_ns=self._mtime_ns
            )
        if len(parts) == 2 and parts[1] == _TABLES_FILE:
            return FileInfo(
                name=_TABLES_FILE, kind=FileKind.FILE, size=len(self._tables_bytes), mtime_ns=self._mtime_ns
            )
        raise InfFsNotFoundError('文件不存在', path=path)

    def _meta_data(self, parts: tuple[str, ...], path: StandardPath) -> bytes:
        if len(parts) == 2 and parts[1] == _SCHEMA_FILE:
            return self._schema_bytes
        if len(parts) == 2 and parts[1] == _TABLES_FILE:
            return self._tables_bytes
        raise InfFsNotFoundError('文件不存在', path=path)

    # ---- 协议实现 ----

    def stat(self, path: StandardPath) -> FileInfo:
        parts = split_backend_path(path)
        if not parts:
            return FileInfo(name='', kind=FileKind.DIRECTORY, size=None, mtime_ns=self._mtime_ns)
        if parts[0] == _META_DIR:
            return self._stat_meta(parts, path)
        table = self._table_for(parts, path)
        if len(parts) == 1:
            return FileInfo(name=table.dir_name, kind=FileKind.DIRECTORY, size=None, mtime_ns=self._mtime_ns)
        if len(parts) != 2:
            raise InfFsNotFoundError('路径不存在', path=path)
        key = self._row_key(parts[1], path)
        info = self._row_info(table, parts[1], key)
        if info is None:
            raise InfFsNotFoundError('行不存在', path=path)
        return info

    def iterdir(self, path: StandardPath) -> Iterator[FileInfo]:
        parts = split_backend_path(path)
        if not parts:
            names = [_META_DIR, *self._tables.keys()]
            for name in sorted(names):
                kind = FileKind.DIRECTORY
                mtime = self._mtime_ns
                yield FileInfo(name=name, kind=kind, size=None, mtime_ns=mtime)
            return
        if parts[0] == _META_DIR:
            if len(parts) != 1:
                raise self._not_a_directory(path)
            for name, size in ((_SCHEMA_FILE, len(self._schema_bytes)), (_TABLES_FILE, len(self._tables_bytes))):
                yield FileInfo(name=name, kind=FileKind.FILE, size=size, mtime_ns=self._mtime_ns)
            return
        table = self._table_for(parts, path)
        if len(parts) != 1:
            raise self._not_a_directory(path)
        for key in sorted(self._iter_keys(table)):
            yield FileInfo(name=key + _ROW_SUFFIX, kind=FileKind.FILE, size=None, mtime_ns=self._mtime_ns)

    @capability
    def _case_sensitivity(self, path: StandardPath) -> CaseSensitivityCapability:
        return CaseSensitivityCapability(CaseSensitivity.SENSITIVE)

    @capability
    def _writable(self, path: StandardPath) -> WritableCapability:
        return WritableCapability(Support.NO)

    @capability
    def _random_write(self, path: StandardPath) -> RandomWriteCapability:
        return RandomWriteCapability(Support.NO)

    @capability
    def _append(self, path: StandardPath) -> AppendCapability:
        return AppendCapability(Support.NO)

    @capability
    def _atomicity(self, path: StandardPath) -> AtomicityCapability:
        return AtomicityCapability(Support.NO, Support.NO, Support.NO)

    @capability
    def _symlink(self, path: StandardPath) -> SymlinkCapability:
        return SymlinkCapability(Support.NO)

    @capability
    def _xattr(self, path: StandardPath) -> XattrCapability:
        return XattrCapability(Support.NO)

    @capability
    def _mtime(self, path: StandardPath) -> MtimeCapability:
        return MtimeCapability(Support.YES, ClockKind.WALL, settable=Support.NO)

    def open(self, path: StandardPath, *, mode: OpenMode = OpenMode.READ) -> FileHandle:
        validate_open_mode(mode)
        if mode & OpenMode.WRITE:
            raise InfFsUnsupportedOperationError('SqliteFileSystem 只读', path=path)
        parts = split_backend_path(path)
        if not parts:
            raise InfFsIsADirectoryError('目标是目录', path=path)
        if parts[0] == _META_DIR:
            if len(parts) == 1:
                raise InfFsIsADirectoryError('目标是目录', path=path)
            data = self._meta_data(parts, path)
            return _SqliteHandle(data, parts[-1], self._mtime_ns)
        table = self._table_for(parts, path)
        if len(parts) == 1:
            raise InfFsIsADirectoryError('目标是目录', path=path)
        if len(parts) != 2:
            raise InfFsNotFoundError('文件不存在', path=path)
        key = self._row_key(parts[1], path)
        data = self._row_data(table, key, path)
        return _SqliteHandle(data, parts[1], self._mtime_ns)

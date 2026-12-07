"""SqliteFileSystem 只读映射测试。"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import pytest

from infinity_filesystem.errors import (
    InfFsIsADirectoryError,
    InfFsNotADirectoryError,
    InfFsNotFoundError,
    InfFsUnsupportedOperationError,
)
from infinity_filesystem.filesystem import (
    FileKind,
    OpenMode,
    ReadableFileSystem,
    SqliteFileSystem,
    read_bytes,
)
from infinity_filesystem.path import StandardPath


def _make_database(path: Path) -> None:
    connection = sqlite3.connect(path)
    connection.executescript(
        """
        CREATE TABLE users (id INTEGER PRIMARY KEY, name TEXT, data BLOB);
        INSERT INTO users (id, name, data) VALUES (1, 'alice', X'00FF'), (2, 'bob', NULL);

        CREATE TABLE tags (label TEXT, value TEXT, PRIMARY KEY (label, value)) WITHOUT ROWID;
        INSERT INTO tags VALUES ('a', 'b'), ('c', 'd');

        CREATE TABLE logs (msg TEXT);
        INSERT INTO logs VALUES ('first'), ('second');
        """
    )
    connection.commit()
    connection.close()


@pytest.fixture
def database(tmp_path: Path) -> StandardPath:
    path = tmp_path / 'data.db'
    _make_database(path)
    return StandardPath.from_native(path)


def test_satisfies_readable_protocol(database: StandardPath) -> None:
    fs = SqliteFileSystem(database)
    assert isinstance(fs, ReadableFileSystem)
    fs.close()


def test_root_lists_meta_and_tables(database: StandardPath) -> None:
    fs = SqliteFileSystem(database)
    assert [info.name for info in fs.iterdir(StandardPath('/'))] == ['_meta', 'logs', 'tags', 'users']
    assert fs.stat(StandardPath('/users')).kind is FileKind.DIRECTORY
    fs.close()


def test_row_is_json_with_blob_marker(database: StandardPath) -> None:
    fs = SqliteFileSystem(database)
    payload = json.loads(read_bytes(fs, StandardPath('/users/1.json')))
    assert payload == {'id': 1, 'name': 'alice', 'data': {'$blob': 'AP8='}}
    info = fs.stat(StandardPath('/users/1.json'))
    assert info.kind is FileKind.FILE
    assert info.size == len(read_bytes(fs, StandardPath('/users/1.json')))
    assert info.mtime_ns is not None
    fs.close()


def test_composite_primary_key_and_rowid_keys(database: StandardPath) -> None:
    fs = SqliteFileSystem(database)
    tags = json.loads(read_bytes(fs, StandardPath('/tags/a!b.json')))
    assert tags == {'label': 'a', 'value': 'b'}
    logs = json.loads(read_bytes(fs, StandardPath('/logs/1.json')))
    assert logs == {'msg': 'first'}
    fs.close()


def test_meta_files(database: StandardPath) -> None:
    fs = SqliteFileSystem(database)
    schema = read_bytes(fs, StandardPath('/_meta/schema.sql')).decode('utf-8')
    assert 'CREATE TABLE users' in schema
    tables = json.loads(read_bytes(fs, StandardPath('/_meta/tables.json')))
    assert {item['name'] for item in tables} == {'users', 'tags', 'logs'}
    fs.close()


def test_open_handle_and_seek(database: StandardPath) -> None:
    fs = SqliteFileSystem(database)
    with fs.open(StandardPath('/users/2.json')) as handle:
        assert handle.readable()
        assert not handle.writable()
        assert handle.read(1) == b'{'
        assert handle.seek(0) == 0
        assert handle.read() == read_bytes(fs, StandardPath('/users/2.json'))
        assert handle.stat().size == len(read_bytes(fs, StandardPath('/users/2.json')))
    fs.close()


def test_write_mode_is_rejected(database: StandardPath) -> None:
    fs = SqliteFileSystem(database)
    with pytest.raises(InfFsUnsupportedOperationError):
        fs.open(StandardPath('/users/1.json'), mode=OpenMode.WRITE_TRUNCATE)
    fs.close()


def test_directory_and_missing_paths(database: StandardPath) -> None:
    fs = SqliteFileSystem(database)
    with pytest.raises(InfFsIsADirectoryError):
        fs.open(StandardPath('/users'))
    with pytest.raises(InfFsNotFoundError):
        fs.stat(StandardPath('/users/999.json'))
    with pytest.raises(InfFsNotFoundError):
        fs.stat(StandardPath('/missing'))
    with pytest.raises(InfFsNotADirectoryError):
        list(fs.iterdir(StandardPath('/users/1.json')))
    fs.close()


def test_table_filter(database: StandardPath) -> None:
    with SqliteFileSystem(database, tables=['users']) as fs:
        assert [info.name for info in fs.iterdir(StandardPath('/'))] == ['_meta', 'users']
        with pytest.raises(InfFsNotFoundError):
            fs.stat(StandardPath('/tags'))


def test_table_name_is_percent_encoded(tmp_path: Path) -> None:
    path = tmp_path / 'odd.db'
    connection = sqlite3.connect(path)
    connection.executescript('CREATE TABLE "odd name" (x INTEGER); INSERT INTO "odd name" VALUES (1);')
    connection.commit()
    connection.close()
    with SqliteFileSystem(StandardPath.from_native(path)) as fs:
        assert 'odd%20name' in [info.name for info in fs.iterdir(StandardPath('/'))]
        assert json.loads(read_bytes(fs, StandardPath('/odd%20name/1.json'))) == {'x': 1}

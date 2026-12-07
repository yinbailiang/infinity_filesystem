"""HostDirectory 宿主后端测试。"""

from __future__ import annotations

import io
from pathlib import Path

import pytest

from infinity_filesystem.errors import (
    InfFsAlreadyExistsError,
    InfFsDirectoryNotEmptyError,
    InfFsInvalidPathError,
    InfFsIsADirectoryError,
    InfFsNotADirectoryError,
    InfFsNotFoundError,
    InfFsPathEscapeError,
    InfFsUnsupportedOperationError,
)
from infinity_filesystem.filesystem import (
    FileKind,
    HostDirectory,
    MountTable,
    OpenMode,
    ReadableFileSystem,
    WritableFileSystem,
    read_bytes,
    write_bytes,
)
from infinity_filesystem.path import StandardPath


def _make_symlink(target: Path, link: Path) -> None:
    try:
        link.symlink_to(target)
    except OSError:  # pragma: no cover - 平台权限差异
        pytest.skip('当前环境不支持创建 symlink')


def _host(root: Path) -> HostDirectory:
    return HostDirectory(StandardPath.from_native(root))


def test_constructor_rejects_missing_root(tmp_path: Path) -> None:
    with pytest.raises(InfFsNotFoundError):
        _host(tmp_path / 'missing')


def test_constructor_rejects_file_root(tmp_path: Path) -> None:
    file = tmp_path / 'file.bin'
    file.write_bytes(b'x')
    with pytest.raises(InfFsNotADirectoryError):
        _host(file)


def test_constructor_accepts_standard_path(tmp_path: Path) -> None:
    fs = _host(tmp_path)
    write_bytes(fs, StandardPath('/a.bin'), b'data')
    assert (tmp_path / 'a.bin').read_bytes() == b'data'
    assert read_bytes(fs, StandardPath('/a.bin')) == b'data'


def test_satisfies_protocols(tmp_path: Path) -> None:
    fs = _host(tmp_path)
    assert isinstance(fs, ReadableFileSystem)
    assert isinstance(fs, WritableFileSystem)


def test_write_read_and_stat(tmp_path: Path) -> None:
    fs = _host(tmp_path)
    write_bytes(fs, StandardPath('/a.bin'), b'data')
    assert read_bytes(fs, StandardPath('/a.bin')) == b'data'
    assert (tmp_path / 'a.bin').read_bytes() == b'data'
    info = fs.stat(StandardPath('/a.bin'))
    assert info.name == 'a.bin'
    assert info.kind is FileKind.FILE
    assert info.size == 4


def test_iterdir_sorted_and_resolves_links(tmp_path: Path) -> None:
    (tmp_path / 'b.bin').write_bytes(b'b')
    (tmp_path / 'a.bin').write_bytes(b'a')
    (tmp_path / 'dir').mkdir()
    _make_symlink(tmp_path / 'a.bin', tmp_path / 'link')
    infos = list(_host(tmp_path).iterdir(StandardPath('/')))
    assert [info.name for info in infos] == ['a.bin', 'b.bin', 'dir', 'link']
    by_name = {info.name: info for info in infos}
    assert by_name['dir'].kind is FileKind.DIRECTORY
    assert by_name['link'].kind is FileKind.FILE
    assert by_name['link'].size == 1


def test_symlink_to_directory_appears_as_directory(tmp_path: Path) -> None:
    (tmp_path / 'dir').mkdir()
    (tmp_path / 'dir' / 'x.bin').write_bytes(b'x')
    _make_symlink(tmp_path / 'dir', tmp_path / 'linkdir')
    fs = _host(tmp_path)
    by_name = {info.name: info for info in fs.iterdir(StandardPath('/'))}
    assert by_name['linkdir'].kind is FileKind.DIRECTORY
    assert read_bytes(fs, StandardPath('/linkdir/x.bin')) == b'x'


def test_broken_and_escaping_links_are_hidden(tmp_path: Path, tmp_path_factory: pytest.TempPathFactory) -> None:
    outside = tmp_path_factory.mktemp('outside-hidden')
    (outside / 'secret.bin').write_bytes(b'secret')
    _make_symlink(outside / 'secret.bin', tmp_path / 'escape')
    _make_symlink(tmp_path / 'missing.bin', tmp_path / 'broken')
    (tmp_path / 'real.bin').write_bytes(b'real')
    fs = _host(tmp_path)
    assert [info.name for info in fs.iterdir(StandardPath('/'))] == ['real.bin']
    with pytest.raises(InfFsNotFoundError):
        fs.stat(StandardPath('/broken'))
    with pytest.raises(InfFsPathEscapeError):
        fs.stat(StandardPath('/escape'))


def test_mkdir_and_rmdir(tmp_path: Path) -> None:
    fs = _host(tmp_path)
    fs.mkdir(StandardPath('/a/b'), parents=True)
    assert (tmp_path / 'a' / 'b').is_dir()
    with pytest.raises(InfFsDirectoryNotEmptyError):
        fs.rmdir(StandardPath('/a'))
    fs.rmdir(StandardPath('/a/b'))
    fs.rmdir(StandardPath('/a'))
    with pytest.raises(InfFsNotFoundError):
        fs.rmdir(StandardPath('/a'))


def test_root_rmdir_is_rejected(tmp_path: Path) -> None:
    with pytest.raises(InfFsUnsupportedOperationError):
        _host(tmp_path).rmdir(StandardPath('/'))


def test_unlink_and_missing_ok(tmp_path: Path) -> None:
    fs = _host(tmp_path)
    write_bytes(fs, StandardPath('/a.bin'), b'1')
    fs.unlink(StandardPath('/a.bin'))
    fs.unlink(StandardPath('/a.bin'), missing_ok=True)
    with pytest.raises(InfFsNotFoundError):
        fs.unlink(StandardPath('/a.bin'))


def test_error_mapping(tmp_path: Path) -> None:
    fs = _host(tmp_path)
    fs.mkdir(StandardPath('/dir'))
    write_bytes(fs, StandardPath('/dir/x'), b'x')
    with pytest.raises(InfFsNotFoundError):
        read_bytes(fs, StandardPath('/missing'))
    with pytest.raises(InfFsIsADirectoryError):
        read_bytes(fs, StandardPath('/dir'))
    with pytest.raises(InfFsAlreadyExistsError):
        fs.mkdir(StandardPath('/dir'))
    with pytest.raises(InfFsIsADirectoryError):
        fs.unlink(StandardPath('/dir'))
    with pytest.raises(InfFsNotADirectoryError):
        fs.rmdir(StandardPath('/dir/x'))


def test_parent_traversal_is_rejected(tmp_path: Path) -> None:
    with pytest.raises(InfFsInvalidPathError):
        read_bytes(_host(tmp_path), StandardPath('/../outside'))


def test_symlink_outside_root_is_rejected(tmp_path: Path, tmp_path_factory: pytest.TempPathFactory) -> None:
    outside = tmp_path_factory.mktemp('outside')
    secret = outside / 'secret.bin'
    secret.write_bytes(b'secret')
    _make_symlink(secret, tmp_path / 'link')
    fs = _host(tmp_path)
    with pytest.raises(InfFsPathEscapeError):
        read_bytes(fs, StandardPath('/link'))
    with pytest.raises(InfFsPathEscapeError):
        write_bytes(fs, StandardPath('/link'), b'x')
    with pytest.raises(InfFsPathEscapeError):
        fs.stat(StandardPath('/link'))


def test_symlinked_parent_escape_is_rejected(tmp_path: Path, tmp_path_factory: pytest.TempPathFactory) -> None:
    outside = tmp_path_factory.mktemp('outside-dir')
    (outside / 'secret.bin').write_bytes(b'secret')
    _make_symlink(outside, tmp_path / 'linkdir')
    fs = _host(tmp_path)
    with pytest.raises(InfFsPathEscapeError):
        read_bytes(fs, StandardPath('/linkdir/secret.bin'))
    with pytest.raises(InfFsPathEscapeError):
        write_bytes(fs, StandardPath('/linkdir/new.bin'), b'x')


def test_symlink_inside_root_is_followed(tmp_path: Path) -> None:
    fs = _host(tmp_path)
    write_bytes(fs, StandardPath('/target.bin'), b'data')
    _make_symlink(tmp_path / 'target.bin', tmp_path / 'link')
    assert fs.stat(StandardPath('/link')).kind is FileKind.FILE
    assert read_bytes(fs, StandardPath('/link')) == b'data'
    fs.unlink(StandardPath('/link'))
    assert (tmp_path / 'target.bin').exists()
    assert not (tmp_path / 'link').exists()


def test_native_path_is_contained(tmp_path: Path, tmp_path_factory: pytest.TempPathFactory) -> None:
    fs = _host(tmp_path)
    assert fs.native_path(StandardPath('/a.bin')) == tmp_path.resolve() / 'a.bin'
    outside = tmp_path_factory.mktemp('outside-native')
    _make_symlink(outside / 'x.bin', tmp_path / 'link')
    with pytest.raises(InfFsPathEscapeError):
        fs.native_path(StandardPath('/link'))


def test_mount_integration(tmp_path: Path) -> None:
    vfs = MountTable()
    vfs.mount(StandardPath('/host'), _host(tmp_path))
    write_bytes(vfs, StandardPath('/host/x.bin'), b'vfs')
    assert (tmp_path / 'x.bin').read_bytes() == b'vfs'
    assert read_bytes(vfs, StandardPath('/host/x.bin')) == b'vfs'
    with pytest.raises(InfFsNotFoundError) as excinfo:
        read_bytes(vfs, StandardPath('/host/missing'))
    assert excinfo.value.path == StandardPath('/host/missing')


def test_file_info_carries_mtime(tmp_path: Path) -> None:
    (tmp_path / 'x.bin').write_bytes(b'x')
    fs = _host(tmp_path)
    info = fs.stat(StandardPath('/x.bin'))
    assert info.mtime_ns is not None
    child = next(iter(fs.iterdir(StandardPath('/'))))
    assert child.mtime_ns is not None


def test_open_handle_is_raw_io_and_fstat(tmp_path: Path) -> None:
    write_bytes(_host(tmp_path), StandardPath('/a.bin'), b'hello')
    fs = _host(tmp_path)
    with fs.open(StandardPath('/a.bin')) as handle:
        assert isinstance(handle, io.RawIOBase)
        assert handle.fileno() >= 0
        assert handle.read(2) == b'he'
        info = handle.stat()
        assert info.kind is FileKind.FILE
        assert info.size == 5
        assert info.mtime_ns is not None


def test_open_write_only_rejects_read(tmp_path: Path) -> None:
    fs = _host(tmp_path)
    with fs.open(StandardPath('/a.bin'), mode=OpenMode.WRITE | OpenMode.CREATE) as handle:
        assert handle.writable()
        assert not handle.readable()
        handle.write(b'abc')
        with pytest.raises(io.UnsupportedOperation):
            handle.read(1)
    assert (tmp_path / 'a.bin').read_bytes() == b'abc'


def test_open_append_and_truncate(tmp_path: Path) -> None:
    fs = _host(tmp_path)
    write_bytes(fs, StandardPath('/a.bin'), b'abc')
    with fs.open(StandardPath('/a.bin'), mode=OpenMode.WRITE | OpenMode.APPEND) as handle:
        handle.write(b'de')
    with fs.open(StandardPath('/a.bin'), mode=OpenMode.WRITE_TRUNCATE) as handle:
        handle.write(b'x')
        handle.truncate(1)
    assert (tmp_path / 'a.bin').read_bytes() == b'x'


def test_open_exclusive_rejects_existing(tmp_path: Path) -> None:
    fs = _host(tmp_path)
    write_bytes(fs, StandardPath('/a.bin'), b'abc')
    with pytest.raises(InfFsAlreadyExistsError):
        fs.open(StandardPath('/a.bin'), mode=OpenMode.WRITE | OpenMode.CREATE | OpenMode.EXCLUSIVE)


def test_open_symlink_escape_is_rejected(tmp_path: Path, tmp_path_factory: pytest.TempPathFactory) -> None:
    outside = tmp_path_factory.mktemp('outside-open')
    _make_symlink(outside / 'secret.bin', tmp_path / 'link')
    fs = _host(tmp_path)
    with pytest.raises(InfFsPathEscapeError):
        fs.open(StandardPath('/link'))
    with pytest.raises(InfFsPathEscapeError):
        fs.open(StandardPath('/link'), mode=OpenMode.WRITE | OpenMode.CREATE)

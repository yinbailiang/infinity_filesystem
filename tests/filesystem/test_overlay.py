"""OverlayFileSystem 行为测试。"""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from pathlib import Path

import pytest

from infinity_filesystem.errors import (
    InfFsAlreadyExistsError,
    InfFsDirectoryNotEmptyError,
    InfFsInvalidPathError,
    InfFsIsADirectoryError,
    InfFsNotADirectoryError,
    InfFsNotFoundError,
    InfFsUnsupportedOperationError,
)
from infinity_filesystem.filesystem import (
    FileHandle,
    FileInfo,
    FileKind,
    HostDirectory,
    MemoryFileSystem,
    MountTable,
    OpenMode,
    OverlayFileSystem,
    OverlayStrategy,
    ReadableFileSystem,
    WritableFileSystem,
    read_bytes,
    write_bytes,
)
from infinity_filesystem.path import StandardPath


def _host(root: Path) -> HostDirectory:
    return HostDirectory(StandardPath.from_native(root))


def _make(
    upper_files: Mapping[StandardPath, bytes] | None = None,
    lower_files: Mapping[StandardPath, bytes] | None = None,
    *,
    strategy: OverlayStrategy = OverlayStrategy.UPPER_WINS,
) -> tuple[OverlayFileSystem, MemoryFileSystem, MemoryFileSystem]:
    upper = MemoryFileSystem(upper_files)
    lower = MemoryFileSystem(lower_files)
    return OverlayFileSystem(upper, lower, strategy=strategy), upper, lower


def test_satisfies_protocols() -> None:
    overlay, _, _ = _make()
    assert isinstance(overlay, ReadableFileSystem)
    assert isinstance(overlay, WritableFileSystem)


def test_upper_wins_read() -> None:
    overlay, _, _ = _make(
        {StandardPath('/a.bin'): b'upper'},
        {StandardPath('/a.bin'): b'lower'},
    )
    assert read_bytes(overlay, StandardPath('/a.bin')) == b'upper'


def test_falls_back_to_lower() -> None:
    overlay, _, _ = _make(lower_files={StandardPath('/a.bin'): b'lower'})
    assert read_bytes(overlay, StandardPath('/a.bin')) == b'lower'


def test_lower_wins_strategy() -> None:
    overlay, _, _ = _make(
        {StandardPath('/a.bin'): b'upper'},
        {StandardPath('/a.bin'): b'lower'},
        strategy=OverlayStrategy.LOWER_WINS,
    )
    assert read_bytes(overlay, StandardPath('/a.bin')) == b'lower'


def test_iterdir_merges_directories() -> None:
    overlay, _, _ = _make(
        {StandardPath('/b.bin'): b'b', StandardPath('/dir/y.bin'): b'y'},
        {StandardPath('/a.bin'): b'a', StandardPath('/dir/x.bin'): b'x'},
    )
    assert [info.name for info in overlay.iterdir(StandardPath('/'))] == ['a.bin', 'b.bin', 'dir']
    assert [info.name for info in overlay.iterdir(StandardPath('/dir'))] == ['x.bin', 'y.bin']


def test_upper_file_shadows_lower_directory() -> None:
    overlay, _, _ = _make(
        {StandardPath('/x'): b'file'},
        {StandardPath('/x/y'): b'deep'},
    )
    assert overlay.stat(StandardPath('/x')).kind is FileKind.FILE
    assert read_bytes(overlay, StandardPath('/x')) == b'file'
    with pytest.raises(InfFsNotADirectoryError):
        list(overlay.iterdir(StandardPath('/x')))
    with pytest.raises(InfFsNotADirectoryError):
        read_bytes(overlay, StandardPath('/x/y'))


def test_lower_file_shadows_upper_directory() -> None:
    overlay, _, _ = _make(
        {StandardPath('/x/y'): b'deep'},
        {StandardPath('/x'): b'file'},
        strategy=OverlayStrategy.LOWER_WINS,
    )
    assert overlay.stat(StandardPath('/x')).kind is FileKind.FILE
    assert read_bytes(overlay, StandardPath('/x')) == b'file'
    with pytest.raises(InfFsNotADirectoryError):
        list(overlay.iterdir(StandardPath('/x')))
    with pytest.raises(InfFsNotADirectoryError):
        read_bytes(overlay, StandardPath('/x/y'))


def test_write_creates_upper_and_shadows_lower() -> None:
    overlay, upper, lower = _make(lower_files={StandardPath('/a.bin'): b'lower'})
    write_bytes(overlay, StandardPath('/a.bin'), b'upper')
    assert read_bytes(upper, StandardPath('/a.bin')) == b'upper'
    assert read_bytes(lower, StandardPath('/a.bin')) == b'lower'
    assert read_bytes(overlay, StandardPath('/a.bin')) == b'upper'


def test_write_materializes_lower_parents() -> None:
    overlay, upper, _ = _make(lower_files={StandardPath('/dir/x.bin'): b'x'})
    write_bytes(overlay, StandardPath('/dir/y.bin'), b'y')
    assert read_bytes(upper, StandardPath('/dir/y.bin')) == b'y'
    assert [info.name for info in overlay.iterdir(StandardPath('/dir'))] == ['x.bin', 'y.bin']


def test_write_over_directory_is_rejected() -> None:
    overlay, _, _ = _make(lower_files={StandardPath('/dir/x.bin'): b'x'})
    with pytest.raises(InfFsIsADirectoryError):
        write_bytes(overlay, StandardPath('/dir'), b'x')


def test_mkdir_materializes_lower_parents() -> None:
    overlay, upper, _ = _make(lower_files={StandardPath('/dir/x.bin'): b'x'})
    overlay.mkdir(StandardPath('/dir/sub'))
    assert upper.stat(StandardPath('/dir/sub')).kind is FileKind.DIRECTORY
    assert [info.name for info in overlay.iterdir(StandardPath('/dir'))] == ['sub', 'x.bin']


def test_mkdir_requires_existing_parent_without_parents_flag() -> None:
    overlay, _, _ = _make()
    with pytest.raises(InfFsNotFoundError):
        overlay.mkdir(StandardPath('/missing/sub'))


def test_mkdir_parents_creates_missing_ancestors() -> None:
    overlay, upper, _ = _make()
    overlay.mkdir(StandardPath('/a/b'), parents=True)
    assert upper.stat(StandardPath('/a/b')).kind is FileKind.DIRECTORY
    assert overlay.stat(StandardPath('/a/b')).kind is FileKind.DIRECTORY


def test_unlink_whiteouts_lower_entry() -> None:
    overlay, _, lower = _make(lower_files={StandardPath('/a.bin'): b'a'})
    overlay.unlink(StandardPath('/a.bin'))
    with pytest.raises(InfFsNotFoundError):
        overlay.stat(StandardPath('/a.bin'))
    assert read_bytes(lower, StandardPath('/a.bin')) == b'a'
    assert [info.name for info in overlay.iterdir(StandardPath('/'))] == []
    overlay.unlink(StandardPath('/a.bin'), missing_ok=True)


def test_unlink_removes_upper_and_hides_lower() -> None:
    overlay, upper, lower = _make(
        {StandardPath('/a.bin'): b'upper'},
        {StandardPath('/a.bin'): b'lower'},
    )
    overlay.unlink(StandardPath('/a.bin'))
    with pytest.raises(InfFsNotFoundError):
        overlay.stat(StandardPath('/a.bin'))
    with pytest.raises(InfFsNotFoundError):
        upper.stat(StandardPath('/a.bin'))
    assert read_bytes(lower, StandardPath('/a.bin')) == b'lower'


def test_unlink_upper_file_shadowing_lower_directory() -> None:
    overlay, _, _ = _make(
        {StandardPath('/x'): b'file'},
        {StandardPath('/x/y'): b'deep'},
    )
    overlay.unlink(StandardPath('/x'))
    with pytest.raises(InfFsNotFoundError):
        overlay.stat(StandardPath('/x'))
    with pytest.raises(InfFsNotFoundError):
        read_bytes(overlay, StandardPath('/x/y'))
    assert [info.name for info in overlay.iterdir(StandardPath('/'))] == []


def test_iterdir_filters_whiteouted_lower_children() -> None:
    overlay, _, _ = _make(lower_files={StandardPath('/dir/x.bin'): b'x', StandardPath('/dir/y.bin'): b'y'})
    overlay.unlink(StandardPath('/dir/x.bin'))
    assert [info.name for info in overlay.iterdir(StandardPath('/dir'))] == ['y.bin']


def test_rmdir_rejects_non_empty_merged_directory() -> None:
    overlay, _, _ = _make(
        {StandardPath('/dir/y.bin'): b'y'},
        {StandardPath('/dir/x.bin'): b'x'},
    )
    with pytest.raises(InfFsDirectoryNotEmptyError):
        overlay.rmdir(StandardPath('/dir'))
    overlay.unlink(StandardPath('/dir/x.bin'))
    overlay.unlink(StandardPath('/dir/y.bin'))
    overlay.rmdir(StandardPath('/dir'))
    with pytest.raises(InfFsNotFoundError):
        overlay.stat(StandardPath('/dir'))


def test_rmdir_lower_only_directory_whiteouts() -> None:
    lower = MemoryFileSystem()
    lower.mkdir(StandardPath('/dir'))
    overlay = OverlayFileSystem(MemoryFileSystem(), lower)
    overlay.rmdir(StandardPath('/dir'))
    with pytest.raises(InfFsNotFoundError):
        overlay.stat(StandardPath('/dir'))
    assert [info.name for info in overlay.iterdir(StandardPath('/'))] == []


def test_rmdir_root_is_rejected() -> None:
    overlay, _, _ = _make()
    with pytest.raises(InfFsUnsupportedOperationError):
        overlay.rmdir(StandardPath('/'))


def test_whiteout_does_not_hide_recreated_upper_entry() -> None:
    overlay, _, _ = _make(lower_files={StandardPath('/a.bin'): b'lower'})
    overlay.unlink(StandardPath('/a.bin'))
    write_bytes(overlay, StandardPath('/a.bin'), b'new')
    assert read_bytes(overlay, StandardPath('/a.bin')) == b'new'


def test_mkdir_after_whiteout_recreates_directory() -> None:
    overlay, _, _ = _make(lower_files={StandardPath('/a'): b'x'})
    overlay.unlink(StandardPath('/a'))
    overlay.mkdir(StandardPath('/a'))
    assert overlay.stat(StandardPath('/a')).kind is FileKind.DIRECTORY
    assert [info.name for info in overlay.iterdir(StandardPath('/a'))] == []


def test_invalid_paths_are_rejected() -> None:
    overlay, _, _ = _make()
    with pytest.raises(InfFsInvalidPathError):
        read_bytes(overlay, StandardPath('relative'))
    with pytest.raises(InfFsInvalidPathError):
        read_bytes(overlay, StandardPath('/a/../b'))


def test_mount_integration_and_error_rebasing() -> None:
    overlay, _, _ = _make(lower_files={StandardPath('/x.bin'): b'x'})
    vfs = MountTable()
    vfs.mount(StandardPath('/m'), overlay)
    assert read_bytes(vfs, StandardPath('/m/x.bin')) == b'x'
    write_bytes(vfs, StandardPath('/m/y.bin'), b'y')
    assert read_bytes(overlay, StandardPath('/y.bin')) == b'y'
    with pytest.raises(InfFsNotFoundError) as excinfo:
        read_bytes(vfs, StandardPath('/m/missing'))
    assert excinfo.value.path == StandardPath('/m/missing')


def test_whiteouts_persist_across_overlay_instances() -> None:
    upper = MemoryFileSystem()
    lower = MemoryFileSystem({StandardPath('/a.bin'): b'a', StandardPath('/dir/x.bin'): b'x'})
    first = OverlayFileSystem(upper, lower)
    assert first.whiteout_dir == StandardPath('/.whiteouts')
    first.unlink(StandardPath('/a.bin'))
    first.unlink(StandardPath('/dir/x.bin'))
    first.rmdir(StandardPath('/dir'))

    reopened = OverlayFileSystem(upper, lower)
    with pytest.raises(InfFsNotFoundError):
        reopened.stat(StandardPath('/a.bin'))
    with pytest.raises(InfFsNotFoundError):
        reopened.stat(StandardPath('/dir'))
    assert [info.name for info in reopened.iterdir(StandardPath('/'))] == []


def test_whiteouts_persist_on_host_directory(tmp_path: Path) -> None:
    lower = MemoryFileSystem({StandardPath('/a.bin'): b'a'})
    first = OverlayFileSystem(_host(tmp_path), lower)
    first.unlink(StandardPath('/a.bin'))

    reopened = OverlayFileSystem(_host(tmp_path), lower)
    with pytest.raises(InfFsNotFoundError):
        reopened.stat(StandardPath('/a.bin'))
    assert [info.name for info in reopened.iterdir(StandardPath('/'))] == []


def test_whiteout_dir_is_hidden_and_reserved() -> None:
    overlay, upper, _ = _make(
        lower_files={StandardPath('/a.bin'): b'a', StandardPath('/.whiteouts/secret.bin'): b'secret'}
    )
    overlay.unlink(StandardPath('/a.bin'))
    assert upper.stat(StandardPath('/.whiteouts')).kind is FileKind.DIRECTORY
    assert [info.name for info in overlay.iterdir(StandardPath('/'))] == []
    with pytest.raises(InfFsInvalidPathError):
        overlay.stat(StandardPath('/.whiteouts'))
    with pytest.raises(InfFsInvalidPathError):
        read_bytes(overlay, StandardPath('/.whiteouts/secret.bin'))
    with pytest.raises(InfFsInvalidPathError):
        write_bytes(overlay, StandardPath('/.whiteouts/secret.bin'), b'x')
    with pytest.raises(InfFsInvalidPathError):
        overlay.unlink(StandardPath('/.whiteouts/secret.bin'), missing_ok=True)


def test_whiteout_marker_is_hashed_and_keeps_original_path() -> None:
    overlay, upper, _ = _make(lower_files={StandardPath('/dir/a.bin'): b'a'})
    overlay.unlink(StandardPath('/dir/a.bin'))
    markers = list(upper.iterdir(overlay.whiteout_dir))
    assert len(markers) == 1
    assert len(markers[0].name) == 64
    assert read_bytes(upper, overlay.whiteout_dir / markers[0].name) == b'/dir/a.bin'


def test_whiteout_dir_accepts_absolute_single_segment() -> None:
    upper = MemoryFileSystem()
    lower = MemoryFileSystem({StandardPath('/a.bin'): b'a'})
    overlay = OverlayFileSystem(upper, lower, whiteout_dir='/.state')
    overlay.unlink(StandardPath('/a.bin'))
    assert overlay.whiteout_dir == StandardPath('/.state')
    assert [info.name for info in overlay.iterdir(StandardPath('/'))] == []
    with pytest.raises(InfFsInvalidPathError):
        list(overlay.iterdir(StandardPath('/.state')))


@pytest.mark.parametrize(
    'whiteout_dir',
    ['', '.', '/', '..', 'a/b', '/a/b', '/c/x', r'C:\wh', 'CON', 'bad.', 'bad '],
)
def test_invalid_whiteout_dir_is_rejected(whiteout_dir: str) -> None:
    with pytest.raises(InfFsInvalidPathError):
        OverlayFileSystem(MemoryFileSystem(), MemoryFileSystem(), whiteout_dir=whiteout_dir)


def test_whiteout_dir_file_conflict_is_rejected() -> None:
    upper = MemoryFileSystem({StandardPath('/.whiteouts'): b'x'})
    with pytest.raises(InfFsNotADirectoryError):
        OverlayFileSystem(upper, MemoryFileSystem())


def test_corrupted_whiteout_markers_are_ignored(caplog: pytest.LogCaptureFixture) -> None:
    upper = MemoryFileSystem()
    upper.mkdir(StandardPath('/.whiteouts'))
    write_bytes(upper, StandardPath('/.whiteouts/not-a-marker'), b'not a path')
    write_bytes(upper, StandardPath('/.whiteouts/' + '0' * 64), b'relative')
    lower = MemoryFileSystem({StandardPath('/a.bin'): b'a'})

    with caplog.at_level('WARNING'):
        overlay = OverlayFileSystem(upper, lower)

    assert read_bytes(overlay, StandardPath('/a.bin')) == b'a'
    assert 'whiteout' in caplog.text


def test_persisted_whiteout_applies_to_lower_wins() -> None:
    upper = MemoryFileSystem()
    lower = MemoryFileSystem({StandardPath('/a.bin'): b'lower'})
    OverlayFileSystem(upper, lower, strategy=OverlayStrategy.LOWER_WINS).unlink(StandardPath('/a.bin'))

    reopened = OverlayFileSystem(upper, lower, strategy=OverlayStrategy.LOWER_WINS)
    with pytest.raises(InfFsNotFoundError):
        reopened.stat(StandardPath('/a.bin'))


class _FoldedMemoryFileSystem(MemoryFileSystem):
    """声明不区分大小写，并把输入路径折叠后交给内存树（测试用）。"""

    case_sensitive = False

    @staticmethod
    def _fold(path: StandardPath) -> StandardPath:
        return StandardPath('/' + '/'.join(part.casefold() for part in path.parts[1:]))

    def stat(self, path: StandardPath) -> FileInfo:
        return super().stat(self._fold(path))

    def iterdir(self, path: StandardPath) -> Iterator[FileInfo]:
        return super().iterdir(self._fold(path))

    def open(self, path: StandardPath, *, mode: OpenMode = OpenMode.READ) -> FileHandle:
        return super().open(self._fold(path), mode=mode)


def test_whiteout_follows_case_insensitive_lower() -> None:
    upper = MemoryFileSystem()
    lower = _FoldedMemoryFileSystem({StandardPath('/a.bin'): b'a'})
    overlay = OverlayFileSystem(upper, lower)
    assert not overlay.case_sensitive

    overlay.unlink(StandardPath('/a.bin'))
    with pytest.raises(InfFsNotFoundError):
        overlay.stat(StandardPath('/A.bin'))


def test_open_read_write_copies_up_lower() -> None:
    overlay, upper, lower = _make(lower_files={StandardPath('/dir/a.bin'): b'hello'})
    with overlay.open(StandardPath('/dir/a.bin'), mode=OpenMode.READ_WRITE) as handle:
        assert handle.read() == b'hello'
        handle.seek(0)
        handle.write(b'HELLO')
    assert read_bytes(upper, StandardPath('/dir/a.bin')) == b'HELLO'
    assert read_bytes(lower, StandardPath('/dir/a.bin')) == b'hello'
    assert read_bytes(overlay, StandardPath('/dir/a.bin')) == b'HELLO'


def test_open_append_copies_up_lower() -> None:
    overlay, upper, _ = _make(lower_files={StandardPath('/a.bin'): b'base'})
    with overlay.open(StandardPath('/a.bin'), mode=OpenMode.WRITE | OpenMode.APPEND) as handle:
        handle.write(b'++')
    assert read_bytes(upper, StandardPath('/a.bin')) == b'base++'
    assert read_bytes(overlay, StandardPath('/a.bin')) == b'base++'


def test_open_truncate_does_not_copy_up() -> None:
    overlay, upper, _ = _make(lower_files={StandardPath('/a.bin'): b'base'})
    with overlay.open(StandardPath('/a.bin'), mode=OpenMode.WRITE_TRUNCATE) as handle:
        handle.write(b'new')
    assert read_bytes(upper, StandardPath('/a.bin')) == b'new'
    assert read_bytes(overlay, StandardPath('/a.bin')) == b'new'


def test_open_exclusive_rejects_visible_lower_entry() -> None:
    overlay, _, _ = _make(lower_files={StandardPath('/a.bin'): b'base'})
    with pytest.raises(InfFsAlreadyExistsError):
        overlay.open(StandardPath('/a.bin'), mode=OpenMode.WRITE | OpenMode.CREATE | OpenMode.EXCLUSIVE)


def test_open_read_handle_stays_bound_to_lower_object() -> None:
    overlay, _, _ = _make(lower_files={StandardPath('/a.bin'): b'lower'})
    handle = overlay.open(StandardPath('/a.bin'))
    assert handle.stat().size == 5
    write_bytes(overlay, StandardPath('/a.bin'), b'upper')
    assert read_bytes(overlay, StandardPath('/a.bin')) == b'upper'
    assert handle.read() == b'lower'
    assert handle.stat().size == 5
    handle.close()


def test_open_write_creates_missing_upper_file_under_lower_parent() -> None:
    overlay, upper, _ = _make(lower_files={StandardPath('/dir/a.bin'): b'a'})
    with overlay.open(StandardPath('/dir/new.bin'), mode=OpenMode.WRITE | OpenMode.CREATE) as handle:
        handle.write(b'n')
    assert read_bytes(upper, StandardPath('/dir/new.bin')) == b'n'
    assert [info.name for info in overlay.iterdir(StandardPath('/dir'))] == ['a.bin', 'new.bin']


def test_open_directory_is_rejected() -> None:
    overlay, _, _ = _make(lower_files={StandardPath('/dir/a.bin'): b'a'})
    with pytest.raises(InfFsIsADirectoryError):
        overlay.open(StandardPath('/dir'))


def test_open_write_through_upper_file_shadowing_lower_directory() -> None:
    overlay, upper, _ = _make(
        {StandardPath('/x'): b'file'},
        {StandardPath('/x/y'): b'deep'},
    )
    with overlay.open(StandardPath('/x'), mode=OpenMode.WRITE_TRUNCATE) as handle:
        handle.write(b'new')
    assert read_bytes(upper, StandardPath('/x')) == b'new'
    assert read_bytes(overlay, StandardPath('/x')) == b'new'

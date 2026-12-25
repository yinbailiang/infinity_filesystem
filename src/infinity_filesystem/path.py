import os
from pathlib import Path, PurePath, PurePosixPath, PureWindowsPath

from .environment import is_windows

__all__ = ['AnyPath', 'StandardPath', 'is_valid_posix_path', 'native_to_posix', 'posix_to_native']

type StrPath = str | os.PathLike[str] | PurePath
# 入口宽松、VFS 层严格：AnyPath 只用于构造/拼接入口（见 ADR-0001 决策 13）
type AnyPath = str | os.PathLike[str] | StandardPath


def is_valid_posix_path(s: str) -> bool:
    """语言内 POSIX 路径合法性（纯语法校验，无文件系统访问）。

    - 非空
    - 无 NUL 字符（:class:`PurePosixPath` 拒绝）
    - 可被 :class:`PurePosixPath` 解析

    注意：本函数面向 FS 边界校验；而 ``StandardPath('')`` 会得到 ``'.'``
    （path 层宽松、允许可拼接的中阀值），两者语义不同。
    """
    if not s or '\x00' in s:
        return False
    try:
        PurePosixPath(s)
        return True
    except ValueError:
        return False


def posix_to_native(path: str, *, platform: str | None = None) -> Path:
    """语言内 POSIX 路径 → 当前平台原生 Path。

    - POSIX（linux/mac）：原样使用
    - Windows：``/c/foo/bar`` → ``C:/foo/bar``（盘符转大写）；相对路径由 pathlib 转换分隔符
    - ``platform`` 可注入（默认 ``sys.platform``），便于跨平台测试
    """
    if not is_windows(platform):
        return Path(path)
    pure = PurePosixPath(path)
    parts = pure.parts
    if pure.is_absolute() and len(parts) >= 2 and len(parts[1]) == 1 and parts[1].isalpha():
        drive = parts[1].upper() + ':'
        tail = '/'.join(parts[2:])
        return Path(f'{drive}/{tail}' if tail else f'{drive}/')
    return Path(path)


def native_to_posix(path: StrPath, *, platform: str | None = None) -> str:
    """原生路径 → 语言内 POSIX 形式（``/`` 分割；Windows 盘符转 ``/c/`` 小写）。

    - POSIX：直接 :meth:`pathlib.PurePath.as_posix`；反斜杠是合法文件名字符，不参与分隔
    - Windows：``C:/foo/bar`` → ``/c/foo/bar``；UNC / 设备路径无法映射，抛 :class:`ValueError`
    - 与平台语义错配的 :class:`PureWindowsPath`（在 POSIX 下）或
      :class:`PurePosixPath`（在 Windows 下）直接抛 :class:`ValueError`，不做静默解释
    """
    raw = os.fspath(path)
    windows = is_windows(platform)
    if isinstance(path, PureWindowsPath) and not windows:
        raise ValueError(f'POSIX 语义下不接受 PureWindowsPath：{raw!r}')
    if isinstance(path, PurePosixPath) and windows:
        raise ValueError(f'Windows 语义下不接受 PurePosixPath：{raw!r}')
    if not windows:
        return Path(raw).as_posix()
    win = PureWindowsPath(raw)
    drive = win.drive
    if not drive:
        return win.as_posix()
    if len(drive) > 2 or drive.startswith(('\\\\', '//')):
        raise ValueError(f'语言内路径不支持 UNC / 设备路径形式：{raw!r}')
    tail = '/'.join(win.parts[1:])
    letter = drive[0].lower()
    return f'/{letter}/{tail}' if tail else f'/{letter}'


def _to_language(value: AnyPath) -> str:
    """统一为语言内 POSIX 字符串。

    规则：

    - :class:`StandardPath` 取语言形式；
    - ``str`` 参数视为**语言内**路径（来源是 OS 时应改用 ``from_native``）；
    - ``os.PathLike``（含 :class:`pathlib.PurePath`）按 ``os.fspath`` 协议视为
      **原生**路径，再经 :func:`native_to_posix` 转换。
    """
    if isinstance(value, StandardPath):
        return str(value)
    if isinstance(value, str):
        return value
    return native_to_posix(value)


class StandardPath:
    """统一的标准路径类型，用法与 :class:`pathlib.Path` 一致。

    核心不变量：

    - **值语义**（``str()`` / ``repr()`` / ``==`` / ``hash()`` / ``parts`` 等）永远是
      语言内 POSIX 形式（Windows 盘符为 ``/c/...``），跨平台稳定；
    - 本类型只描述路径，不访问文件系统；IO 由
      :class:`~infinity_filesystem.filesystem.MountTable` 与文件系统后端提供。

    本类型**刻意不实现** ``os.PathLike``（也不提供 ``__bytes__``）：统一只暴露
    一种路径表示，避免 ``str(p)``、``os.fspath(p)``、``bytes(p)`` 在 Windows 上
    给出多种不同路径的歧义。需要原生形式时显式转换：``p.to_native()`` /
    ``StandardPath.from_native(...)``。

    入口约定：

    - 构造参数中的 ``str`` 视为**语言内**路径；来自 OS 的字符串（``sys.argv`` /
      环境变量 / 套接字）请使用 :meth:`from_native`；
    - ``os.PathLike``（含 :class:`pathlib.PurePath`）按 ``os.fspath`` 协议视为
      **原生**路径；与平台错配的 :class:`PureWindowsPath` / :class:`PurePosixPath`
      会抛 :class:`ValueError`；
    - ``.drive`` 恒为空（语言内没有盘符概念，盘符是普通路径段 ``parts[1]``）；
    - 语言内路径不折叠 ``..``；拒绝或解析 ``..`` 是后端 / capability 层的职责。

    使用示例::

        p = StandardPath('/c/project') / 'models' / 'user.infd'
        p.suffix          # '.infd'
        p.parent          # StandardPath('/c/project/models')
    """

    __slots__ = ('_path',)

    _path: PurePosixPath

    def __init__(self, *pathsegments: AnyPath) -> None:
        self._path = PurePosixPath(*(_to_language(seg) for seg in pathsegments))

    # ---- 构造与转换 ----

    @classmethod
    def from_native(cls, path: AnyPath) -> StandardPath:
        """由原生路径（:class:`pathlib.Path` 或原生字符串）构造。"""
        if isinstance(path, StandardPath):
            return cls(str(path))
        return cls(native_to_posix(path))

    def to_native(self) -> Path:
        """转为当前平台原生 :class:`pathlib.Path`。"""
        return posix_to_native(str(self._path))

    @classmethod
    def _wrap(cls, path: PurePosixPath) -> StandardPath:
        obj = object.__new__(cls)
        obj._path = path
        return obj

    # ---- 协议 ----

    def __str__(self) -> str:
        return str(self._path)

    def __repr__(self) -> str:
        return f'{type(self).__name__}({str(self)!r})'

    def __hash__(self) -> int:
        return hash(self._path)

    def __eq__(self, other: object) -> bool:
        if isinstance(other, StandardPath):
            return self._path == other._path
        return NotImplemented

    def __lt__(self, other: object) -> bool:
        if isinstance(other, StandardPath):
            return self._path < other._path
        return NotImplemented

    def __le__(self, other: object) -> bool:
        if isinstance(other, StandardPath):
            return self._path <= other._path
        return NotImplemented

    def __gt__(self, other: object) -> bool:
        if isinstance(other, StandardPath):
            return self._path > other._path
        return NotImplemented

    def __ge__(self, other: object) -> bool:
        if isinstance(other, StandardPath):
            return self._path >= other._path
        return NotImplemented

    def __truediv__(self, key: AnyPath) -> StandardPath:
        return self._wrap(self._path / _to_language(key))

    def __rtruediv__(self, key: AnyPath) -> StandardPath:
        return self._wrap(PurePosixPath(_to_language(key)) / self._path)

    # ---- 纯路径操作（语言内形式，无文件系统访问） ----

    @property
    def parts(self) -> tuple[str, ...]:
        return self._path.parts

    @property
    def drive(self) -> str:
        """恒为空字符串；盘符在语言内是普通路径段（``parts[1]``）。"""
        return self._path.drive

    @property
    def root(self) -> str:
        return self._path.root

    @property
    def anchor(self) -> str:
        return self._path.anchor

    @property
    def name(self) -> str:
        return self._path.name

    @property
    def suffix(self) -> str:
        return self._path.suffix

    @property
    def suffixes(self) -> list[str]:
        return self._path.suffixes

    @property
    def stem(self) -> str:
        return self._path.stem

    @property
    def parent(self) -> StandardPath:
        return self._wrap(self._path.parent)

    @property
    def parents(self) -> tuple[StandardPath, ...]:
        """上级路径序列（元组，支持索引 / 切片 / 迭代 / ``in``）。"""
        return tuple(self._wrap(p) for p in self._path.parents)

    def joinpath(self, *pathsegments: AnyPath) -> StandardPath:
        return self._wrap(self._path.joinpath(*(_to_language(seg) for seg in pathsegments)))

    def with_name(self, name: str) -> StandardPath:
        return self._wrap(self._path.with_name(name))

    def with_stem(self, stem: str) -> StandardPath:
        return self._wrap(self._path.with_stem(stem))

    def with_suffix(self, suffix: str) -> StandardPath:
        return self._wrap(self._path.with_suffix(suffix))

    def relative_to(self, other: AnyPath) -> StandardPath:
        return self._wrap(self._path.relative_to(_to_language(other)))

    def is_relative_to(self, other: AnyPath) -> bool:
        return self._path.is_relative_to(_to_language(other))

    def match(self, pattern: str) -> bool:
        return self._path.match(pattern)

    def full_match(self, pattern: str) -> bool:
        """路径是否完整匹配 glob 模式（支持 ``*`` / ``**``）。"""
        return self._path.full_match(pattern)

    def is_absolute(self) -> bool:
        return self._path.is_absolute()

    def as_posix(self) -> str:
        return str(self._path)

# ADR-0005：嵌入式 VFS 当前设计基线

- 状态：已采纳（当前唯一有效基线）
- 日期：2026-12-25
- 决策者：项目维护者
- 影响版本：0.3.0+（不引入新的破坏性 API 变更）
- 取代：ADR-0001、ADR-0002、ADR-0003、ADR-0004（均标为已弃用/已废止，原文保留作历史）

## 背景

0.2 → 0.3 的能力对象模型重构及其后的实现迭代完成后，既有 ADR 中保留了大量已不存在的
概念（v1 协议、`OverlayFileSystem`、`GlobPolicy`、`ReadOnlyPolicyFileSystem`、FUSE 适配器、
SQLite 后端、`Cursor`、`Known`、`@capability`、`FileSystemMixin` 等），而若干契约
（挂载错误路径、虚拟节点探测、mtime 粒度、处理器生命周期、后端语义一致性）在实现中
进一步收敛。本 ADR 以**现行代码**为准给出整合后的当前设计基线，并取代不再匹配的旧 ADR。

## 决策摘要

| # | 决策 | 理由 |
| --- | --- | --- |
| 1 | 定位为嵌入式 VFS 原语库：零运行时依赖、Python ≥3.15；不做安全沙盒、全局 `open`/`os` 替换、隐式宿主回落、事务 / 快照 / 事件 / 并发控制 | 可注入、可审计、可测试；边界可声明 |
| 2 | `StandardPath` 是纯路径值（语言内 POSIX，Windows 盘符写作 `/c/...`），不访问文件系统；`AnyPath` 只作构造 / 拼接入口；VFS 层严格只收 `StandardPath` | 路径语义跨平台稳定；入口宽松、内部严格 |
| 3 | 路径轴与 IO 分离：`FileSystem.resolve(path) -> File \| Absent(error)`；`Absent.error` 限定 `InfFsPathError \| InfFsAccessError` | 路径失败与能力不支持分离，调用方不用异常控制流 |
| 4 | 能力是绑定路径的不透明句柄（`Capability` ABC，`__init_subclass__` 强制非空且唯一的 `kind` 并自动注册）；能力正交拆分、互不继承 | 最小权限可授予；后端只实现子集；类型与运行时一致 |
| 5 | 生命周期由能力管理：`with capability as handler` 激活并取得处理器，`__exit__` 释放；处理器协议只声明操作、不暴露 `close()`；`with` 退出后对处理器操作抛 `ValueError`，重新进入可再激活；跨作用域用 `ExitStack` | 资源归属唯一；副作用显式；Memory 与 Host 行为一致 |
| 6 | 能力元数据（`pos` / `names` / `create_exclusive` / `mtime`）留在能力对象；**没有 `Cursor`**：同一次 `resolve` 得到的能力共享该节点的 `f_pos`，不同 `resolve` 相互独立 | 位置语义绑定对象身份而非调用参数 |
| 7 | 探测与获取：`File.probe(Cap)` 永不抛异常，返回能力对象 / `Unknown`（后端不认识）/ `Unsupported`（知道但不支持：类型不匹配、只读挂载、策略拒绝、权限不足）；`acquire[...]` 返回能力元组，`Absent` 抛 `error`，`Unknown` / `Unsupported` 分别抛 `InfFsUnknownCapabilityError` / `InfFsUnsupportedCapabilityError`；`acquire` 不激活资源 | 探测是总函数；获取失败语义单一 |
| 8 | `File` 暴露 `canonical_path`（别名解析后的规范路径）与 `name_semantics`；`NameSemantics(fold, validate)` 以行为描述名称等价与合法性（预设 POSIX_NAMES / CASEFOLD_NAMES / NFD_CASEFOLD_NAMES / WINDOWS_NAMES；平台名称规则见 ADR-0006） | 组合层按真实资源授权；大小写 / Unicode / 保留名统一表达 |
| 9 | 异常族以 `InfFsError` 为根，分 Path / Access / IO / Capability 四条语义轴，不继承 `OSError`；异常携带 `path`；errno 不落在异常字段上（`from exc` 保留原因链） | 隔离宿主异常语义；避免与内建同名 |
| 10 | 文件内容能力正交：ReadableFile / WritableFile / SeekableFile / TruncateFile；目录读写正交：ReadableDirectory（entries 枚举）/ WritableDirectory（create / replace / unlink / mkdir / rmdir / rename）；Stat / Sync / Mount / PosixMode* / Acl* 各自独立 | 读写、枚举、截断、同步、权限互不隐含 |
| 11 | 后端 `MemoryFileSystem`：dict 树、条目名 POSIX 语义、UTC 墙上时钟微秒 `mtime`（`resolution_ns=1_000`）；unlink / replace 后旧能力仍指向原节点；已删空目录的句柄枚举为空、stat 仍可读、变更报 NotFound；`sync` 为 no-op；不保证线程安全 | 无宿主依赖，测试替身与确定性场景可用 |
| 12 | 后端 `HostDirectory` 分平台驱动：`host/_posix.py`（dirfd / openat）、`host/_path.py`（非 dirfd 路径回退），共享节点与能力包装在 `host/_common.py`；名称语义与 mtime 粒度由 `environment` 实测探针（`host_names` / `host_mtime_resolution_ns`）得出并按根缓存 | POSIX fd 语义一致；Windows/macOS 行为显式化 |
| 13 | 宿主语义：POSIX 解析时即固定 fd（fd→inode，rename / unlink / replace 后旧能力继续可用）；符号链接在根内解析，越界 / 成环 → `InfFsPathEscapeError`；权限按真实 open / `os.access` 校验；非 dirfd 平台能力较弱（无旧句柄语义、无 POSIX mode、目录 sync 不可用） | 对齐 `open(2)` 语义；平台差异由模式标志门控 |
| 14 | 持久化：写入每次调用后 flush 到内核；`SyncCapability` 对文件 / 目录 `fsync`（POSIX 目录可用）；`replace` = 同目录临时文件写入并 `fsync` 后 `os.replace`（目录项持久化由目录 `SyncCapability` 负责，`replace` 自身不做父目录 `fsync`） | 持久化归属显式；语义与实现一致 |
| 15 | 挂载：`MountTable` 最长前缀（路径分量边界）路由；根与挂载点祖先合成虚拟目录；只读挂载拦截写类能力（`probe` → `Unsupported`）；挂载即能力（仅 `WritableMountCapability` 可变更）并拒绝重复挂载与挂载环；`MountEntry` 不暴露被挂载的 FS | 默认拒绝、无宿主回落、可嵌套组合 |
| 16 | 挂载错误路径：`_MountedFile.probe` 返回的能力经统一代理（按基类缓存的动态子类 + `_RemappingHandler`）把 `InfFsError.path` 从后端本地路径重写为命名空间路径；嵌套挂载逐层复合；挂载表自身合成的能力不包装 | 满足异常 `path` 为全局命名空间路径的契约 |
| 17 | 虚拟目录探测：Stat / ReadableDirectory / ReadableMount / WritableMount 合成；`is_known_capability` 判定的库内已知但不可用能力 → `Unsupported`；未知能力 → `Unknown` | 与真实后端的 Unknown / Unsupported 语义一致 |
| 18 | 策略：`PolicyFileSystem(backend, rules, default=Access.NONE)` 在 resolve / probe 处做衰减；首条命中、默认拒绝；基于 `canonical_path` 与 `name_semantics` 折叠匹配（`PurePosixPath.full_match`）；`/src/**` 只匹配严格子路径；**不是安全沙盒** | 防误用与最小权限；别名与等价路径按同一资源授权 |
| 19 | 权限：POSIX mode 与 Windows ACL 各自一对读写能力（`PosixModeRead|WriteCapability`、`AclRead|WriteCapability`）；权限位不属于 `FileInfo`；ACL 能力面已定义、当前显式 `Unsupported` | 权限描述符异构，不可硬统一 |
| 20 | 适配与助手：`openfs`（`OpenMode` 位标志 → `io.RawIOBase` 的 `FileHandle`）、`walk` / `acquire_at`、`chunks`（read_all / read_chunks / write_all） | 接入标准 IO 生态；遍历与流式只在助手层 |
| 21 | 包布局：一个文件夹就是一个命名空间，包内直接模块名扁平导出；子包只作为命名空间暴露（不向父层展开）；不设 `__version__` | 导出规则唯一；避免双真相源 |
| 22 | 移除项：`fuse/`、`backend/sqlite.py`、`backend/overlay.py` 及其测试不再提供 | 库定位收敛到 VFS 原语 |
| 23 | 语义契约与质量门：`tests/filesystem/backend/test_semantics.py` 以同一组断言锁定 6 个目标（memory / host × raw / mounted / policy）；平台差异用 `posix_semantics` / `detached_handle` 标志门控；pyright strict 零遮蔽、三平台 CI（Linux / Windows / macOS）与 pre-commit 为门禁 | 多后端与组合层语义不漂移 |

## 1. 定位与边界

**是**：嵌入式 VFS 原语库；语言内路径值语义；能力协议与能力对象；内存与宿主后端；
挂载路由与策略衰减；标准 IO 适配与遍历 / 流式助手。

**不是**：

- 不是操作系统级安全沙盒：策略层与挂载只防误用，无法阻止第三方直接调用 `builtins.open()`；
- 不是 POSIX 完整模拟：无硬链接、xattr、mmap、文件锁、umask；
- 不是 `os` / `open` 的全局替换层（明确拒绝 monkey-patch）；
- 不提供 FUSE、SQLite、Overlay 适配 / 后端；
- 不内建事务、快照、事件监听与并发控制（当前定位单线程工具 / 测试替身）；
- 不负责编译单元抽象（源码单元 `File` 不属本库）。

## 2. 路径与值语义

- `StandardPath` 的值语义（`str` / `repr` / `==` / `hash` / `parts` 等）永远是语言内 POSIX 形式，
  Windows 盘符写作 `/c/...`；它只描述路径，不访问文件系统；
- 构造约定：`str` 视为语言内路径；`os.PathLike`（含 `pathlib.PurePath`）按原生路径解释并转换；
  `from_native` / `to_native` 是显式转换边界；平台错配的 `PureWindowsPath` / `PurePosixPath` 抛 `ValueError`；
- `StandardPath` 不实现 `os.PathLike` 与 `__bytes__`；`.drive` 恒为空，盘符是普通路径分量；
- 路径层不折叠 `..`；`FileSystem.resolve` 一律拒绝相对路径与含 `..` 的路径（`Absent(InfFsInvalidPathError)`）；
- VFS 层（协议、后端、挂载表、策略层）方法只接受 `StandardPath`；`AnyPath` 仅用于构造 / 拼接入口；
  后端只看到挂载点内的后端本地绝对路径（如 `/src/x` → 后端 `/x`）。

## 3. 能力模型与四态探测

能力是“绑定到某个路径的操作许可”，不是文件系统的成员方法：

```python
class ReadableFileCapability(Capability):
    kind: ClassVar[str] = 'readable-file'

    @property
    def pos(self) -> int: ...

    def __enter__(self) -> ReadableFileHandler: ...
    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None: ...


class ReadableFileHandler(CapabilityHandler, Protocol):
    def readinto(self, buffer: Buffer) -> int: ...
```

内置能力（14 个，互不继承）：

| 类别 | 能力 | 处理器方法 / 元数据 |
| --- | --- | --- |
| 文件内容 | `ReadableFileCapability` | `readinto(buffer) -> int`；元数据 `pos` |
| | `WritableFileCapability` | `write(data) -> int` / `append(data) -> int`；元数据 `pos` |
| | `SeekableFileCapability` | `seek(offset, whence) -> int` / `tell() -> int`；元数据 `pos` |
| | `TruncateFileCapability` | `truncate(size) -> None`；元数据 `pos` |
| 目录 | `ReadableDirectoryCapability` | `entries() -> Iterator[DirectoryEntry]`；元数据 `names` |
| | `WritableDirectoryCapability` | `create` / `replace` / `unlink` / `mkdir` / `rmdir` / `rename`；元数据 `names`、`create_exclusive` |
| 元数据与同步 | `StatCapability` | `stat() -> FileInfo`；元数据 `mtime: MtimeInfo \| None` |
| | `SyncCapability` | `sync() -> None` |
| 挂载 | `ReadableMountCapability` | `mounts() -> Iterator[MountEntry]` |
| | `WritableMountCapability` | `mount(name, filesystem, readonly)` / `unmount(name)` |
| 权限 | `PosixModeReadCapability` / `PosixModeWriteCapability` | `read_mode() -> int` / `chmod(mode)` |
| | `AclReadCapability` / `AclWriteCapability` | `read_sddl() -> str` / `write_sddl(sddl)` |

- 记录类型：`FileInfo(name, kind, size=None, mtime_ns=None)`、`FileKind`（FILE / DIRECTORY / OTHER）、
  `MtimeInfo(clock, resolution_ns=None, settable=False)`、`DirectoryEntry(name, kind)`、`MountEntry(path, readonly)`；
- `Capability.__init_subclass__` 强制子类定义非空且唯一的 `kind` 并自动注册；查询接口为
  `Capability.list_capabilities()` / `get_capability()` / `require_capabilities()`；
- 分类判定在 `capabilities/classification.py`：`WRITE_CAPABILITIES` / `is_write_capability`
  （WritableFile / TruncateFile / WritableDirectory / WritableMount / Sync / PosixModeWrite / AclWrite）
  供只读挂载与策略层共用；`KNOWN_CAPABILITIES` / `is_known_capability` 覆盖全部内置能力族（含子类）；
- `acquire[*Caps](fs, path)` 的 DSL 由 `GenericFunctional` 承载类型外形，运行期 `__class_getitem__`
  返回获取函数；`resolve(file_system, *paths)` 提供多路径解析助手。

```python
resolved = fs.resolve(path)
if isinstance(resolved, Absent):
    ...  # 路径不存在 / 非法 / 越界 / 无权限（error 携带原因）
else:
    probe = resolved.probe(ReadableFileCapability)
    if probe is Unsupported:
        ...  # 后端明确不支持（类型不匹配、只读挂载、策略拒绝、权限不足）
    elif probe is Unknown:
        ...  # 后端不认识该能力，不等同于不支持
    else:
        ...  # probe 是能力对象
```

- `probe` 是能力轴探测且**永不抛异常**；路径轴失败只通过 `resolve` 的 `Absent` 表达；
- `File` 还提供 `canonical_path` 与 `name_semantics`；组合层据此对真实资源授权。

## 4. 生命周期、位置与句柄契约

- 能力在 `__enter__` 激活并返回处理器，`__exit__` 释放；处理器协议不暴露 `close()`；
  `with` 退出后对处理器操作抛 `ValueError`，重新进入同一能力可再次激活；跨作用域持有时用
  `contextlib.ExitStack.enter_context(capability)`；
- 位置：同一次 `resolve` 得到的所有能力共享该节点的 `f_pos`（能力元数据 `pos` 只读可见），
  不同 `resolve` 相互独立；**不存在 `Cursor` 参数**；
- 处理器操作契约：
  - `readinto(buffer)` 返回读入字节数，0 表示 EOF；越过 EOF 的读返回 0；
  - `write(data)` 在当前位置写入，越界零填充扩展；`append(data)` 不读 `pos`，写后 `pos` 更新为新 EOF；
  - `seek` 支持 SEEK_SET / SEEK_CUR / SEEK_END，非法 `whence` 或负位置抛 `ValueError`；
  - `truncate(size)` 缩小或零填充扩展，负值抛 `ValueError`，不改变 `pos`；
  - `entries()` 返回枚举时的快照（按名称排序）；
  - 目录变更错误：已存在 → `InfFsAlreadyExistsError`，不存在 → `InfFsNotFoundError`，
    unlink / replace 目录 → `InfFsIsADirectoryError`，rmdir / rename 目标类型不符 →
    `InfFsNotADirectoryError`，非空目录 → `InfFsDirectoryNotEmptyError`，非法条目名 →
    `InfFsInvalidPathError`；`rename(old, old)` 为无操作；
- 节点身份：`unlink` / `rename` 覆盖 / `replace` 后，已获取的文件能力继续操作原节点（POSIX fd→inode 语义，
  Memory 亦按此实现）；已获取的目录能力在空目录被 `rmdir` / 覆盖后仍可 `stat`、枚举为空，但变更操作报 `NotFound`。


## 5. 后端

### 5.1 `MemoryFileSystem`

- 纯内存 dict 目录树；条目名按 `POSIX_NAMES`；提供 Stat / ReadableFile / WritableFile / SeekableFile /
  TruncateFile / ReadableDirectory / WritableDirectory / Sync；`create_exclusive` 为真（排他创建原子）；
  对 PosixMode* / Acl* 等未实现能力 `probe` 返回 `Unknown`；
- mtime 使用 Unix 纪元 UTC 墙上时钟（`datetime.now(UTC)`，微秒粒度，`resolution_ns=1_000`）；
  写入 / 追加 / 截断 / 目录变更更新 mtime；
- 节点语义按 POSIX：`unlink` / `replace` / `rename` 后旧能力继续操作原节点；空目录 `rmdir` / 被覆盖后，
  已获取的目录能力枚举为空、`stat` 仍为目录、变更操作报 `InfFsNotFoundError`；
- `sync()` 为 no-op；不保证线程安全。

### 5.2 `HostDirectory`

- `host/_filesystem.py` 只做平台分发：`os.open in os.supports_dir_fd` → `host/_posix.py` 的
  `PosixPlatform`，否则 `host/_path.py` 的 `PathPlatform`；能力探测、错误映射与能力包装在
  `host/_common.py` 的 `HostNode`；
- 根内收容：`resolve` 拒绝相对路径 / `..`；解析结果必须仍在 `root` 内，越界或链接成环 →
  `InfFsPathEscapeError`；错误映射 `map_os_error`（FileNotFound→NotFound、FileExists→AlreadyExists、
  IsADirectory/EISDIR→IsADirectory、NotADirectory/ENOTDIR→NotADirectory、Permission→Permission、
  ENOTEMPTY→DirectoryNotEmpty、其余→IOError）；
- POSIX 驱动：持有根目录 fd，逐分量 `stat(..., dir_fd, follow_symlinks=False)` + `openat` 解析；
  `File` 在 `resolve` 时即持 fd（O_RDWR → O_RDONLY → O_WRONLY → O_PATH 回退）；read/write 用
  `pread`/`pwrite`、truncate 用 `ftruncate`、sync 用 `fsync`；目录操作经 `dir_fd`；符号链接在根内逐段解析；
  `entries()` 调用时快照并按名排序；不可读节点（权限）仍可 `stat`，读 / 写 / 枚举能力 `probe` 为 `Unsupported`；
- 非 dirfd 平台（Windows 路径回退）：按路径打开、`Path.resolve` 校验收容；`supports_posix_mode=False`、
  目录 `supports_sync=False`（文件可 sync）；旧句柄语义不成立，目录覆盖 rename 与部分 errno 映射退化；
- 权限：`can_read` / `can_write` 由真实 open 尝试与 `os.access` 决定，不足 → `probe` `Unsupported`；
  `Acl*` 恒 `Unsupported`；POSIX 下 `PosixMode*` 在持有 fd 时可用；FIFO 等特殊文件 `kind` 为 OTHER；
- 名称语义与 mtime 粒度均由 `environment` 实测（见第 7 节）。

## 6. 组合层

### 6.1 `MountTable`

- 公开方法只有 `resolve`；挂载 / 卸载只能通过 `WritableMountCapability`（挂载即能力）；
- 路由：按路径分量最长前缀匹配；命中后剥离挂载点（后端只收到后端本地路径 `/x`）；
  未覆盖路径 → `Absent(InfFsMountNotFoundError)`；后端 `Absent` 的 `error.path` 重写为命名空间路径；
- 虚拟节点（`/` 及挂载点祖先，`_VirtualFile`）：`StatCapability` 合成目录（`name=path.name`，
  根 `name=''`，`size` / `mtime_ns` 为 None）；`ReadableDirectoryCapability` 合并后端条目与子挂载点
  （排序去重、子目录优先）；`ReadableMountCapability` / `WritableMountCapability` 可用；
  其余**库内已知**能力 → `Unsupported`，**未知**能力 → `Unknown`（`is_known_capability` 判定）；
- 挂载点自身（`_MountedFile`）：`canonical_path` 合成挂载前缀；`name_semantics` 透传后端；
  只读挂载的写类能力 → `Unsupported`（`acquire` 抛 `InfFsUnsupportedCapabilityError`）；
  挂载点路径上提供 Mount 能力；存在直接子挂载时 `ReadableDirectory` 包装 `_MergedDirectoryCapability`；
- **错误路径重写**：`_MountedFile.probe` 把后端能力包进按基类缓存的动态子类代理
  （属性经 MRO 委托给内层能力），`__enter__` 返回 `_RemappingHandler`；处理器调用或进入时抛出的
  `InfFsError` 经 `_relocate_error` 重写：`path` 为空或非绝对路径则不动，本地 `/` → `mount_path`，
  否则 `mount_path / local.relative_to('/')`；嵌套挂载逐层复合；挂载表自身合成的能力（挂载能力、虚拟节点）不包装；
- 冲突与校验：同点重复挂载、挂载自身或成环（`_contains` 递归检测）→ `InfFsMountConflictError`；
  `unmount` 非挂载点 → `InfFsMountNotFoundError`；挂载名必须为单段合法条目名；
- `MountTable` 自身实现 `FileSystem` 协议，可被再次挂载。

### 6.2 `PolicyFileSystem`

- `Access`（Flag：NONE / READ / WRITE / READ_WRITE）+ `PolicyRule(pattern, access)` +
  `PolicyFileSystem(backend, rules, *, default=Access.NONE)`；
- 规则按顺序匹配、**首条命中生效**、无命中取 `default`（默认拒绝）；`pattern` 用
  `PurePosixPath.full_match` 语义（`*` 不跨段、`**` 匹配零或多段；`/src/**` 只匹配严格子路径，
  目录本身需单列 `/src` 规则）；路径与模式均按后端 `NameSemantics` 折叠后匹配；
- `resolve`：以后端返回的 `canonical_path` + `name_semantics` 计算访问位；
  后端成功但访问位为 NONE → `Absent(InfFsPermissionError)`；后端 `Absent` 且被拒 → `Absent(InfFsPermissionError)`
  （不泄露路径存在性），允许时透传后端 `Absent`；WRITE-only 仍可 `resolve` 成功（读写可用性看 `probe`）；
- `_PolicyFile.probe`：写类能力需要 WRITE，其余需要 READ；缺权限 → `Unsupported`；有权限则透传后端探测结果；
- 边界：防误用与最小权限，**不是安全沙盒**（持有被包装后端引用即可绕过）。


## 7. 名称语义与 mtime 元数据

### 7.1 名称语义（`NameSemantics`）

- `NameSemantics(fold, validate)` 以**行为**描述名称语义：`fold(a) == fold(b)` 即同一目录项；
  `validate` 对非法名抛 `InfFsInvalidPathError`（无路径时由调用方补 `with_path`）；
- 预设：`POSIX_NAMES`（恒等折叠；拒绝空名 / `.` / `..` / 含 `/` / NUL / 超过 255 字节）、
  `CASEFOLD_NAMES`（`str.casefold`）、`NFD_CASEFOLD_NAMES`（NFD + casefold，macOS 大小写不敏感近似）、
  `WINDOWS_NAMES`（Win32 去尾随点/空格 + NTFS `$UpCase` 语义：逐 BMP 码元简单成对大写，
  不做 Unicode 归一化、不做完整 casefold；按 255 个 UTF-16 码元与 Windows 保留设备名（含
  `COM¹/²/³`、`LPT¹/²/³`）校验；规则与来源见 ADR-0006）；
- `environment.host_names(root)` 实测宿主语义（临时文件探针）：Windows → `WINDOWS_NAMES`；
  区分大小写的 POSIX → `POSIX_NAMES`；macOS 非敏感 → `NFD_CASEFOLD_NAMES`；其余非敏感 → `CASEFOLD_NAMES`；
  不可写时回退平台默认；按根缓存；已知近似（未探测 Windows 按目录大小写敏感标志与卷 `$UpCase`
  版本、macOS 大小写敏感卷未表达归一化不敏感）见 ADR-0006 与 §13；
- 语义挂在 `File.name_semantics` 与目录能力的 `names` 上；`PolicyFileSystem` 用二者做规则折叠匹配，
  `walk` / `acquire_at` 等助手据此一致解释条目名。

### 7.2 mtime 元数据（`MtimeInfo` / `FileInfo.mtime_ns`）

- `FileInfo.mtime_ns` 是 per-call 整数纳秒快照；`StatCapability.mtime` 是 per-path 的
  `MtimeInfo(clock, resolution_ns=None, settable=False)`；`ClockKind` 取 `WALL` / `UNKNOWN`；
- Memory：`MtimeInfo(clock=WALL, resolution_ns=1_000)`（`datetime.now(UTC)` 微秒精度）；
- Host：`MtimeInfo(clock=WALL, resolution_ns=host_mtime_resolution_ns(root))`；该探针在可写根上创建临时文件，
  用 `os.utime(ns=...)` 按候选步长递增并观察 `st_mtime_ns` 首次变化，得到实际粒度（按根缓存）；
  不可写 / 不可测时为 `None`（表示未知）；
- 虚拟目录的 `StatCapability.mtime` 为 `None`，其 `FileInfo.mtime_ns` 为 `None`；
- 当前不提供修改 mtime 的能力（`settable=False`）。

## 8. 异常模型

```
InfFsError
├── InfFsPathError        # 路径 / 命名空间
│   ├── InfFsInvalidPathError
│   ├── InfFsNotFoundError
│   ├── InfFsNotADirectoryError
│   ├── InfFsIsADirectoryError
│   ├── InfFsAlreadyExistsError
│   ├── InfFsDirectoryNotEmptyError
│   ├── InfFsPathEscapeError
│   ├── InfFsMountNotFoundError
│   └── InfFsMountConflictError
├── InfFsAccessError      # 访问控制
│   ├── InfFsPermissionError
│   └── InfFsReadOnlyError
├── InfFsIOError          # 未归类 I/O
└── InfFsCapabilityError  # 能力语义
    ├── InfFsUnknownCapabilityError
    └── InfFsUnsupportedCapabilityError
```

- 全部以 `InfFs` 前缀命名，不继承 `OSError`；`Absent.error` 限定为 Path / Access 族异常；
- 异常携带 `path: StandardPath | None`；`with_path` 返回同类异常副本；挂载层负责把后端本地路径重写为命名空间路径；
- `from exc` 保留宿主异常原因链；errno 不在异常字段上（需要时从 `__cause__` 获取）；
- 只读挂载路径当前使用 `Unsupported` / `InfFsUnsupportedCapabilityError` 表达，`InfFsReadOnlyError` 保留在层次中但该路径不使用。

## 9. 适配与助手

- `openfs(file_system, path, mode: OpenMode = OpenMode.READ) -> FileHandle`：
  - `OpenMode` 位标志：`READ` / `WRITE` / `CREATE` / `TRUNCATE` / `APPEND` / `EXCLUSIVE` 及组合
    `READ_WRITE` / `WRITE_TRUNCATE` / `APPEND_CREATE`；校验：必须含 READ 或 WRITE；
    CREATE / TRUNCATE / EXCLUSIVE 需要 WRITE；APPEND 需要 WRITE；TRUNCATE 与 APPEND 互斥；
    EXCLUSIVE 需要 CREATE；非法组合 `ValueError`，非 `OpenMode` `TypeError`；
  - 打开流程：`resolve` 失败且含 CREATE 时经父目录 `WritableDirectoryCapability.create(name, b'')` 建空文件；
    已存在且 CREATE|EXCLUSIVE → `InfFsAlreadyExistsError`；
  - 按 mode 正交获取能力：TRUNCATE→`TruncateFileCapability`（进入后 `truncate(0)`）；
    READ→`ReadableFileCapability`；WRITE→`WritableFileCapability`；`SeekableFileCapability` 可选；
    WRITE 时 `SyncCapability` 可选；缺失能力 → `InfFsUnknownCapabilityError` / `InfFsUnsupportedCapabilityError`；
  - `FileHandle` 继承 `io.RawIOBase`：`readable()` / `writable()` / `seekable()`、
    `readinto` / `write`（APPEND 走 `append`）/ `seek` / `tell` / `truncate(size=None)` / `flush`（转发 `sync`）/ `close`
    （逆序退出全部已进入能力，幂等）；可交给 `BufferedReader` / `TextIOWrapper`；
- `walk(file_system, root, *, on_skip=None)`：前序 DFS（同层保持 `entries()` 顺序）；跳过原因
  `absent` / `denied` / `unknown` / `unsupported`，可回调 `on_skip(path, reason)`；不做符号链接 / 环检测；
- `acquire_at(file_system, directory, name, capability)`：单段条目名获取单个能力；
- `chunks`：`read_all(handler)`、`read_chunks(handler, size=64KiB)`、`write_all(handler, chunks)`。

## 10. 语义契约与质量门

- `tests/filesystem/backend/test_semantics.py` 用同一组断言锁定多目标的共享语义：
  - `target` fixture 参数化 6 个目标：`memory`、`host`、`mounted-memory`、`mounted-host`、
    `policy-memory`、`policy-host`（挂载目标为 `MountTable` 挂在 `/data`；策略目标为全放行
    `PolicyRule('/', READ_WRITE)` + `PolicyRule('/**', READ_WRITE)`）；
  - 15 个用例 × 6 目标：`resolve` 语义、`probe` 四态、`acquire` 错误（含 `.path`）、`stat` 语义、
    文件 IO / seek / 稀疏写 / EOF、`truncate`、位置共享与独立、处理器生命周期、目录 entries 与元数据、
    create / mkdir 错误（含 `.path`）、remove / replace 错误（含 `.path`）、rename 语义、detached 目录、
    unlink 后旧能力存活、sync；
  - 平台标志门控：`posix_semantics`（memory 恒真；host = `os.name != 'nt'`）、`detached_handle`
    （memory 恒真；host = `sys.platform.startswith('linux')`）；
  - 已知差异：rename 目标类型错误（文件↔目录、目录覆盖非空）的 `.path`，Memory 报目标路径、
    Host 报源路径（`os.replace` 仅暴露单一 errno），语义测试对该处只锁异常类型、不锁 path；
- 测试目录镜像源码目录：`tests/filesystem/backend/{host,memory,mount,policy}/` 对应后端子包；
  `tests/filesystem/backend/test_semantics.py` 留在 `backend/` 作为跨后端语义契约；
- Windows 实测：`tests/filesystem/backend/host/test_windows_names.py` 仅在 Windows 运行，在真实
  NTFS `tmp_path` 上验证 NFC/NFD 不归一化、简单成对大写冲突与非成对名称并存（其余平台跳过）；
- 质量门：`uv run ruff check` / `ruff format --check`、`uv run pyright`（strict，`src/` 零
  `# type:` / `# pyright` 遮蔽）、`uv run pytest --cov=infinity_filesystem --cov-fail-under=90`
  （当前 294 passed / 22 skipped（Linux；20 条 Windows 专属实测跳过），覆盖率约 93.7%）、
  pre-commit（含 agent-kit drift check）、GitHub Actions 三平台（ubuntu / windows / macos）。

## 11. 包布局

```
infinity_filesystem                         扁平导出 environment / errors / path + filesystem 命名空间
infinity_filesystem.filesystem              扁平导出 protocol / openfs / walk / chunks + backend / capabilities 命名空间
infinity_filesystem.filesystem.capabilities 全平：各能力类 / 处理器协议 / 记录类型 / 名称语义 / 分类判定
infinity_filesystem.filesystem.backend      公共导入面：扁平导出 Access / HostDirectory / MemoryFileSystem /
                                            MountTable / PolicyFileSystem / PolicyRule + host / memory / mount / policy 子包
filesystem.backend.host                      HostDirectory：_filesystem / _common / _posix / _path
filesystem.backend.memory                    MemoryFileSystem：_filesystem
filesystem.backend.mount                     MountTable：_filesystem / _remap
filesystem.backend.policy                    Access / PolicyRule / PolicyFileSystem：_filesystem
```

规则：

- **包内直接模块的名字扁平导出；子包只作为命名空间暴露，不向父层递归展开**；
- `backend` 是后端的唯一公共导入面（`from infinity_filesystem.filesystem.backend import HostDirectory` 等保持不变）；
- 每个后端占一个子包（`host` / `memory` / `mount` / `policy`），子包 `__init__` 只导出自身公共入口；
  内部组件以 `_` 前缀的私有模块拆分（如 `host/_common.py`、`mount/_remap.py`），属实现布局、不承诺为稳定 API；
- 包根：`StandardPath`、`AnyPath`、`is_valid_posix_path` / `native_to_posix` / `posix_to_native`、
  `host_case_sensitive` / `host_mtime_resolution_ns` / `host_names` / `is_windows`、全部 `InfFs*` 异常；
- `filesystem`：`protocol` 的 `Absent` / `Capability` / `File` / `FileSystem` / `ProbeResult` / `Resolved` /
  `Unknown` / `Unsupported` / `acquire` / `resolve`；`openfs` 的 `FileHandle` / `OpenMode` / `openfs` /
  `validate_open_mode`；`walk` 的 `acquire_at` / `walk`；`chunks` 的 `read_all` / `read_chunks` / `write_all`；
- 不设 `__version__`（避免与 `pyproject.toml` 双真相源）。

## 12. 移除项与迁移

| 移除 | 替代 |
| --- | --- |
| `fuse/` 与示例 | 移出本库；需要时以独立适配器项目消费能力协议 |
| `backend/sqlite.py` | 不再提供；如需持久化后端按能力协议自行实现 |
| `backend/overlay.py` | 不再提供；只读联合视图可用挂载表 + 策略近似（非等价） |
| 旧 `capabilities.py` / `helpers.py` | `capabilities/` 包与 `openfs` / `walk` / `chunks` |
| 旧 `FileSystem` v1 协议（`stat` / `iterdir` / `read_bytes` / `write_bytes` / `mkdir` / `unlink` / `rmdir`） | `resolve` + `probe` + 能力对象 |
| `Cursor` / `Known` / `ProbeResult[Known]` / `@capability` / `FileSystemMixin` / `Support` | 能力自身 `pos`；四态探测；`Capability.__init_subclass__` 注册 |
| 根包扁平导出全部名字 | 命名空间导入规则（见第 11 节） |
| `FileInfo.mode` | `PosixModeReadCapability` / `AclReadCapability` |
| 源码单元 `File` | 不在本库 |

## 13. 边界（不做）与未决问题

**不做**：

- 不是安全沙盒：策略层与挂载只防误用，不阻止直接调用宿主 API；
- 不做 POSIX 完整模拟：无硬链接、xattr、mmap、文件锁、umask；
- 不承诺跨平台统一的权限语义：POSIX mode 与 Windows ACL 是两套能力；
- 不做全局 `open` / `os` 替换，不做隐式宿主回落；
- 不内建事务、快照、事件监听与并发控制（当前定位单线程工具 / 测试替身）。

**未决问题（已知）**：

1. 并发契约：同步原语 / 线程安全承诺尚未定义（当前 Memory 非线程安全、组合层无锁）；
2. 性能基线：大文件、多条目与高频操作的 benchmark 缺失；
3. 错误诊断：异常是否显式保留 errno / 原始异常引用；
4. rename 目标类型错误的 `.path` 在 Memory 与 Host 之间未统一；
5. 非 dirfd 平台（Windows 路径回退）语义弱于 POSIX；macOS 已删目录 fd 的枚举语义未实测；
6. 自定义能力类型经挂载代理（动态子类 + `_RemappingHandler`）的行为未测试；
7. 语义版本与兼容策略：0.3.0 alpha，缺 changelog / 弃用承诺；
8. 宿主名称语义近似：`host_names` 不探测 Windows 按目录大小写敏感标志与卷 `$UpCase` 版本；
   macOS 大小写敏感卷返回 `POSIX_NAMES`，未表达 HFSX/APFS 归一化不敏感（详见 ADR-0006）。

## 14. 后果

**正面**

- 唯一现行基线：旧 ADR 的失效表述（v1 协议、Cursor、@capability、Known 等）不再被误读为现状；
- 能力对象 + 四态探测让组合层（MountTable / PolicyFileSystem）与后端共享同一语义契约；
- 语义测试组把 memory / host / 挂载 / 策略的行为锁定在同一组断言下，跨平台差异显式门控；
- 文档、README、代码 docstring 与实现一致（挂载路径重写、虚拟节点 Unknown、mtime 粒度、生命周期）。

**负面**

- 与 0.2 系列不兼容：旧协议与旧导入路径需要迁移（见第 12 节）；
- 挂载层为错误路径重写引入了动态代理（`type()` 子类 + `__getattr__` 处理器代理），
  `type(cap)` 不再是原始能力类名，内省与调试稍复杂；
- 平台回退路径（Windows）与 POSIX 语义仍有差距，需按模式标志与文档取舍。

## 15. 与既有 ADR 的关系

| ADR | 状态 | 说明 |
| --- | --- | --- |
| ADR-0001 嵌入式通用 VFS 的架构基线 | 已弃用（被 ADR-0005 取代） | 原为草案（待评审）。v1 协议、`OverlayFileSystem`、`GlobPolicy`、`ReadOnlyPolicyFileSystem` 已被能力模型与 `PolicyFileSystem` 取代；路径 / IO 分离、挂载路由、异常族等有效决定在本文重述 |
| ADR-0002 文件句柄与打开模式 | 已弃用（被 ADR-0005 取代） | `OpenMode` / `openfs` 语义保留（见第 9 节）；`Cursor`、句柄 `stat()`、Overlay copy-up、`helpers.py`、`InfFsReadOnlyError` 写拒绝等已不存在或改由能力轴表达 |
| ADR-0003 可选只读 FUSE 适配层 | 已废止（被 ADR-0005 取代） | FUSE 适配器已移出本库；需要时以独立项目消费能力协议 |
| ADR-0004 能力对象模型与命名空间布局 | 已弃用（被 ADR-0005 取代） | 能力对象模型与命名空间布局仍为基线来源；其中 `@capability`、`FileSystemMixin`、`Cursor`、`Known` 等表述已失效；mtime 粒度、挂载错误路径、虚拟节点探测、处理器生命周期与语义契约以本 ADR 为准 |
| ADR-0006 名称语义的跨平台规则 | 已采纳（细化 ADR-0005 §7.1） | 修订 `WINDOWS_NAMES` 的折叠与校验，记录 NTFS/Win32、HFS+/APFS、POSIX 的名称规则与来源；其余仍以 ADR-0005 为基线 |

自本 ADR 起，**所有现行设计以 ADR-0005（及 ADR-0006 对 §7.1 的细化）为准**；后续设计变更应新增 ADR 并同步更新
`docs/adr/README.md` 的状态索引。

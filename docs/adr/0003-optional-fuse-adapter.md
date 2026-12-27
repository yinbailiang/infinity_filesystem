# ADR-0003：可选只读 FUSE 适配层

- 状态：已废止（被 ADR-0005 取代；FUSE 已移出本库，原文保留作历史）
- 日期：2026-12-07
- 决策者：项目维护者
- 影响版本：可选特性，不改变核心 API

## 背景

核心库是嵌入式 VFS，不负责向外部进程暴露命名空间。需要一种**可选**方式让 `ls`、`cat`、`rg` 等原生工具看到同一视图，同时普通安装不引入 FUSE 依赖。

## 决策摘要

| # | 决策 | 理由 |
| --- | --- | --- |
| 1 | 以可选 extra `infinity-filesystem[fuse]` 提供，核心包默认零 FUSE 依赖 | 普通使用不受影响；FUSE 依赖仅在显式安装时引入 |
| 2 | 采用 `mfusepy`（fusepy 的维护分支，支持 libfuse 2/3） | 单文件 ctypes、同步 API、无编译扩展，适合只读适配 |
| 3 | 第一版只读；写回调返回 `EROFS` | 核心尚无 `rename`/`fsync` 等可写所需的完整语义 |
| 4 | 只提供编程入口 `mount_readonly(fs, mountpoint)` | 清单/包解析属于上层策略，FUSE 层只接收已组装好的 `ReadableFileSystem` |
| 5 | inode 用虚拟路径的 63 位 blake2b 哈希，根固定为 1 | 只读视图无 rename，稳定且无需 inode 表 |
| 6 | 元数据合成只读模式（目录 0555、文件 0444），uid/gid 取当前进程 | FUSE 需要 mode/uid/gid/nlink 等字段，VFS 不提供这些宿主语义 |
| 7 | 默认单线程（`nothreads=True`） | `MemoryFileSystem` 明确不保证线程安全 |
| 8 | 手工 JSON 示例放在 `examples/`，不进入包 API | 保持核心与可选模块边界干净 |

## 操作映射

- `getattr` → `stat` 或句柄 `stat()`；
- `readdir` → `iterdir`，补 `.` / `..`；
- `open` → `open(OpenMode.READ)`，非只读标志返回 `EROFS`；
- `read` / `release` → 句柄读写与关闭；
- `access` → 只读检查；`statfs` → 固定合成值；
- 其余改写操作使用 mfusepy 默认的 `EROFS`，`utimens` 显式拒绝。

## 已知限制

- 仅 POSIX（Linux / macOS 等），不包含 Windows；
- 无 `readdir` offset 优化、无属性缓存、每次回调进入 Python；
- 不支持符号链接、xattr、锁、mmap 专用路径；
- 挂载仍需系统 libfuse，容器/CI 需 `/dev/fuse` 与相应权限；
- NixOS 需在启动 Python 前设置 `LD_LIBRARY_PATH`（`fuse3` 默认 output 为 `-bin`，用 `lib.makeLibraryPath [ pkgs.fuse3 ]`），仓库 `flake.nix` devShell 已处理。

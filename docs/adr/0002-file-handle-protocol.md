# ADR-0002：文件句柄与打开模式

- 状态：已被 ADR-0004 吸收（句柄职责并入能力对象与 `Cursor`）
- 日期：2026-12-07
- 决策者：项目维护者
- 影响版本：0.2.0（破坏性）

## 背景

ADR-0001 的 v1 协议只有 `read_bytes` / `write_bytes`：读写被建模成整个文件系统的方法，无法表达流式、定位、追加、打开期间的对象身份，也无法直接复用 Python 标准 IO 生态。

## 决策摘要

| # | 决策 | 理由 |
| --- | --- | --- |
| 1 | 命名空间层保留 `stat` / `iterdir` / `mkdir` / `unlink` / `rmdir`，新增 `open` | 路径查询与变更属于文件系统，字节 IO 属于打开对象 |
| 2 | `open(path, mode)` 返回 `FileHandle`，继承 `io.RawIOBase` | 可直接交给 `BufferedReader` / `TextIOWrapper` / `shutil` 等标准设施 |
| 3 | 打开模式使用 `OpenMode` 位标志 | 避免字符串 mode 解析歧义；组合语义接近 POSIX open 标志 |
| 4 | 句柄提供 `stat()`（fstat 语义） | 描述打开对象，而不是重新按路径解析；路径被遮蔽/删除后仍然有效 |
| 5 | 不做按模式变化的泛型返回类型 | Python 无法从任意 Flag 组合推导返回类型；与标准 IO 一致，使用 `readable()` / `writable()` 能力查询 |
| 6 | `read_bytes` / `write_bytes` 改为 `helpers.py` 中的自由函数 | 整文件读写是便捷操作，基于 `open` 派生，不再是协议必选项 |
| 7 | Policy 在 `open` 时按请求的 READ/WRITE 能力授权一次 | 句柄即能力令牌，后续 IO 不再按路径复查 |
| 8 | Overlay 写打开 lower-only 文件时先 copy-up，纯写截断模式除外 | 追加/读写必须保留原内容；截断模式直接在上层新建空文件 |

## 语义约定

- `OpenMode`：`READ`、`WRITE`、`CREATE`、`TRUNCATE`、`APPEND`、`EXCLUSIVE`，以及组合 `READ_WRITE`、`WRITE_TRUNCATE`、`APPEND_CREATE`；
- `CREATE` / `TRUNCATE` / `APPEND` / `EXCLUSIVE` 是修饰符，必须与 `WRITE` 组合；`EXCLUSIVE` 还需要 `CREATE`；`TRUNCATE` 与 `APPEND` 互斥；
- 非法模式组合抛 `ValueError`；只读挂载写模式抛 `InfFsReadOnlyError`；不支持写的后端抛 `InfFsUnsupportedCapabilityError`；
- 句柄关闭后继续操作抛 `ValueError`；不支持的能力抛 `io.UnsupportedOperation`；
- 同一路径被删除或覆盖后，已打开句柄仍绑定打开时的对象；
- 不提供文本模式；文本编解码由调用方用 `TextIOWrapper` 完成。

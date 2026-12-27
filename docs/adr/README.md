# ADR 索引

| 编号 | 标题 | 状态 |
| --- | --- | --- |
| [0001](0001-embedded-vfs-architecture.md) | 嵌入式通用 VFS 的架构基线 | 已弃用（被 ADR-0005 取代） |
| [0002](0002-file-handle-protocol.md) | 文件句柄与打开模式 | 已弃用（被 ADR-0005 取代） |
| [0003](0003-optional-fuse-adapter.md) | 可选只读 FUSE 适配层 | 已废止（被 ADR-0005 取代） |
| [0004](0004-capability-object-model.md) | 能力对象模型与命名空间布局 | 已弃用（被 ADR-0005 取代） |
| [0005](0005-embedded-vfs-baseline.md) | 嵌入式 VFS 当前设计基线 | **已采纳（当前基线）** |
| [0006](0006-name-semantics-platforms.md) | 名称语义的跨平台规则（Windows / macOS / Linux） | **已采纳（细化 ADR-0005 §7.1）** |

> 现行设计以 ADR-0005 为准，名称语义规则以 ADR-0006 细化 ADR-0005 §7.1。设计变更应新增 ADR，并在上表更新状态。

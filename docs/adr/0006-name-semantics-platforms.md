# ADR-0006：名称语义的跨平台规则（Windows / macOS / Linux）

- 状态：已采纳（细化 ADR-0005 §7.1）
- 日期：2026-12-25
- 相关：ADR-0005 §5.2 / §7.1 / §10 / §15

## 背景

`NameSemantics(fold, validate)` 是组合层（`PolicyFileSystem` 规则匹配、`walk` 等）与宿主后端共享的
名称语义契约：`fold(a) == fold(b)` 当且仅当两个名字指向同一目录项。此前 `WINDOWS_NAMES` 用
`str.casefold()` 表示 Windows 大小写折叠，等于把 Windows 当成“完整 casefold + 归一化无关”；
核对 NTFS/Win32、HFS+/APFS 与 POSIX 的权威资料后确认三者规则互不相同。本 ADR 记录查证结果，
并修订 `WINDOWS_NAMES` 的折叠与校验。

## 查证结论

### 1. Windows / NTFS / Win32

**不做 Unicode 归一化**

- NTFS 与 Win32 文件 API 都不归一化文件名：NFC（`café`，U+00E9）与 NFD（`cafe\u0301`）是
  两个不同目录项；Win32 命名规则不要求也不执行归一化；
- `CompareStringOrdinal` 只做二进制等价比较，大小写不敏感时使用操作系统大写表，不做语言/
  归一化处理；`NormalizeString` / `IsNormalizedString` 需要应用显式调用，系统不替文件 I/O
  调用；
- Unicode 侧：canonical equivalence 只有显式 NFD/NFC 才体现；`CaseFolding.txt` 明确
  “case folding does not preserve normalization formats”，且完整（F）与简单（S）映射不同
  （`ß → ss` 只存在于完整映射）。

**大小写不敏感 = NTFS `$UpCase` 表的逐 UTF-16 码元 1:1 简单大写**

- NTFS 卷根有 `$UpCase` 元数据文件（65536 个 `u16` 项，仅 BMP；代理对不在表内）；大小写不敏感
  查找用它对每个 UTF-16 码元做映射后比较。Linux `ntfs3` 的 `ntfs_cmp_names` 同样按 `u16`
  逐码元并用卷 `$UpCase` 比较，不做归一化；
- ReactOS `sdk/lib/fslib/ntfslib/data.h` 保存的 `UPCASE_TABLE` 标注为 Windows build 26100 的
  `$UpCase`（注释称 CRC64 与 `$UpCase:$Info` 一致）。对该表 65536 项逐项分析（并与
  UnicodeData / DerivedAge / SpecialCasing 对照）得到：
  - 973 项发生映射，幂等；代理区 `D800–DFFF` 恒等；无多字符展开；
  - 等价于 **Unicode 5.1 时代的简单“成对”大小写**：仅当 `ch.upper()`（必要时单字符
    `title()` 回退）能唯一 `lower()` 回 `ch` 时才映射。特殊/兼容字符保持自身：
    `ß`、`ẞ`、`µ`、`ς`、`ı`、`İ`、`ſ`、`K`、`Å`、连字 `ﬁ`、标题体 `ǅ` 等；
    即 `ß ≠ SS`、`µ ≠ μ`、`ς ≠ σ`、`ı ≠ i`、`K ≠ K`、`Å ≠ Å`、`ﬁ ≠ fi`，
    而 `ǆ = Ǆ`（但 `ǅ` 独立）、`μ → Μ`、`ᾀ → ᾈ`、`é → É`；
  - 表冻结在 Unicode 5.1：198 个码点（源或目标在 Unicode 5.2+ 才加入大小写映射，如格鲁吉亚
    `ა/Ა`、切罗基小写、新拉丁/西里尔扩展等）在表中仍恒等；这 198 个码点覆盖 65 个闭区间；
  - 大小写不敏感是卷级属性，但可按目录设置 case-sensitive 标志（Windows 10 build 17107 /
    17692 起，`fsutil file setCaseSensitiveInfo`，WSL 使用；仅本地 NTFS；子目录默认继承、
    可独立设置）。
- Win32 层还有分量级名称整形（属于 Win32 路径解析，不是 NTFS 名称等价）：
  - 文档要求不要以空格/点结尾（底层文件系统可以存，shell 与 UI 不支持）；`\\?\` 前缀关闭
    自动路径展开以保留这类名字。`WINDOWS_NAMES.fold` 保留 `rstrip(' .')` 作为 Win32 路径别名，
    不宣称 NTFS 自身等价；
  - 保留设备名 `CON` / `PRN` / `AUX` / `NUL` / `COM1..9` / `LPT1..9`，以及上标数字
    `COM¹/²/³`、`LPT¹/²/³`（后随扩展名同样保留）；禁止字符 `< > : " / \ | ? *`、NUL 与
    0x01–0x1F 控制字符；
  - 单分量长度上限为 `lpMaximumComponentLength`（NTFS 常见 255 个 **UTF-16 码元**，不是
    UTF-8 字节）；完整路径默认 MAX_PATH 260，扩展长度 `\\?\` 约 32767。

**为什么不使用 casefold / Unicode 归一化**

- Python `str.casefold()` 做完整折叠（`ß=SS`、`ſ=s`、`µ=μ`、`ς=σ`、连字展开），并把
  Kelvin/Angstrom 等兼容字符并入，NTFS 不做这些；用 `casefold()` 会把 NTFS 上可并存的
  名字判成同一资源（策略规则会误授权）。
- Windows 不把 NFC/NFD 视为同一文件；若用 NFD/NFC 折叠会把两个可并存条目误判为同一资源。

### 2. macOS：HFS+ / HFSX / APFS

- **HFS+**（TN1150）：名称以完全分解、规范顺序存储（Mac OS X 10.3+ 用 Unicode 3.2 分解，
  更早为 2.1；U+2000–U+2FFF 与 U+F900–U+FAFF 不分解，Hangul 拆为 Jamo）。大小写不敏感比较
  `FastUnicodeCompare` 按 UTF-16 码元查小写表，并忽略部分格式字符；HFSX 大小写敏感比较不忽略
  字符，但名称仍按分解形式存储，因此 case-sensitive HFSX 依然归一化不敏感。
- **APFS**（Apple File System Reference，2020-06-22）：卷标志分别表达
  `APFS_INCOMPAT_CASE_INSENSITIVE` 与 `APFS_INCOMPAT_NORMALIZATION_INSENSITIVE`；目录项哈希：
  UTF-8 名称 → NFD → UTF-32 → CRC-32C（取反、低 22 位）。名称以 UTF-8 存储，大小写/归一化
  不敏感取决于卷创建选项。
- 因此 `NFD_CASEFOLD_NAMES`（当前 Python NFD + 完整 casefold）是 macOS 常见（APFS 大小写
  不敏感）的近似：忽略 HFS+ 的 Unicode 3.2 冻结、忽略字符表与 APFS 哈希细节。

### 3. Linux / POSIX

- 常规 POSIX 文件系统把名称当字节串（仅排除 `/` 与 NUL），大小写敏感、无归一化；ext4/f2fs
  等可选大小写折叠目录（要求 UTF-8）不是默认。`POSIX_NAMES` 的恒等折叠与 255 字节校验与之对应。

## 决策

1. `WINDOWS_NAMES` 按 NTFS/Win32 默认语义重写：
   - `fold`：`rstrip(' .')` + 逐 BMP 码元简单大写。不归一化、不用 casefold；跳过
     Unicode 5.2+ 的 198 个码点（65 个闭区间，编码在
     `capabilities/names.py` 常量 `_WINDOWS_POST_51_RANGES`）以与 build 26100 的 `$UpCase`
     表一致；实现已对全部 65536 个 BMP 码元与该表逐项核对（0 差异），补充平面恒等；
   - `validate`：单分量（非空、非 `.`/`..`、不含 `/` 与 NUL），禁止 `<>:"\|?*` 与
     0x00–0x1F 控制字符，长度按 UTF-16 码元 ≤255，保留设备名含 `COM¹/²/³`、`LPT¹/²/³`；
     保留名用折叠后的基名（去尾随点/空格与扩展名）匹配。
2. `POSIX_NAMES`、`CASEFOLD_NAMES`、`NFD_CASEFOLD_NAMES` 行为不变；`NFD_CASEFOLD_NAMES`
   仅作为 macOS 大小写不敏感近似，不追求 HFS+/APFS 逐码点精确。
3. `environment.host_names` 仍按平台/实测返回预设，并显式记录已知近似：
   - Windows 不探测按目录大小写敏感标志与卷 `$UpCase` 版本，返回默认 `WINDOWS_NAMES`；
   - macOS 大小写敏感卷当前返回 `POSIX_NAMES`，未表达 HFSX/APFS 的归一化不敏感；
   - 非 macOS 的其它大小写不敏感卷（FAT/exFAT/SMB 等）用 `CASEFOLD_NAMES` 近似，其上表规则
     与完整 casefold 不同。
4. 测试：
   - `tests/filesystem/capabilities/test_names.py` 覆盖 Windows 归一化敏感、简单成对大写、
     特殊字符不完整折叠、Unicode 5.1 冻结、UTF-16 长度与上标保留名；
   - 新增 `tests/filesystem/backend/host/test_windows_names.py`（仅 Windows）在真实 NTFS
     `tmp_path` 上创建互斥/并存名称对，实测验证上述建模；
   - `test_semantics.py` 不再假设 `fold('a.infd') == 'a.infd'`（Windows 键为大写），改为校验
     折叠结果的非空与幂等。
5. 文档同步：ADR-0005 §7.1 / §10 / §13 / §15、README；记忆文件同步更新。

## 来源

- Microsoft Learn：[Naming Files, Paths, and Namespaces](https://learn.microsoft.com/en-us/windows/win32/fileio/naming-a-file)
  （保留名含 `COM¹/²/³`、禁止字符、尾随点/空格）；[Maximum Path Length Limitation](https://learn.microsoft.com/en-us/windows/win32/fileio/maximum-file-path-limitation)
  （组件常见 255、MAX_PATH 260、`\\?\` 32767）；[CompareStringOrdinal](https://learn.microsoft.com/en-us/windows/win32/api/stringapiset/nf-stringapiset-comparestringordinal)
  （binary equality、OS uppercase table）；[Using Unicode Normalization to Represent Strings](https://learn.microsoft.com/en-us/windows/win32/intl/using-unicode-normalization-to-represent-strings)
  （应用需显式调用 `NormalizeString`）；[WSL: Case Sensitivity](https://learn.microsoft.com/en-us/windows/wsl/case-sensitivity)
  （按目录标志、本地 NTFS、版本与继承）。
- Linux `fs/ntfs3/upcase.c`：`upcase_unicode_char` / `ntfs_cmp_names` / `ntfs_names_hash`
  （u16 码元 + 卷 `$UpCase`）。
- ReactOS `sdk/lib/fslib/ntfslib/data.h`：`UPCASE_TABLE`（Windows build 26100 的 `$UpCase`，
  65536 项）。
- Unicode：[UAX #15 Normalization Forms](https://www.unicode.org/reports/tr15/)、
  [CaseFolding.txt](https://www.unicode.org/Public/UCD/latest/ucd/CaseFolding.txt)、
  [UnicodeData.txt](https://www.unicode.org/Public/UCD/latest/ucd/UnicodeData.txt)、
  [SpecialCasing.txt](https://www.unicode.org/Public/UCD/latest/ucd/SpecialCasing.txt)、
  [DerivedAge.txt](https://www.unicode.org/Public/UCD/latest/ucd/DerivedAge.txt)。
- Apple：[TN1150 HFS Plus Volume Format](https://developer.apple.com/library/archive/technotes/tn/tn1150.html)、
  [Apple File System Reference (2020-06-22)](https://developer.apple.com/support/downloads/Apple-File-System-Reference.pdf)。

## 后果与局限

- `WINDOWS_NAMES` 从“完整 casefold”改为“NTFS 简单成对大写”，对 `ß`、`µ`、`ς`、`ı`、`ſ`、
  连字、标题体及后增 Unicode 字符的等价判断与真实 NTFS 对齐；保留名与长度校验更贴近 NTFS/Win32。
- 预设仍是单机可计算的静态模型：无法表达按目录大小写敏感、跨 Windows 版本的卷 `$UpCase`
  表差异、以及 `\\?\` 下保留尾随点/空格的底层条目名；`rstrip(' .')` 是 Win32 路径别名近似。
- 是否新增 `WINDOWS_CASE_SENSITIVE_NAMES` 与 macOS 归一化-only 预设留待后续需求（记录在
  ADR-0005 §13 未决问题）。

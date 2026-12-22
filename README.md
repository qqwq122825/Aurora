# Aurora 0.36.0

基于 LLVM 21 的函数级代码变换工具，支持 Swift、C、C++ 和 Objective-C。默认示例只处理 Swift 的 `PreviewCurve.level(_:)`，不改动系统编译器。

Aurora 是独立实现，兼容 [Hikari 的部分函数标记](https://github.com/HikariObfuscator/Hikari/wiki/Functions-Annotations)（`sub`、`split`、`fla`、`fw` 及对应否定标记），不是 Hikari 的完整移植。

## 在 Mac 上运行

准备完整 Xcode（含 iOS SDK）、LLVM 21、C++17 编译器和 Python 3。默认 LLVM 目录为 `/opt/homebrew/opt/llvm@21`，其他路径请设置 `LLVM_ROOT`。

```sh
./Aurora.command --version
./Aurora.command                     # 编译并运行 Swift 示例
./Aurora.command --boundary         # 小型内联函数、声明标记及调用点验证
./Aurora.command --signatures       # Swift 和 C++ 重载、签名冲突及源码否定标记
./Aurora.command --cmake             # macOS 下的插件构建和单函数静态库测试
./Aurora.command --reductions        # 整数归约与位计数回归
./Aurora.command --simd              # Swift SIMD、C 向量与范围检查
./Aurora.command --sub               # 逐运算选择、乘法、SIMD 与整数边界回归
./Aurora.command --local-split       # 数组、读写别名、循环和写时复制
./Aurora.command --split             # 拆分次数、PHI、单函数和兼容参数回归
./Aurora.command --fw                # 调用点、函数范围与客户端回归
./Aurora.command --clang             # C、C++、Objective-C 回归
./Aurora.command --hikari-methods    # 旧式 Objective-C 标记回归
./Aurora.command --xcode             # Xcode 静态库与独立客户端回归
./Aurora.command --audit SingleFunctionAudit
```

最后一条命令需要 Apple Silicon Mac 和一个尚不存在的输出目录。打开 `SingleFunctionAudit/REPORT.md` 查看静态库、链接后程序和运行结果的对照。直接用 SwiftPM 打开 Package.swift 只会运行原生对照。

## 用 CMake 复现单函数测试

在 macOS 上运行 `./Aurora.command --cmake`。除上述环境外，需要 CMake/CTest 3.22+、Ninja、Python 3.9+，以及同一套 LLVM 21 的共享库、开发文件、opt、clang 和 llvm-ar。命令在临时目录构建，结束后清理，不安装插件，不改工程的全局编译参数。需要保留构建目录或单独重跑时：

```sh
cmake -S Engine -B .build/regression -G Ninja -DCMAKE_BUILD_TYPE=Release \
  -DLLVM_DIR="${LLVM_ROOT:-/opt/homebrew/opt/llvm@21}/lib/cmake/llvm"
cmake --build .build/regression
ctest --test-dir .build/regression -V
```

- `Aurora.Opt`：将同一份 `Integer.ll` 规范化后逐个比较四个定义，要求只有 `series` 发生变化。日志中的 `sub=2` 是运算次数，不是函数个数。两份 IR 分别编译成静态库，用同一 C 客户端检查全部四个函数，各跑 65,536 组输入和 6 组边界值。
- `Aurora.C` 和 `Aurora.CXX`：分别检查 C 内联函数和 C++ 重载选择。客户端各核对 65,536 组计算结果与相邻函数的返回值。
- `Aurora.Reject`：没有标记、同时标记多个定义时都应报错，不能留下输出目录。

这是本机插件和数值正确性测试，不是面向下游工程的安装包，也不衡量反编译难度。

## 复核已有的单函数报告

[四组静态库的实际反编译对照](Docs/StaticReview.md)：只有 Swift 分段样例的控制流程明显更难跟读；从伪代码推断的规则仍通过了全部 65,536 个输入。文中附独立验证客户端和复跑命令。

```sh
./Aurora.command --review SingleFunctionAudit
```

`--audit` 在生成报告时自动做一次检查。`--review` 只读取已有目录并输出 JSON，不运行其中的程序或命令，也不重新编译。静态库成员和链接后程序分别判断；只做静态对照时没有 `executable`。

| classification | 含义 |
|---|---|
| `identical` | 目标区间的指令字节完全一致。 |
| `source-swap` | 所有差异都只是无移位的 ADD、MUL、EOR、AND 或 ORR 互换两个普通源寄存器。 |
| `other` | 长度相同，但至少一处不属于上述交换。 |
| `resized` | 指令数不同，不按位置强行配对，`changed_offsets` 为 null。 |

`changed_offsets` 是相对各自函数入口的字节偏移。例如 `[16]` 表示第 5 条指令不同。分类依据是机器码而非助记符，不判定可读性或功能等价。

### 如何确认改的是指定的重载？

从 0.35.5 起，用 `--signature` 生成的单函数报告会记录 `signature_schema: 1`。离线复核时，`--review` 要求 `Build/Functions.txt` 中的完整签名只指向报告里的原始符号，该符号也只能出现一次。Swift 还要求 `Build/BeforeInline.txt` 满足同一条件。C++ 的早期检查在编译时完成，离线只复核已保存的优化后清单。

复核输出中的 `signature.text` 是显示签名，`signature.files_sha256` 是各清单的摘要。即便只改了旁边一行，摘要和生成时不符也会报错。旧签名报告仍核对优化后的清单，有早期清单时一并核对，不添加新输出字段。旧报告无法检测所有清单变动。按原始名称选择的报告不产生签名清单。

此检查不读取原工程，不调用编译器或执行报告内的命令。它检查报告内部是否一致，无法证明文件来源，也不能防止有人同时替换整套文件和摘要。

### 如何确认只改了一个函数？

从 0.27.0 起，`--audit` 生成第 2 版报告，`--review` 默认复查 `scope`。例如：

```sh
./Aurora.command --audit CheckScope --source Engine/Tests/SingleMarked.cpp \
  --single-marked --run-client Engine/Tests/BoundaryClient.c
./Aurora.command --review CheckScope
```

1. **IR 定义**：从 `Build/Normal.ll` 和 `Build/Result.ll` 重新列出全部定义，并核对是否只改变了指定定义。验证输入、对照和结果文件摘要。这里只比较打印出的函数定义，不涵盖所有模块级元数据或内联副本。
2. **静态库**：核对两份 `.a` 的完整摘要，直接读取单对象归档，逐字节比对其中的对象、原始对象和提取副本。只接受本工具生成的 BSD 单对象格式；不调用归档工具，不执行报告内的代码。
3. **非目标函数**：生成时通过 `otool` 与 `llvm-objdump` 交叉核对节边界。复核时用保存的符号表和文件偏移，从对象和已链接程序重新计算可定位符号的指令摘要。新报告对整个模块查找同名文本符号，不再只抽取 Swift 示例中的一组函数。

`scope.layers.archive` 和 `scope.layers.executable` 分开统计。后者仅在实际运行过客户端时提供。

|字段|含义|
|---|---|
|`compared` / `unchanged`|两边可定位的非目标符号数 / 其中指令字节相同的数量。|
|`displacement_only`|仅限链接后程序：所有差异处都是同类型的 ARM64 B 或 BL，相对位移变化但仍指向同名且地址唯一的已跟踪函数入口。记录函数内偏移、两边的指令地址和有符号位移。|
|`other_changes`|其他字节变化，包括长度变化、无法解析或目标不一致的跳转。不自动归因为另一函数被处理。|
|`missing_plain` / `missing_only`|在对应构建中没有定位到的候选符号。没有计入相同数量。|

### 只接受非目标函数字节完全一致的静态库

```sh
./Aurora.command --audit PeerAudit --strict-peers
./Aurora.command --review PeerAudit --strict-peers
```

`--strict-peers` 从两份静态库中读取对象，独立解析 Mach-O 符号表，要求所有 IR 定义都能唯一定位，并逐字节比较每个非目标定义的文本区间。发现缺失、别名、未跟踪的文本符号或字节差异，审计立即失败，不编译或运行客户端，也不发布目录。默认模式仍允许报告无法定位的符号。可运行 `python3 Engine/verify-peers.py` 检查两种行为。

- 新建严格报告会保存这项要求，普通 `--review` 也会重查。对已有第 2 版报告追加该开关只做只读检查，不重写原报告。通过时输出 `peer_check.verified`，表示核对的非目标定义数，不含目标本身。旧版缺少完整证据时需重建。
- 多文件库的 `--review --strict-peers` 采用已有的 `--scope` 检查；计数只含选中成员的非目标定义，其他成员按完整对象核对。
- 这是静态库文本区间检查，可能含填充；不承诺链接后地址相同，也不证明语义等价。目标机器码是否变化仍看 `comparison.archive.target_equal`。
- 若请求未产生变化，构建报 `unchanged function`；LLVM 函数校验失败则报 `invalid function after processing`。两者都不会发布结果。

### 链接后其他函数也有差异，如何核对？

```sh
./Aurora.command --review SingleFunctionAudit --relocations
```

只适用于包含客户端的第 2 版单函数报告。默认复核结果不变。额外的 `relocations` 按函数列出链接后有差异的非目标符号（`changed_peers`）；缺失的符号仍见 `scope`，不计为相同。

- `covered`：两份归档里的该函数字节相同，四个区间等长。每处不同的指令在两边对象的相同函数偏移上均有匹配的 ARM64 外部重定位，类型、引用名、加数一致，并且两份链接结果在立即数字段之外的位都与归档相同。检查 B/BL、ADRP、部分 ADD 和访存指令，明细含相对字节偏移、对象地址和链接后地址。
- `unresolved`：任一位置无法对应就保留整个函数，列出原因。链接器改写指令、符号区间有填充等也可能导致无法对应。

位置吻合不证明最终地址、被调用实体或语义相同，不从 `other_changes` 中删去任何差异。核对不加载或运行报告中的程序。可在默认示例上运行 `python3 Engine/verify-relocations.py SingleFunctionAudit` 检验解析和只读行为。

**旧报告**：第 1 版默认保留原输出。若具备文件偏移和完整文件，可用 `./Aurora.command --review 旧报告目录 --scope` 追加范围检查。旧版缺少整库摘要，只验证实际成员（`member-only`），覆盖范围也以当时记录的候选符号为准。只有指令序列的旧报告（`legacy-sequence`）不支持追加检查。

内部一致性不是来源认证。此检查不验证代码签名、所有重定位、语义等价或人工阅读难度。请保留完整报告目录，不要只保留 `summary.json`。

### 同一份输入重建两次，怎样核对静态库？

在 Apple Silicon Mac 上运行 `python3 Engine/verify-archives.py`。它在两个不同目录分别执行 `--audit` 和 `--export`，比较两次构建中相同配置的完整文件：Plain 对 Plain、Only 对 Only，另有 XCFramework 内 macOS、iOS 模拟器和 iOS 设备各一份静态库。五份都逐字节一致才通过。它不会要求 Plain 和 Only 彼此相同。

从 0.35.9 起，这两个入口使用 Apple `libtool -static -D`，避免将打包时间和本地用户信息写入归档头。对比时要固定 SDK、编译器、源码、配置及输入对象。不要用新版整库摘要直接判定旧版机器码是否变化：旧库的时间戳可能不同，应比较提取的成员。本测试不要求 ZIP、报告路径、客户端可执行文件或整个 XCFramework 目录可重复，也不衡量阅读难度。

## 核对自己的单个函数

`--audit` 不带其他参数时仍运行内置 Swift 示例。指定 `--source` 和一个选择器（`--only`、`--signature` 或 `--single-marked`）后，工具只编译所选源码、比较两份静态库；除非明确给出 `--run-client`，不会运行自定义模块或客户端。输出目录必须尚不存在。

```sh
# 同一份优化后 IR，单独拆分 level。检查静态库，不运行客户端。
./Aurora.command --audit LevelAudit --source Engine/Tests/Partition.c \
  --only level --passes split --split-num 2

# 同一客户程序分别链接两份静态库，实际运行并逐字节比较标准输出。
./Aurora.command --audit LevelRun --source Engine/Tests/Partition.c \
  --only level --passes split --split-num 2 --run-client Engine/Tests/PartitionClient.c

# Swift 需要模块名；本例使用完整 IR 名称。客户端须放在模块目录之外。
./Aurora.command --audit SwiftAudit --source Engine/Tests/Metrics.swift --module Palette \
  --only '$s7Palette8fitWidthys5Int32VAD_ADtF' --passes split --split-num 3 \
  --run-client Engine/Tests/NumericClient.swift
```

只使用可信源码和客户端。运行环境为本机 macOS ARM64，**不在沙箱里运行**。`--run-client` 需要独立的测试源码，不接受预编译程序。自行编写的客户端应在结果不符时返回非零，不要向标准输出打印时间、随机数或地址。

打开 `REPORT.md` 查看结论，或读取 `summary.json`。先看 `changed` 是否只有所选函数，再看 `comparison.archive.target_equal`：为 true 表示提取的目标符号指令字节相同，即使 IR 变化也不能算机器码变化。`runtime=not-run` 不是运行验证通过。命令、IR、原始静态库、提取的归档成员和反汇编都保留在输出目录中。指令统计以 Mach-O 的 __text 区段末地址为上限，不包含相邻的链接器桩。报告包含本机路径与客户端输出，分享前请检查内容。

可用 `python3 Engine/verify-audit.py` 复查 C、Swift、C++、Objective-C 和失败路径。

## Xcode 工程

打开 [AuroraSample.xcodeproj](Xcode/AuroraSample.xcodeproj)，选择 AuroraSample 静态库目标。
Debug 使用 Apple Clang；Release 只让 `Curve.c` 走 Aurora，默认只处理 `marked_curve`。
修改 [Aurora.xcconfig](Xcode/Aurora.xcconfig) 即可切换。其他文件使用 Xcode 的默认编译规则。
从 0.35.7 起，Xcode 的批量模式（annotations、rules）与非空 AURORA_FUNCTION 冲突时会停止构建，不再忽略函数名。只处理指定函数请使用 only 或 signature。
不安装插件、不改系统工具链。参见[接入说明和限制](Xcode/README.md)。

要保留所选函数自己的标记，请直接选择同工程的 **AuroraMarked** 目标。它使用 [AuroraMarked.xcconfig](Xcode/AuroraMarked.xcconfig)，Release 默认只处理 Products.c 的 weighted，设置 AURORA_FUNCTION=update 可改选另一个函数。

~~~sh
xcodebuild -project Xcode/AuroraSample.xcodeproj -target AuroraMarked -configuration Release -sdk macosx ARCHS="$(uname -m)" build
~~~

## 只选一个函数

### 只有一个函数应该生效，但不想手写符号名

使用 **`--single-marked`**。它只接受一个有效的源码标记目标。若以后有人给第二个函数加了标记，构建会失败，不会自动扩大范围。旧的无选择参数模式仍可处理多个函数。

```sh
./Engine/clang-module macosx OneOverload Engine/Tests/SingleMarked.cpp --single-marked --ir
./Aurora.command --audit OneAudit --source Engine/Tests/SingleMarked.cpp \
  --single-marked --run-client Engine/Tests/BoundaryClient.c
./Aurora.command --review OneAudit
```

[示例](Engine/Tests/SingleMarked.cpp)里两个 C++ 重载都有 `sub`，但一元版本同时有 `nosub`，所以只选二元版本。检查日志中的 `selection=single-marked profile=markers source=only`，以及报告里的 `single_marked`、`symbol` 和 `changed`。要验证拒绝路径，把第一条命令换成新目录和 [Partition.c](Engine/Tests/Partition.c)：`level` 和 `scaled` 都有效，必须明确指定其中一个。

- 以当前翻译单元发出的 LLVM 定义为单位，不是数注解条数。先扣除否定标记，再计数。不会根据哪个函数更容易处理来打破平局。
- Clang 在优化前后分别检查候选数量、定义身份和标记设置；目标消失、被替换、设置发生变化都会停止。默认不改内联策略；如需保留本文件内的直接调用，可另加 `--keep-boundary`。已被内联到别处的副本不在选择范围内。
- 已有 IR 可用 `./Engine/aurora Input.ll Result.ll --single-marked`，只检查收到的这份 IR，无法追溯编译前状态。Xcode 使用 `AURORA_MODE=single-marked`，清空 `AURORA_FUNCTION`，关闭 `AURORA_FROM_MARKERS`。
- 支持 C、C++、Objective-C 和 Objective-C++。旧式方法仍需 `--hikari-methods` 清单；对照报告要求这种情况下目标是 Objective-C 方法。此模式不接受其他选择器、手动步骤或参数覆盖，不生成包装函数。Swift 仍用 `--only` 或 `--signature`。

### 一组源文件合起来只允许一个目标

`clang-module` 和 Xcode 文件规则分别检查每个翻译单元。要让多个文件共享一个名额，请一次列出所有源文件：

```sh
./Aurora.command --library macosx MeterBuild --single-marked \
  Engine/Tests/LibraryPeer.c Engine/Tests/SingleMarked.cpp
./Aurora.command --review MeterBuild --scope
cat MeterBuild/summary.json
xcrun ar t MeterBuild/Only/libAurora.a
python3 Engine/verify-library.py
```

示例中 C 文件的 `nosub` 抵消了同一函数上的 `sub`。唯一目标是 C++ 的 `Meter::weighted(unsigned, unsigned)`。再加入 `Engine/Tests/Pair.cpp` 就有两个目标，构建失败。只统计本次显式列出的文件，不扫描整个 Xcode 工程或其他库。

- 产物是 `Plain/libAurora.a` 和 `Only/libAurora.a`，应用只链接其中一份。两份库来自同一次前端编译；先逐文件检查优化前后标记，汇总后再处理唯一目标。没有目标、多个目标、设置无效、外部定义重名（含弱定义）或目标对象字节没变时都不发布。需要使用一个未占用的输出目录。
- 两份 `Selected.ll` 用于对照选中文件，要求定义集合一致、只有目标函数的 IR 函数体变化。其余文件各编译一次并复用对象，归档后逐项读回比对。成员按输入顺序编号，允许不同目录下的同名文件。`summary.json` 包含路径、成员名、对象与静态库 SHA-256。可直接将整个目录交给 `--review`。对象不同不代表代码明显更难读。

**只读复核静态库（0.33.0）**：`./Aurora.command --review MeterBuild` 不需要原始源码，也不执行库或报告里的命令。它从 `Plain/` 和 `Only/` 直接读取两份归档，核对成员顺序、归档和成员 SHA-256、唯一变化的成员以及 `Selected.ll` 的函数范围。新库报告另存两份 IR 的完整摘要（`full-digest`）；旧库只核对定义差异（`definitions-only`）。这些校验基于现有清单，不是来源认证。

- `target_equal` 比较目标符号范围内的字节；`scope.unchanged_members` 是未变化的其他成员数，`scope.unchanged_neighbors` 是目标成员内其余字节相同的函数数。默认列出 `scope.other_changes`；加 `--scope` 时只要有相邻函数字节不同，就以状态 2 退出。
- 只支持这套工具生成的 ARM64 Mach-O 单架构对象。按 `__TEXT,__text` 中相邻符号的起点切分，末尾可能包含对齐字节。符号缺失、别名重叠、出现无法归属的代码符号时拒绝复核。不会用反汇编文本替代真实字节。这里只比较归档中的代码，不判断重定位、链接后布局或运行结果（`runtime=not-run`）。
- 使用 LLVM 21、`-O2`、C17/C++17，支持 `macosx`、`iphonesimulator` 和 `iphoneos`。`--objc-arc` 只对 `.m`、`.mm` 生效。默认不转换外部函数调用；旧式标记需要显式声明清单。暂不读取工程设置，不支持 LTO、Swift 或手动指定变换。不会自动执行客户端。

### 多个文件都有标记，但只想选其中一个

在 `--library` 命令里用 **`--only` 或 `--signature` 配合 `--from-markers`**，代替 `--single-marked`。这样其他函数可以保留有效标记，构建只读取选中定义的设置。比如下面两个 C++ 文件都有有效标记：

```sh
./Aurora.command --library macosx MeterOne \
  --signature 'Meter::weighted(unsigned int, unsigned int)' --from-markers \
  Engine/Tests/Pair.cpp Engine/Tests/SingleMarked.cpp

./Aurora.command --library macosx MeterRaw \
  --only _ZN5Meter8weightedEjj --from-markers \
  Engine/Tests/SingleMarked.cpp Engine/Tests/Pair.cpp
```

这两次选择同一个二元重载。输入顺序不同，归档成员编号可以不同，按 `source` 对应的对象摘要应相同。查看 `summary.json` 的 `selection`（输入方式和原文）、`target`（实际符号）、`selected`（归档成员）和各成员的 `changed`。生产应用只链接一份 `Only/libAurora.a`。

**如何离线核对多文件库中的重载（0.35.6）**

```sh
./Aurora.command --review MeterOne --scope
cat MeterOne/Signatures.json
```

使用 `--library --signature` 时，插件在原有的两次查找中分别记录每个翻译单元里能显示完整签名的函数定义，包含未选中和被禁用的重载。无需第二次编译源码。每个成员在 `Signatures.json` 中都有 `early` 和 `optimized` 两份清单；只有 C 函数时可以为空。每行是原始符号和完整签名。清单可能含内部名称，应用链接只需要静态库，不要把清单当成运行资源。

新版签名库使用 `library_schema: 2`。普通复核和严格复核都校验清单摘要、归档成员顺序、每个对照对象的摘要，以及两次查找是否在整个库中各有且仅有一个匹配项，且均对应报告中的同一成员和原始符号。成功时 `signature.status` 为 `verified`，`signature.labels` 为两阶段记录的签名总数，不是选中数量。复核不执行库或调用编译器，不证明来源真实性。

**兼容性**：旧签名库没有保存两阶段清单，普通复核会标为 `unverified-legacy`，仍检查对象和 IR；`--scope` 返回 2，需要重新构建。设置了 `AURORA_PLUGIN` 时请重建旧插件，否则新版签名库会拒绝缺失的记录。按原始名称和单一标记构建的库不新增清单。

也可以用 C 函数名或完整 Objective-C 方法名。保留函数本地参数和否定标记，不向整个库强制应用步骤：

```sh
./Aurora.command --library macosx ProductOne \
  --only weighted --from-markers Engine/Tests/Products.c Engine/Tests/Pair.cpp

./Aurora.command --library macosx MethodOne --objc-arc \
  --only '+[ActiveMeter value:]' --from-markers --hikari-methods sub,nosub \
  Engine/Tests/MeterFixed.mm Engine/Tests/SingleMarked.cpp Engine/Tests/MeterActive.m
```

- 按编译器发出的定义匹配，不计入只声明、不定义的文件。优化前后分别检查身份和标记；匹配不到、同名定义不唯一、匹配项未标记或已禁用都不发布。不会改选其他函数。可用 `Engine/clang-module macosx Scan 文件名 --explain` 查询 C++ 的完整 `signature=`。
- `--only` 不会自动改为签名匹配。旧式方法仍需显式列出保留名称，实例方法可写成 `--only='-[Class method:]'`。不接受手动覆盖变换、包装函数或同时指定两个选择器。
- 如果希望任何人再增加一个有效目标就让构建失败，请继续用 `--single-marked`。两种模式都要求最终只有一个目标对象改变；只改了 IR 而对象字节相同时也不发布。

### 多个文件共用一份 Hikari 旧式标记清单

[MeterActive.m](Engine/Tests/MeterActive.m) 和 [MeterFixed.mm](Engine/Tests/MeterFixed.mm) 使用同一个 [声明头](Engine/Tests/MeterFlags.h)，无需在原项目中加入 Aurora 宏：

```sh
./Aurora.command --library macosx MeterLegacy --single-marked --objc-arc \
  --hikari-methods sub,nosub \
  Engine/Tests/MeterActive.m Engine/Tests/MeterFixed.mm
cat MeterLegacy/summary.json
```

- `sub` 共出现两次，`nosub` 在第二个文件抵消该方法的 `sub`。只有 `+[ActiveMeter value:]` 生效。清单声明哪些名字是编译标记，不会把步骤自动应用到每个文件。未列出的 `hikari_other()` 仍需正常链接。
- 每个保留名称都必须在本次列出的 **全部 .m / .mm 文件合计** 中至少有一次明确的标记调用。允许单个文件只使用部分名称或只包含声明。`summary.json` 中的 `hikari_methods` 记录归一化前的调用次数，`members` 逐个文件列出次数，不能把调用数当成目标数。单文件 `clang-module` 和 `--audit` 仍要求每项在当前文件中出现。
- 只接受方法体顶层的直接空参数调用。允许跨行、空白、行注释和块注释，保留原文件名、行号和相对包含路径。不接受宏拼接、反斜杠续行、括号内预处理指令和取地址。C/C++ 文件不做方法替换。若归档成员仍定义或引用保留的 C 外部符号或相应的全局无参 C++ 函数，停止发布。工具无法识别未列入构建的外部实现，请勿保留真实业务函数名。
- 用 `python3 Engine/verify-library.py` 对照原始代码和两版静态库，核对 `__LINE__`、`__FILE__`、普通调用数量、选择范围以及拒绝路径。

### 已有标记，只想按其中一个函数的设置编译

使用 `--from-markers` 配合 `--only`（C++ 重载也可用 `--signature`）。这是 Aurora 的选择选项，沿用 [Hikari 函数标记](https://github.com/HikariObfuscator/Hikari/wiki/Functions-Annotations)中已支持的步骤，不需要删除同一文件内其他函数的标记。

```sh
./Engine/clang-module macosx OneProfile Engine/Tests/Partition.c --only level --from-markers --ir
./Aurora.command --audit ProfileCheck --source Engine/Tests/Partition.c \
  --only level --from-markers --run-client Engine/Tests/PartitionClient.c
./Aurora.command --review ProfileCheck
```

在 [Partition.c](Engine/Tests/Partition.c) 里，`level` 和 `scaled` 都有标记。这里仅处理 `level`，读取它自己的 `split` 和 `split_num=3`，不额外启用整数替换或平坦化。日志必须出现 `profile=markers source=only`。处理已有 Clang IR 时可用 `./Engine/aurora Input.ll Result.ll --from-markers --only level`。

| 选择方式 | 步骤来自哪里 | 其他有标记的函数 |
|---|---|---|
| `--single-marked` | 唯一有效定义的源码标记与局部参数 | 有第二个有效定义即失败 |
| 只写 `--only` | 既有默认值或显式选项，仍检查否定标记 | 不选 |
| `--only` 加 `--from-markers` | 所选定义自己的有效标记及局部参数 | 不选 |
| `clang-module` 不指定目标 | 按各函数的标记自动选择 | 可能同时选中 |

否定标记优先。没有有效标记、参数无对应步骤、需要新增包装函数（`fw` 或 `wrap`），或与手动步骤、参数覆盖混用时均拒绝，不会退回默认组合。支持 C、C++、Objective-C 和 Objective-C++ 的 Clang 标记；不从 Swift 源码推断标记。直接调用可结合 `--keep-boundary`；旧式 Objective-C 伪调用需另加 `--hikari-methods` 声明保留名称。

### 目标函数被编译器内联了怎么办？

[Boundary.c](Engine/Tests/Boundary.c) 的 display 使用两个小函数。普通优化后，weighted 和 bias 都消失了。如果希望只保留 weighted 的调用，又不想给整个文件关闭优化，可以使用 **--keep-boundary**。它是 Aurora 扩展，默认关闭。

~~~sh
# 优化前可见的定义、直接调用数和 C++ 签名。再用 --explain 查询优化后的版本。
./Engine/clang-module macosx Early Engine/Tests/Boundary.c --before-inline
./Engine/clang-module macosx Late Engine/Tests/Boundary.c --explain

# 只保留 weighted 的调用边界，其他函数仍按 -O2 优化
./Engine/clang-module macosx Kept Engine/Tests/Boundary.c --keep-boundary \
  --only weighted -enable-subobf --ir

# 也可从一个 Hikari 风格的声明标记选择函数
./Engine/clang-module macosx Marked Engine/Tests/BoundaryMarked.c --keep-boundary --ir

# 指定 C++ 重载，检查对照组和变换组是否都还存在直接调用
./Aurora.command --audit BoundaryAudit --source Engine/Tests/Boundary.cpp \
  --signature 'Meter::weighted(unsigned int, unsigned int)' --keep-boundary \
  --passes sub --run-client Engine/Tests/BoundaryClient.c
~~~

在 clang-module 中使用 **--only**、**--signature** 或恰好一个有效的源码标记目标。保留边界要求同一翻译单元内有来自其他函数的直接调用。遇到强制内联、多个自动目标、优化后调用全部消失或标记冲突，构建会失败。它不恢复已经被删掉的 IR，不适用于 Swift、跨文件调用、仅通过指针调用的函数或已有 IR 文件。

对照模式让两个版本从相同的保留边界 IR 开始。检查报告里的 direct_calls（优化后直接调用位置数）及链接后 incoming.bl / incoming.b（指向入口的指令地址）。静态位置数不是实际运行次数。禁止内联可能改变调用者和性能；不能把这部分影响归因于后续的单函数变换。

### 按完整签名选择 Swift 或 C++ 重载

先用 **--explain** 查看优化后保留下来的函数，复制行尾 **signature=** 后的完整文本。Swift 样例有三个同名重载；下面只选 UInt64 版本。C++ 例子则只选 unsigned int 版本。

~~~sh
./Engine/swift-module macosx Meter SwiftScan Engine/Tests/Overloads.swift --explain
./Engine/swift-module macosx Meter SwiftOne Engine/Tests/Overloads.swift \
  -enable-subobf -sub_ops=mul --signature 'Meter.scale(_: Swift.UInt64, by: Swift.UInt64) -> Swift.UInt64'

./Engine/clang-module macosx CppScan Engine/Tests/Overloads.cpp --explain
./Engine/clang-module macosx CppOne Engine/Tests/Overloads.cpp --ir \
  --signature 'Meter::scale(unsigned int, unsigned int)' -enable-subobf -sub_ops=mul

./Aurora.command --audit CppAudit --source Engine/Tests/Overloads.cpp \
  --signature 'Meter::scale(unsigned int, unsigned int)' --passes sub --sub-ops mul \
  --run-client Engine/Tests/OverloadClient.cpp
~~~

签名匹配是 Aurora 的扩展，与 **--only** 二选一。它比较整个字符串，包括空格、类型、参数标签和模块名，不按前缀或通配符匹配。同名签名可能对应多个 ABI 入口；此时不自动选择第一个，请按下节改用原始符号。只统计当前模块内的定义，不会隐式选择其他模块、调用者或内联代码。签名显示依赖构建主机的工具链，跨版本请重新查询。

从 0.34.0 起，单文件 C++ 的 `--signature` 在优化前和优化后都必须唯一，并且仍是同一个 LLVM 定义。两个入口显示为相同签名时，即使其中之一随后被内联，也不能自动选中剩下的那个。可用 `--before-inline` 和 `--explain` 对比两个阶段，或运行 `./Aurora.command --signatures` 复现[冲突样例](Engine/Tests/Ambiguous.cpp)。直接编译时日志须含 `signatureChecked=1`；使用缓存插件时请先重新构建。此检查本身不改变内联策略。

上述规则也适用于 Xcode 的 signature 模式和 C++ 源码的 `--audit`。直接传入的 LLVM IR 只检查当前文件，不追溯优化前的签名。已有的多文件 `--library` 继续使用跨文件检查。

**Swift 签名检查（0.35.4）**：给 Swift 源码指定 `--signature` 时，驱动额外编译一份关闭 SIL 性能优化、未经 LLVM 优化的 IR。早期清单和正常优化后的清单中，完整签名都必须唯一且对应同一个原始符号。找不到、重名或符号改变时不发布产物。正常编译仍使用 `-O`。单独的原始符号选择不走这条路径。

~~~sh
./Engine/swift-module macosx Twins SwiftEarly Engine/Tests/Ambiguous.swift --before-inline
./Engine/swift-module macosx Twins SwiftLate Engine/Tests/Ambiguous.swift --explain
~~~

[冲突样例](Engine/Tests/Ambiguous.swift) 中的两个 ABI 名称在早期清单都显示为 `Twins.left(Swift.UInt32) -> Swift.UInt32`，优化后只剩一个，仍然拒绝按签名猜选。第一条查询只写入 `Scene.ll` 和 `Functions.txt`。签名构建、Swift 源码审计和 XCFramework 各平台共用检查；签名构建目录中的 `BeforeInline.txt` 保存早期清单。

这是两次编译的原始符号对照，不是对任意源码声明的追踪；请保持输入稳定。早期 IR 仍可能缺少已被前端删除的定义。若 Swift 工具链不支持 `-emit-irgen` 或 `-disable-sil-perf-optzns`，早期查询和按签名构建会失败，不静默跳过检查。

C++ 查询只生成 Module.ll 和 Functions.txt，不生成目标文件。签名对照在 Build/Functions.txt 中保留选择依据，在 summary.json 中分别记录 signature、symbol 和 changed。源码否定标记仍然有效。Xcode 的 C++ 接入见[签名模式](Xcode/README.md)。

### 按原始名称选择

Swift 先用 `--explain` 列出支持的符号，再用 `--only` 指定完整 IR 名称。用单引号避免 shell 展开 `$`。

```sh
./Engine/swift-module macosx AuroraScene Scan Sources/AuroraScene --explain
./Engine/swift-module macosx AuroraScene Built Sources/AuroraScene --only '$s11AuroraScene12PreviewCurveV5levelys5UInt8Vs6UInt16VF'
```

C 示例：

```sh
./Engine/clang-module macosx CurveObject Engine/Tests/Curve.c --only marked_curve --ir
```

`--only` 不做模糊匹配，也不会把选择扩展到其他重载、内联副本或特化版本。目标不存在、不受支持或没有有效变换时，构建会失败。变换可能增加体积和运行时间；不要用它存放密钥或代替权限校验。

## 在一个函数里只选择部分整数运算

`sub` 现在也支持普通整数乘法，包括定长向量。下面只处理 [weighted](Engine/Tests/Products.c) 的乘法，跳过同一函数的加法和异或，不改其他原函数：

```sh
./Engine/clang-module macosx OneProduct Engine/Tests/Products.c --ir \
  --only weighted -enable-subobf -sub_ops=mul
./Aurora.command --audit ProductCheck --source Engine/Tests/Products.c \
  --only weighted --passes sub --sub-ops mul --run-client Engine/Tests/ProductClient.c
```

`sub_ops` 是 Aurora 的扩展。可选 `add`、`sub`、`mul`、`and`、`or`、`xor`，多个名字用 `+` 连接。未指定时处理这六类中符合条件的原始操作。只设置过滤器不会单独启用 `sub`，也不会关闭其他步骤；若仅需整数替换，请像上例一样明确指定步骤。显式过滤器没有匹配项时整次构建失败。

[规则](Engine/Tests/Products.rules)可按函数分别写 `sub,sub_ops=mul+xor weighted`。源码自动选择可同时标记 `AURORA_FUNCTION(sub)` 和 `AURORA_FUNCTION(sub_ops=mul+xor)`。只在普通定宽整数的回绕语义下处理乘法，不改写带 `nsw`、`nuw` 的运算、浮点乘法或溢出检测内建函数。后端可能将等价运算合并，判断最终差异请查看静态对照。

## 使用 Hikari 风格的步骤开关

Aurora 的驱动识别 [Hikari 用法文档](https://github.com/HikariObfuscator/Hikari/wiki/Usage)中的四个开关，既可直接写，也可在每个开关前加 `-mllvm`。这些选项由 Aurora 解析，不转交给系统 LLVM。与原版全局开关不同，这里必须给出**一个明确的目标**：

| 开关 | Aurora 步骤 | 选择方式 |
|---|---|---|
| `-enable-subobf` | sub | `--only` |
| `-enable-splitobf` | split | `--only` |
| `-enable-cffobf` | fla | `--only` |
| `-enable-funcwra` | fw | `--caller` |

前三项也可用完整签名代替 `--only`。前三项可以组合，替代 `--only` 的默认步骤，不与 `AURORA_PASSES` 混用。最后一项需单独使用。未选择目标、重复开关、未知的 `-mllvm` 参数及全局启用请求都会被拒绝。

```sh
./Engine/clang-module macosx OneLevel Engine/Tests/Partition.c --ir --only level \
  -mllvm -enable-splitobf -mllvm -split_num=2
./Engine/aurora Engine/Tests/Integer.ll Loop.ll -enable-splitobf -split_num=2 --only series
```

`split_num` 表示原基本块最多切几次，不是递归次数。可选 1 到 10，默认 1。循环示例的 `series` 有三个原始基本块，第二条命令使它变成五个，两个 PHI 的循环入边指向新的尾块。短块按可用指令数减少切点。仅改分块可能被后端合并，不能从 IR 块数推断机器码一定不同。

不同函数可在[规则文件](Engine/Tests/Partition.rules)中分别写 `split,split_num=3 level`、`split,split_num=1 scaled`；也可使用[源码标记](Engine/Tests/Partition.c)。局部参数不隐式启用 split，显式选择仍遵守 `nosplit`。

## 只拆分一个含读写的函数

处理缓冲区时，不一定有可以安全替换的整数运算。例如 [shifted](Engine/Tests/LocalBuffers.c) 读取有符号整数后加 3，编译器给加法附加了不可溢出的约束。现在可以单独用 **split** 处理它，不改算术。先用 **--explain** 查看每个定义的 passes：

~~~sh
./Engine/clang-module macosx Candidates Engine/Tests/LocalBuffers.c --explain
./Engine/clang-module macosx Shifted Engine/Tests/LocalBuffers.c --only shifted --ir
./Aurora.command --audit LocalCheck --source Engine/Tests/LocalBuffers.c \
  --only mixPair --passes sub,split --split-num 3 --run-client Engine/Tests/LocalBufferClient.c

./Engine/swift-module macosx FrameBuffer Checked Engine/Tests/BufferOps.swift \
  -enable-splitobf -split_num=2 --signature 'FrameBuffer.update(_: inout Swift.UInt16, by: Swift.UInt16) -> Swift.UInt16'
~~~

对有普通数值访存的局部函数，**--only** 和 **--signature** 保留原有 sub 默认值；如果没有合法替换运算且有可拆分位置，默认只用 split。显式指定步骤时不自动改选，也不忽略 nosplit 或 nosub。[Swift 规则](Engine/Tests/FrameSplit.rules)演示逐函数设置。局部模式不支持平坦化或包装，原子、volatile、间接调用和异常处理仍会被拒绝。

**partition=ok** 表示校验时将新增的单一前驱直连块合并后，原有指令、操作数和 PHI 入边与拆分前一致。拆分不会移动栈分配或将条件分支重复执行。只拆分 IR 时，后端可能生成完全相同的机器码。

## 只包装一个调用者的调用点

要使用 [FunctionWrapper](https://github.com/HikariObfuscator/Hikari/wiki/FunctionWrapper) 风格的调用点包装，用 `--caller project` 或一行规则 `fw project`。如果连内部辅助函数也不能新增，请改用 `--only`：

```sh
./Engine/clang-module macosx ForwardObject Engine/Tests/Forward.c --ir \
  --caller project -fw_times=2 -fw_prob=100
```

[示例](Engine/Tests/Forward.c) 的 `project` 调用两次 `adjust` 和一次 `tone`。这条规则只改写 `project` 的函数体，每处增加两个内部转发函数。检查 `ForwardObject/Module.ll` 和 `Aurora.log`：应出现 `fwSites=3/3 fwTimes=2`，其他调用者仍直接调用原函数。也可以省略规则，按源码 `AURORA_FUNCTION(fw)` 或 `annotate("fw")` 选择。

只支持模块内已定义、直接调用的数值叶函数，不包装外部 API、间接调用或递归调用。名字和调用关系仍然可见，包装会增加体积，不能据此推断可读性大幅下降。优化后调用可能已被内联，先用 `Engine/aurora --explain INPUT.ll` 检查可用调用点。

### 同一个文件里的不同设置

[规则文件](Engine/Tests/ForwardProfiles.rules)可以给每个调用者单独设置参数。以下是 Aurora 对逐函数选择的扩展，参数写在函数名前，逗号之间不留空格：

```text
fw,fw_times=2,fw_prob=100 project
fw,fw_times=1 neighbor
```

```sh
./Engine/clang-module macosx Mixed Engine/Tests/Forward.c --ir --rules Engine/Tests/ForwardProfiles.rules
```

上例中 `project` 的三个调用点各有两层，`neighbor` 的一个调用点只有一层。其他函数不参与。每行只继承命令行默认值，不继承上一行。源码也可用 [AURORA_FUNCTION 标记](Engine/Tests/ForwardProfiles.c) 逐项设置。显式选择不使用源码正向设置，始终遵守 `nofw` 和 `nowrap`。运行 `./Aurora.command --fw` 对照六种构建。

## 整数归约与位计数

如果目标函数包含 SIMD 求和、最值或位计数，Aurora 能保留这些 LLVM 内建调用，只处理它们周围符合条件的运算。下面两个例子都只选择一个函数：

```sh
./Engine/clang-module macosx TileOne Engine/Tests/Tile.c --single-marked --ir
./Engine/swift-module macosx Tile SwiftTile Engine/Tests/Tile.swift \
  -enable-subobf --signature 'Tile.tileScore(Swift.SIMD4<Swift.UInt32>, Swift.UInt32) -> Swift.UInt32'
./Aurora.command --audit TileAudit --source Engine/Tests/Tile.c \
  --single-marked --run-client Engine/Tests/TileClient.c
./Aurora.command --reductions
```

- [C](Engine/Tests/Tile.c) 和 [Swift](Engine/Tests/Tile.swift) 的计分函数均把四个 UInt32 通道求和，再使用乘法和位计数。日志中的 `intBuiltins=2` 表示保留的内建调用数，不是新增的变换次数。`--explain` 也会列出该数值。
- 整数向量归约：`llvm.vector.reduce.` 的 `add / mul / and / or / xor / smin / smax / umin / umax`。标量及逐通道整数运算：`ctpop / ctlz / cttz / bitreverse / bswap`。仅接受 LLVM 合法的 8、16、32、64 位数据类型；固定向量为 2–16 个通道、合计不超过 128 位。此项不包含布尔掩码归约、可伸缩向量和浮点归约。
- 处理前后核对调用身份、顺序、重载及 `ctlz/cttz` 的零输入约定。只含内建运算的函数不会因此成为 `sub` 的候选。读写缓冲区仍受局部模式限制。[回归](Engine/verify-reductions.py) 对比原生客户端、单目标和逐函数规则，并单独验证 6 组拒绝路径。没有启动 iOS 模拟器时，模拟器只编译链接。

## SIMD 单函数示例

```sh
./Engine/swift-module macosx Lanes SwiftVector Engine/Tests/Lanes.swift --only '$s5Lanes13shiftChannelsys5SIMD4Vys6UInt32VGAG_AGtF'
./Engine/clang-module macosx CVector Engine/Tests/Lanes.c --only pixel --ir
```

输出中 `vectorSub` 是 `sub` 总数里的向量指令数，不是通道数或性能评分。
支持 2–16 个通道、总宽度不超过 128 位的固定向量。向量整数运算只处理无溢出约束的普通运算；
浮点、比较掩码、饱和运算保持原语义。详细范围和[逐函数示例](Engine/Tests/Lanes.rules)见[说明](先读我.txt)。

## Objective-C 方法与逐函数规则

```sh
./Engine/clang-module macosx OneMethod Engine/Tests/Sensor.m --only '+[Sensor offset:]' --ir
./Engine/clang-module macosx ByMethod Engine/Tests/Sensor.m --rules Engine/Tests/Sensor.rules --ir
```

第一条只选择 `+[Sensor offset:]`。第二条读取[示例规则](Engine/Tests/Sensor.rules)，只选择 `+[Sensor level:]`。两种方式互斥。普通 C++ 函数也可用 `--signature`。

源码中的否定标记对 `--only`、符号列表和 `--rules` 同样生效。例如 `nofla` 也会禁止 `ssa`，而 `nosub` 不影响其他步骤。如果任一显式规则冲突，整次构建失败，不输出部分结果。

**优化前后的禁用检查（0.35.0）**：标记是编译指令，不是运行时开关。Clang 在优化前记录禁用项，避免删除分支后误选原本排除的函数。用 `--only` 或 `--signature` 时，所选定义的身份和禁用项必须保持一致；同时指定 `--from-markers` 时还核对完整标记配置。规则、调用者和自动选择若丢失了待处理定义的禁用项，也会停止，不输出部分结果。未选中函数的禁用项不会转给其他函数。

请把标记写在方法体顶层。可运行 `./Aurora.command --hikari-methods` 检查[有意构造的反例](Engine/Tests/Veto.m)。该样例使用兼容宏；旧式外部声明仍仅接受方法体顶层的独立调用。成功的 Clang 直接编译日志含 `vetoChecked=1`；缓存插件需要重新编译。C 系列源码的 `--audit` 同样核对优化前后的目标。Swift、现成 IR 以及在前端发出 IR 之前就被删除的语句不在此检查范围内。

支持范围、逐函数规则、Objective-C 标记和 XCFramework 导出见[先读我](先读我.txt)。

## 直接编译带 Hikari 旧式声明的 Objective-C 文件

[旧式样例](Engine/Tests/LegacyMethods.m) 使用外部声明和方法内的直接调用，不需要引入 Aurora 头文件。
在驱动参数中逐个指定哪些名字是编译标记，未列出的函数调用保留。以下命令只选择一个方法：

```sh
./Engine/clang-module macosx LegacyOne Engine/Tests/LegacyMethods.m \
  --hikari-methods sub,split,fla,fw,nosub,nosplit \
  --only '+[LegacySensor level:]' --ir
```

这里的标记清单是对文件中保留名称的声明，不是要应用到每个函数的步骤。
去掉 `--only` 后按各方法的标记选择。仅当这些名字确实是编译指令时使用此选项；
不能用它区分签名完全相同的外部业务函数。更多限制见[先读我第 11 节](先读我.txt)。

### 在启用 ARC 的文件中只选一个实例方法

[ArcMeter.m](Engine/Tests/ArcMeter.m) 使用 Foundation 和弱引用，两个实例方法都带旧式标记。下面只选择 `-[ArcMeter read:]`。查询、解析旧式标记、编译源码都启用 ARC，测试客户端只编译一次。

```sh
./Engine/clang-module macosx MeterScan Engine/Tests/ArcMeter.m \
  --objc-arc --hikari-methods sub,nosplit --explain
./Aurora.command --audit MeterCheck --source Engine/Tests/ArcMeter.m \
  --objc-arc --hikari-methods sub,nosplit --only '-[ArcMeter read:]' \
  --from-markers --foundation --run-client Engine/Tests/ArcClient.m
./Aurora.command --review MeterCheck
```

- 只查静态库时删去 `--foundation --run-client Engine/Tests/ArcClient.m`。单独生成目标文件时，将第一条命令的输出目录换成新目录，把 `--explain` 换成 `--only '-[ArcMeter read:]' --from-markers`。
- `--objc-arc` 只用于 .m / .mm 源文件；对照时同样用于 .m / .mm 客户端，不传给 C 或 C++ 客户端。旧式手动引用计数文件不要启用此选项。`--foundation` 只控制显式客户端链接，不推断其他框架。
- [测试客户端](Engine/Tests/ArcClient.m) 同时检查两个方法的返回值、弱引用是否清零以及释放次数。报告中的 `objc_arc`、`client_arc`、`foundation` 分别对应源码、客户端和链接阶段。ARC 不会放宽目标选择条件；初始化、对象释放和消息发送不会因此成为支持的数值变换。
- Xcode 可直接选择 [AuroraARC 目标](Xcode/README.md#auroraarc)，无需手动改工程。只对自己信任的源码执行客户端测试。

### 迁移前检查方法和禁用标记

`--before-inline` 和 `--explain` 均可与 `--hikari-methods` 同用。下面的[测试源文件](Engine/Tests/Exclusions.m)有三个类方法；只有 `+[Gauge read:]` 留下了有效的正向步骤。

```sh
markers=sub,nosub,split,nosplit,nofla,nofw,nobcf,nofco,noindibr,nostrenc
./Engine/clang-module macosx GaugeEarly Engine/Tests/Exclusions.m \
  --hikari-methods "$markers" --before-inline
./Engine/clang-module macosx GaugeScan Engine/Tests/Exclusions.m \
  --hikari-methods "$markers" --explain
```

两次查询都只写入 `Functions.txt` 和 `Module.ll`，不生成目标文件。先看 `--before-inline` 的前端 IR：`+[Gauge fixed:]` 应显示 `sourceSteps=none`、`excluded=nosub`。再用 `--explain` 对照优化后的结果。前者直接读取标记，后者只在副本上移除已识别的编译标记再检查函数，两者都保留普通函数调用。

两次查询描述的是不同阶段。比如 [Veto.m](Engine/Tests/Veto.m) 的禁用标记在优化前可见，优化后消失；此时不能把后者的 `sourceSteps=sub` 当成允许编译的依据。前端生成 IR 之前就消失的语句不会显示。旧插件不提供新查询时会报 `unknown module pass 'aurora-before-inline'`，请重建插件或取消 `AURORA_PLUGIN`。

没有名称冲突时，Objective-C 第一列可以直接作为 `--only` 的值，不含 Apple IR 的内部前缀。以下字段按需出现：

| 字段 | 含义 |
|---|---|
| `sourceSteps` | 源码中受支持的正向标记扣除禁用项后的结果。不是构建成功承诺，仍需检查参数、函数类型和选择方式。 |
| `excluded` | 显式禁用项，如 `nosplit`；否定优先，与书写顺序无关。 |
| `inactiveExclusions` | `nobcf`、`nofco`、`noindibr`、`nostrenc`。对应步骤未实现，这些标记不会启用任何变换。 |
| `cancelled` | 未实现的正向标记已被同一函数的反向标记抵消，没有执行步骤。 |
| `unsupported` | 未抵消的、已知但未实现的正向函数注解。选中该定义时构建仍会失败。 |

仅查询时，`--hikari-methods` 可以同时列出 [Hikari 函数注解表](https://github.com/HikariObfuscator/Hikari/wiki/Functions-Annotations)中的 8 个正向名称和对应的 8 个禁用项。这样同一文件中的未实现项不会挡住其他方法的查询。

```sh
markers=sub,bcf,fla,fco,fw,indibr,split,strenc,nosub,nobcf,nofla,nofco,nofw,noindibr,nosplit,nostrenc
./Engine/clang-module macosx Inventory Engine/Tests/Inventory.m --hikari-methods "$markers" --before-inline
```

[查询样例](Engine/Tests/Inventory.m) 每个方法只有一个标记，另有一个普通外部调用。方法返回 `void`，用于核对名称和作用域，不是数值编译示例。

| 函数标记 | 正向查询 | 反向查询 | 编译限制 |
|---|---|---|---|
| `sub`、`split`、`fla` | `sourceSteps` | `excluded` | 只处理支持的函数子集 |
| `fw` | `sourceSteps` | `excluded` | 受调用形式限制，严格单函数模式不增加辅助定义 |
| `bcf`、`fco`、`indibr`、`strenc` | `unsupported` | `inactiveExclusions` | 没有实现。正向名称仅限查询，不能用于构建 |

如果旧式清单包括仅限查询的正向名称，构建、原生对照（`--plain`）、库和审计都会拒绝整份清单，不会把相应调用当作空语句。查询也不接受未知或重复名称。

请勿把真实业务函数列入清单。未列出的同名调用不是标记。只有禁用项时，`--from-markers` 会拒绝构建，不自动换用默认步骤。

### 同一函数同时有正向和反向标记

0.35.8 按函数合并声明和定义上的标记，再判断哪些请求仍然有效。参考 [Hikari 的反向标记](https://github.com/HikariObfuscator/Hikari/wiki/Functions-Annotations)，这里明确采用同一函数的否定项优先，顺序无关。否定项不会影响另一个函数或重载。

[Reverse.c](Engine/Tests/Reverse.c) 中，`opted_out` 的声明和定义分别提供相反的标记。它没有有效步骤；`selected` 是唯一的有效目标。早期和优化后的查询都应显示 `sourceSteps=none`、`excluded=nosub` 和 `cancelled=bcf,fco,indibr,strenc`。

- `cancelled` 只说明原本不支持的请求已被同一函数的反向项抵消，**不表示实现了这些步骤**。没有对应反向项的请求仍显示为 `unsupported`，读取该函数的构建仍然失败。
- 这适用于 Clang 函数注解和 Aurora 方法标记。旧式 `--hikari-methods` 预留清单是另一层检查：即使提供反向名称，也不能在构建时把不支持的普通外部调用当成空语句。正向名称仍然仅可用于查询。
- `--single-marked` 不会把仅有已抵消标记的函数计入目标数，也不会为它另选默认步骤。显式要求与否定标记冲突的步骤仍会失败。

### 在旧式源文件中核对一个方法

```sh
./Aurora.command --audit LegacyCheck --source Engine/Tests/LegacyMethods.m \
  --hikari-methods sub,split,fla,fw,nosub,nosplit \
  --only '+[LegacySensor level:]' --run-client Engine/Tests/LegacyClient.c
./Aurora.command --review LegacyCheck
```

这条命令处理一个类方法。实例方法写成 `--only='-[DeviceReading read:]'`。不提供 `--run-client` 就只编译并检查静态库。例如：

```sh
./Aurora.command --audit InstanceCheck --source Engine/Tests/LegacyFoundation.m \
  --hikari-methods sub,fla,nofla,fw,nofw --only='-[DeviceReading read:]' --passes sub
```

- 清单只声明本文件中哪些外部名称是编译标记。切勿把真实的业务函数列入清单。未列出的调用仍按普通代码处理。
- `.m` 还接受旧式的 `extern void hikari_sub();`，但只接受明确的无参调用。新代码优先写 `extern void hikari_sub(void);`。有参数、宏展开、取地址或条件内的标记调用均拒绝。
- 两组从同一份标记归一化后的 IR 开始比较。仅所选方法应用 `--only` 的默认步骤或显式 `--passes`。例如 `nosplit` 仍会否决显式的 `split`。清单不触发自动批量选择，也不与 `--keep-boundary` 混用。
- `summary.json` 的 `hikari_methods` 记录清单、调用数和原始源码 SHA-256。临时文件映射不保留。

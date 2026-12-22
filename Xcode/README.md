# 在 Xcode 中只编译指定的源文件和函数

打开同目录的 `AuroraSample.xcodeproj`，选择 AuroraSample 静态库目标和目标平台，执行 Build。
普通 Build 通常使用 Debug；要验证单函数模式，切换构建配置到 Release，或从仓库根目录执行：

```sh
xcodebuild -project Xcode/AuroraSample.xcodeproj -target AuroraSample \
  -configuration Release -sdk macosx ARCHS="$(uname -m)" build
```

产物在对应配置的 Products 目录，名为 `libAuroraSample.a`。项目使用自定义 Build Rule，
不替换 Xcode 的编译器，不需要在系统目录安装文件。保留 User Script Sandboxing。
Debug 使用 Apple Clang，不依赖 Homebrew LLVM。Release 需要完整 Xcode 和 LLVM 21；
安装目录不是 `/opt/homebrew/opt/llvm@21` 时，把 `LLVM_ROOT` 设为目标的用户自定义构建设置。

## AuroraSample 的选择范围

在 AuroraSample 目标中，只让 `*/Curve.c` 匹配这条规则，`Pair.cpp` 和 `Sensor.m` 仍使用 Xcode 自带规则。
在 [Aurora.xcconfig](Aurora.xcconfig) 中修改 Release 设置，或者直接给 xcodebuild 传同名设置。

| AURORA_MODE | 匹配文件的处理方式 |
| --- | --- |
| plain | 使用 Apple Clang，不加载插件。未设置模式时也走这条路径。 |
| only | 只选择 `AURORA_FUNCTION` 指定的一个完整名称。例：`marked_curve`。 |
| signature | 对 C++ 源文件按完整签名选择一个重载。将规则匹配到 `*/Overloads.cpp` 时可设 `AURORA_FUNCTION = Meter::scale(unsigned int, unsigned int)`。优化前后须指向同一个唯一的定义，日志含 `signatureChecked=1`。默认的 Curve.c 不适用。 |
| caller | 只包装 `AURORA_FUNCTION` 的直接数值叶调用。允许新增内部函数。示例：规则匹配 `Forward.c` 时指定 `project`，可设 `AURORA_FW_TIMES = 2`。默认的 `Curve.c` 不含可包装的调用。 |
| rules | 读取 `AURORA_RULES` 所指的[规则文件](../Engine/Tests/Curve.rules)，一行一个函数。 |
| single-marked | 仅在一个定义的源码标记有效时构建。清空 `AURORA_FUNCTION`，关闭 `AURORA_FROM_MARKERS`。不接受全局步骤或参数覆盖。 |
| annotations | 仅使用源文件中的显式标记。 |

**不要把批量模式与函数名混用（0.35.7）。** `annotations` 和 `rules` 都可能选择多个函数，不能把 `AURORA_FUNCTION` 当作它们的过滤条件。旧版会忽略该设置；新版在调用编译器前报错。即使当前只有一个标记或一条规则，也不例外。请检查目标继承的 xcconfig，而不只是命令行参数。

- 只处理一个指定函数：保留 `AURORA_FUNCTION`，用 `only` 或 `signature`。要读取该函数自己的标记，再设 `AURORA_FROM_MARKERS=YES`。
- 只允许一个有效标记目标：用 `single-marked`，清空函数名，关闭 `AURORA_FROM_MARKERS`。
- 确实需要按整个文件的标记或规则构建时，须明确清空函数名（命令行覆盖继承值可写 `AURORA_FUNCTION=`），并关闭 `AURORA_FROM_MARKERS`。此限制不改变 Debug 的 `plain` 行为。

日志应出现 `Aurora rule: Curve.c mode=only` 与 `Aurora marked_curve ... source=only`。
如果改成 `AURORA_FUNCTION = original_curve`，默认步骤与其 `nosub` 标记冲突，构建应失败。
这时 Products 中可能保留上一次成功构建的文件，不能把它当作本次的结果。

如果要求“同一个文件里再出现第二个有效目标就报错”，请使用 `single-marked`，不要使用 `annotations`。例如把自定义规则匹配到 [SingleMarked.cpp](../Engine/Tests/SingleMarked.cpp)，只会选择二元重载。去掉一元重载的 `nosub` 后，增量构建也应失败。检查当前构建的退出状态，不能只看 Products 目录里是否有旧库。

## 直接试用源码标记：AuroraMarked

同一工程还有独立目标 `AuroraMarked`，不需要修改工程文件。它使用 [Products.c](../Engine/Tests/Products.c) 和 [AuroraMarked.xcconfig](AuroraMarked.xcconfig)。Debug 用 Apple Clang；Release 从带标记的多个定义中只取 `weighted` 自己的设置。输出是 `libAuroraMarked.a`，不覆盖 `libAuroraSample.a`。

```sh
xcodebuild -project Xcode/AuroraSample.xcodeproj -target AuroraMarked \
  -configuration Release -sdk macosx ARCHS="$(uname -m)" build

# 无需 clean，改选同一源文件里的 update
xcodebuild -project Xcode/AuroraSample.xcodeproj -target AuroraMarked \
  -configuration Release -sdk macosx ARCHS="$(uname -m)" AURORA_FUNCTION=update build
```

第一条应只有一条变换日志，含 `Aurora weighted`、`subOps=mul+xor` 和 `profile=markers source=only`。第二条应切换为 `Aurora update` 和 `subOps=mul`。`Pair.cpp` 与 `Sensor.m` 仍由 Xcode 编译。如果需要指定带标记的 C++ 重载，可在自己的规则中组合 `AURORA_MODE=signature` 和完整签名。

- `AURORA_FROM_MARKERS=YES` 等价于命令行的 `--from-markers`，只允许 `only` 或 `signature`。不要同时传入步骤或局部参数覆盖；没有有效标记时会拒绝构建。
- 不设置或使用 `NO` 保留原有行为。切换到 `plain`、`rules`、`annotations` 或 `caller` 时需同时关闭该开关。
- 在原来的 `AuroraSample` 目标中，`marked_curve` 含 `fw` 标记，与禁止新增函数的单选模式冲突。请勿对它启用此设置。失败后不要把上次生成的库当成这次的结果。

## AuroraARC

该目标生成 `libAuroraARC.a`。它只编译 [ArcMeter.m](../Engine/Tests/ArcMeter.m)，两种配置都开启 `CLANG_ENABLE_OBJC_ARC = YES` 并保留 `sub,nosplit` 作为方法标记。Debug 使用 Apple Clang，不启用变换。Release 按 [AuroraARC.xcconfig](AuroraARC.xcconfig) 只选择 `-[ArcMeter read:]`。

```sh
xcodebuild -project Xcode/AuroraSample.xcodeproj -target AuroraARC \
  -configuration Release -sdk macosx ARCHS="$(uname -m)" build
```

在同一条命令中加上 `'AURORA_FUNCTION=-[ArcMeter offset:]'` 可改选另一个实例方法。链接此样例的客户端需启用 ARC 并链接 Foundation。`./Aurora.command --xcode` 会检查两个选择和客户端释放行为，另会确认对该样例关闭 ARC 会导致构建失败。此时不要使用之前生成的库。

在自己的 .m 和 .mm 规则中，`CLANG_ENABLE_OBJC_ARC` 为 YES 时，ARC 会同时用于标记扫描和实际编译。NO 或未设置时不启用；C 和 C++ 输入不受影响。不支持用单文件编译参数覆盖目标设置。

## 可选：避免指定的小函数被内联

在 Release 配置设 `AURORA_KEEP_BOUNDARY = YES`，搭配 only、signature 或单个有效的 annotations 目标。例如在隔离的工程副本中将规则与输入文件从 Curve.c 改为 Boundary.c，设置 `AURORA_MODE = only`、`AURORA_FUNCTION = weighted` 和 `AURORA_PASSES = sub`。日志应出现 `Aurora boundary weighted directCalls=1`。默认示例 marked_curve 由库外的客户端调用，不要为它开启此选项。Debug 保持关闭。

## 在其他静态库目标中使用

1. 将 Aurora 源码放在工程可访问的位置。下面以 `$(SRCROOT)/Aurora` 为例。
2. 在目标的 Build Rules 新增自定义脚本规则，匹配唯一文件名，例如 `*/MyCurve.c`。
   启用按架构运行，源文件保留在 Compile Sources，勿另加一条重复的编译命令。
3. 脚本内容为 `exec "$SRCROOT/Aurora/Engine/xcode-rule"`。输入列表加入
   `$(SRCROOT)/Aurora/Engine/` 下的 `xcode-rule`、`clang-module`、`aurora`、
   `Aurora.cpp`、`AuroraMarkers.h`、`hikari-methods.py`、`hikari-options.sh`，以及实际使用的配置、规则文件和项目头文件。
   这使 Xcode 能在代码或规则变化时触发重建。规则文件使用绝对路径，可由 `$(SRCROOT)` 展开。
4. 唯一输出填写 `$(DERIVED_FILE_DIR)/Aurora/$(CURRENT_ARCH)/$(INPUT_FILE_BASE).o`。
   在目标 Build Settings 按配置设置上表中的选择项，先用 plain 对照，再切换 only。
   Objective-C 方法用完整的 `+[Class method:]` 或 `-[Class method:]`，C++ 用精确的 IR 名称。
5. 将原生和变换后的静态库分别链接到实际客户端并验证输出。Swift 可以消费这一静态库，
   但 Swift 源码本身请使用仓库中的 swift-module 或 xcframework。

## 限制和回归

面向能独立编译的 C17、C++17、Objective-C 或 Objective-C++ 文件。Clang 驱动只接收平台、
架构、最低系统版本、Objective-C ARC 和选择配置；匹配文件固定使用引擎头文件目录、SDK 和 -O2
（plain 的 Debug 使用 -O0 -g）。不自动继承其他搜索路径、宏、PCH、模块、LTO、
自定义 SDK 或其他目标选项；有额外单文件参数时拒绝处理。不要直接套用到依赖这些选项的文件。
同一目标里须保证匹配文件的基本名唯一。验证过的示例为 Apple Silicon、macOS 13+、iOS 16+。

在原版样例上运行 `./Aurora.command --xcode`。测试在临时副本中构建 Debug 和 Release，
检查增量构建、排除规则、改动规则后重编、其他静态库成员的字节一致性和切回原配置。
客户端在 Mac 和已启动的 iOS 模拟器上运行；模拟器未启动时只链接。iPhoneOS 只编译和链接。

## 带旧式 Hikari 标记的 Objective-C 文件

只对含有旧式标记的 .m 或 .mm 文件启用。将 Build Rule 的匹配模式指定为该文件，
再为目标设置 `AURORA_HIKARI_METHODS`，例如 `sub,split,fla,fw,nosub,nosplit`。
清单中的名称在整个源文件内保留给编译指令，请勿填入实际的外部业务函数。
Debug 用 plain 时同样要设置该清单，从而不依赖外部标记实现。
Release 可用 only 加完整方法名，也可用 annotations 或 rules。
示例目标默认只匹配 Curve.c，不要直接给该 C 文件设置 Objective-C 专用选项。
`./Aurora.command --xcode` 会在临时副本中切换到 [LegacyMethods.m](../Engine/Tests/LegacyMethods.m)，
以 Debug 和 Release 分别构建并运行独立客户端。

# 0.35.3 · 从静态库还能读出什么？

**这四个样例不支持“整体可读性大幅下降”的结论。** Swift 的分段函数更难跟读，但仍能从处理后的伪代码推断出完整输入输出规则。另三个例子的主要计算都能直接辨认。

## 实测对象

在 Apple Silicon 上重新编译项目自带的四个单函数样例。每组从同一份优化后的 IR 生成对照库（Plain）和单函数库（Only），从静态库重新提取 ARM64 对象，并用文件偏移核对目标字节。只对提取的对象做本地反编译，不把源码或 IR 输入反编译器。测试环境：Apple Swift 6.4.4、LLVM 21.1.8、macOS arm64、Hex-Rays 9.1.0.250226。

| 目标 | 目标区间指令数，Plain → Only | 非目标符号字节相同 | 阅读结果 |
|---|---:|---:|---|
| [Swift · PreviewCurve.level](../Sources/AuroraScene/PreviewCurve.swift) | 12 → 54 | 74/74 | 原来是两个判断。处理后有 11 个 if、1 个 for 和 3 个 while，需跨循环跟踪临时值。 |
| [C · tile_score](../Engine/Tests/Tile.c) | 9 → 10 | 5/5 | 向量求和、乘法、位计数和异或仍可辨认；乘法周围多了取负。 |
| [C++ · Meter::scale 两个 unsigned int 参数的重载](../Engine/Tests/Overloads.cpp) | 3 → 4 | 2/2 | 两边都是一个返回表达式。反编译器在两边都把第一个参数误判为 this，不能把它算作变换效果。 |
| [Objective-C · +[LegacySensor level:]](../Engine/Tests/LegacyMethods.m) | 4 → 4 | 7/7 | 目标机器码与伪代码分别逐字节一致。 |

每组只有所选函数的 IR 定义发生变化。表格只比较归档对象中两侧可定位的非目标符号，不代表链接后的所有地址或字节也相同。计数按函数入口到下一个不同地址的符号或文本段末尾，可能包含填充。伪代码统计只算函数体里的控制语句，不是反编译耗时或人类阅读难度评分。

## 读回 Swift 分段函数并验证

本轮先读 Only 的反编译结果，记录下表，再查看 Plain 的伪代码和原实现。这不是双盲实验。只有这个样例对 **整个输入域** 做了穷举验证。

| UInt16 输入 x | 推断的 UInt8 结果 |
|---|---|
| 0 … 12,287 | 高 8 位乘 2 |
| 12,288 … 49,151 | 高 8 位加 48 |
| 49,152 … 65,535 | 240 加上 x 的第 10 至 13 位所表示的无符号数（最低位编号为 0） |

用[独立 Swift 客户端](../Engine/Tests/PreviewCurveContract.swift)实现这个预测，不直接编译反编译器生成的伪代码。先只编译客户端一次，再分别链接两份静态库。两次均得到 `inputs=65536 mismatch=0 sum=10807296`，标准输出完全相同。两个分界点前后的实际输出分别为 94 → 96 和 239 → 240。处理后的伪代码对三个局部变量给出可能未定义的警告；警告本身不是源程序存在未定义行为的证明。

## 复跑输入输出验证

在项目根目录，使用未占用的输出目录。此步骤只需项目常规编译环境，不依赖反编译器，不重跑人工阅读。

```sh
set -eu
audit=CurveCheck
./Aurora.command --audit "$audit"
xcrun --sdk macosx swiftc -target arm64-apple-macosx13.0 -O -swift-version 6 -parse-as-library \
  -I "$audit/Build/interface" -c Engine/Tests/PreviewCurveContract.swift -o "$audit/Verifier.o"
for variant in Plain Only; do
  xcrun --sdk macosx swiftc -target arm64-apple-macosx13.0 -O \
    "$audit/Verifier.o" "$audit/$variant/libAuroraScene.a" -o "$audit/$variant-check"
  "$audit/$variant-check" > "$audit/$variant.txt"
  cat "$audit/$variant.txt"
done
cmp "$audit/Plain.txt" "$audit/Only.txt"
```

四组原有的运行客户端也都通过，但输入域、函数类型和设置不同，不能据此比较语言，或断言其他项目、编译器和反编译器会有相同表现。上述测试不等价于 Hikari 全功能验收。

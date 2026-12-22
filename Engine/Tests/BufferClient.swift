import FrameBuffer

@main struct BufferClient {
    static func main() {
        let indices = [Int.min, -1, 0, 1, 2, 3, Int.max]
        for size in 0...3 {
            let original = [UInt16](repeating: 17, count: size)
            for i in indices {
                var copy = original
                let ok = i >= 0 && i < size
                precondition(sample(copy, at: i, offset: 1) == (ok ? 18 : nil))
                precondition(adjust(&copy, at: i, mask: 3) == ok)
                for j in 0..<size {
                    precondition(copy[j] == (j == i ? 18 : 17))
                    precondition(original[j] == 17)
                }
            }
        }

        var total: UInt64 = 0
        for i in 0..<65536 {
            let a = UInt16(i)
            let b = UInt16(truncatingIfNeeded: i * 17 + 3)
            let c = UInt16(truncatingIfNeeded: i * 13 + 9)
            let afterFirst = UInt16(truncatingIfNeeded: i + Int(b))
            let afterBoth = UInt16(truncatingIfNeeded: i + Int(b) + Int(c))
            var value = a
            let old = update(&value, by: b)
            precondition(old == a && value == afterFirst)
            value = a
            let ordered = combine(&value, first: b, last: c)
            precondition(ordered == (a ^ afterFirst) && value == afterBoth)
            precondition(tone(a, bias: b) == min(60000, afterFirst))

            let original = [c, a, b]
            var copy = original
            precondition(sample(original, at: 1, offset: b) == afterFirst)
            precondition(lookup(original, at: 1) == (a ^ 255))
            precondition(adjust(&copy, at: 1, mask: b))
            precondition(copy == [c, a ^ b, b] && original == [c, a, b])
            precondition(adjust(&copy, at: 1, mask: c))
            precondition(copy == [c, a ^ b ^ c, b] && original == [c, a, b])
            total += UInt64(copy[1]) + UInt64(ordered) + UInt64(value)
        }
        print("buffers functions=6 samples=65536 edgeCases=28 mismatch=0 copyOnWrite=ok callOrder=ok total=\(total)")
    }
}

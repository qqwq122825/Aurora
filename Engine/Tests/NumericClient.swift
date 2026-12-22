import Palette

func equalBits<T: BinaryFloatingPoint>(_ x: T, _ y: T) -> Bool {
    if x.isNaN { return y.isNaN }
    return x.sign == y.sign && x.exponentBitPattern == y.exponentBitPattern &&
        x.significandBitPattern == y.significandBitPattern
}

func testFloat(_ x: Double, _ gain: Double) {
    let scaled = x * gain
    let expected = scaled > 1 ? 1 : (scaled < 0 ? 0 : scaled)
    precondition(equalBits(intensity(x, gain: gain), expected))
    let (low, high) = endpoints(x, margin: gain)
    precondition(equalBits(low, x - gain) && equalBits(high, x + gain))
    let delta = abs(Float(x) - Float(gain))
    precondition(equalBits(warmth(Float(x), Float(gain)), delta < 0.125 ? 0 : delta))
}

func testInteger(_ a: Int32, _ b: Int32) {
    let wide = Int64(a) + Int64(b)
    let expected = Int32(exactly: wide)
    precondition(sumPixels(a, b) == expected)
    if let valid = expected { precondition(brighten(a, b) == valid) }
    let product = Int32(exactly: Int64(a) * Int64(b)) ?? 0
    precondition(fitWidth(a, b) == min(max(product, 0), 4096))
}

@main struct NumericClient {
    static func main() {
        let fp: [Double] = [
            0, -0.0, -1, 1, 0.125, Double(1).nextUp, Double(1).nextDown, .nan, .infinity, -.infinity,
            .leastNonzeroMagnitude, -.leastNonzeroMagnitude, .greatestFiniteMagnitude
        ]
        for x in fp { for y in fp { testFloat(x, y) } }
        let edges: [Int32] = [.min, .min + 1, -1, 0, 1, 4095, 4096, .max - 1, .max]
        for x in edges { for y in edges { testInteger(x, y) } }
        let wide: [Int64] = [.min, .min + 1, -1, 0, 1, .max - 1, .max]
        for a in wide {
            for b in wide {
                let overflow = b > 0 ? a < Int64.min + b : a > Int64.max + b
                precondition(safeCount(a, b) == (overflow ? nil : a - b))
            }
        }
        for i in 0..<65536 {
            let v = UInt16(i)
            let (high, low) = channels(v)
            precondition(high == v / 256 && low == v % 256)
            let a = Int32(i) - 32768
            testInteger(a &* 65535, Int32(i % 257) - 128)
            testFloat(Double(a) / 8192, Double(i % 71) / 32)
            precondition(safeCount(Int64(a), Int64(i)) == -32768)
        }
        print("numeric functions=8 samples=65536 fpEdges=169 int32Edges=81 int64Edges=49 mismatch=0")
    }
}

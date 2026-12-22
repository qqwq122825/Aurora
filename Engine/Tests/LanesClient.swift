import Lanes

@main
struct LanesClient {
    static func main() {
        var checksum: UInt64 = 0
        for sample in UInt32(0)..<65536 {
            let a = sample &* 65537
            let b = (sample &* 0x9e3779b9) ^ 0xff00ff00
            let x = SIMD4<UInt32>(a, b, ~a, b &+ 1)
            let y = SIMD4<UInt32>(b, ~b, 1, a ^ 0x80000000)
            let projected = shiftChannels(x, y)
            let signedX = SIMD4<Int32>(truncatingIfNeeded: x)
            let signedY = SIMD4<Int32>(truncatingIfNeeded: y)
            let chosen = choose(signedX, signedY)
            var changed = x
            let result = updateLanes(&changed, y)
            precondition(result == (x[2] ^ (x[0] &+ y[0])))
            for i in 0..<4 {
                let sum = x[i] &+ y[i]
                let diff = x[i] &- y[i]
                precondition(changed[i] == sum)
                precondition(projected[i] == ((sum & 0xff00ff00) | (diff ^ y[i])))
                let expected = signedX[i] < signedY[i] ? diff : sum
                precondition(UInt32(bitPattern: chosen[i]) == expected)
                checksum &+= UInt64(projected[i]) &+ UInt64(expected)
            }

            let bias = UInt8(truncatingIfNeeded: sample >> 8)
            var bytes = SIMD16<UInt8>()
            for i in 0..<16 {
                bytes[i] = UInt8(truncatingIfNeeded: sample) &+ UInt8(i * 17)
            }
            let adjusted = adjustBytes(bytes, bias)
            for i in 0..<16 {
                precondition(adjusted[i] == ((bytes[i] &+ bias) ^ 0x5a))
                checksum &+= UInt64(adjusted[i])
            }

            var lows = SIMD8<UInt16>()
            var highs = SIMD8<UInt16>()
            for i in 0..<8 {
                lows[i] = UInt16(sample) &+ UInt16(i * 8191)
                highs[i] = UInt16(truncatingIfNeeded: b >> i)
            }
            let swapped = swapHalves(lows, highs)
            for i in 0..<8 {
                precondition(swapped[i] == (lows[(i + 4) % 8] &- highs[i]))
                checksum &+= UInt64(swapped[i])
            }

            let left = SIMD4<Float>(Float(sample), -0.0, .infinity, Float(bitPattern: b))
            let right = SIMD4<Float>(-123.25, -0.0, -.infinity, Float(bitPattern: a))
            let blended = blend(left, right)
            for i in 0..<4 {
                let expected = (left[i] + right[i]) * 0.5
                precondition(expected.isNaN ? blended[i].isNaN : blended[i].bitPattern == expected.bitPattern)
            }
        }
        print("swift-simd samples=65536 lanes=4,8,16 mask=ok inout=ok fp=ok mismatch=0 checksum=\(checksum)")
    }
}

import Tile

@main
struct Client {
    static func check(_ x: UInt32, _ y: UInt32) {
        let v = SIMD4<UInt32>(x, y, x >> 1, y ^ 0x80000000)
        var total: UInt64 = 0
        for i in 0..<4 { total += UInt64(v[i]) }
        let sum = UInt32(truncatingIfNeeded: total)
        var count: UInt32 = 0
        var leading: UInt32 = 32
        var trailing: UInt32 = 32
        for i in 0..<32 {
            count &+= (sum >> i) & 1
            if x & (1 << i) != 0 {
                leading = UInt32(31 - i)
                if trailing == 32 { trailing = UInt32(i) }
            }
        }
        var swapped: UInt32 = 0
        for i in 0..<4 { swapped = (swapped << 8) | ((x >> (8 * i)) & 255) }
        precondition(tileScore(v, y) == ((sum &* y) ^ count))
        precondition(padding(x) == (swapped ^ (leading + trailing)))
        precondition(neighbor(x) == x &+ 7)
    }

    static func main() {
        let edges: [UInt32] = [0, 1, 2, 0x7fffffff, 0x80000000, .max - 1, .max]
        for x in edges { for y in edges { check(x, y) } }
        for x in UInt32(0)..<65536 { check(x &* 65537, x &* 7919) }
        print("Swift tiles samples=65536 edges=49 mismatch=0")
    }
}

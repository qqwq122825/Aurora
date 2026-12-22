import Meter

@main struct Check {
    static func main() {
        for i in UInt32(0)..<65536 {
            let x = 0xffff0000 &+ i, k = i &* 7919
            let wide = 0xffffffffffff0000 &+ UInt64(i)
            let key = (UInt64(1) << 41) &+ UInt64(k)
            precondition(scale(x, by: k) == ((x &* k) ^ 31))
            precondition(scale(wide, by: key) == ((wide &* key) ^ 17))
            precondition(scale(x, plus: k) == (x &+ k))
        }
        print("Swift overloads inputs=65536 mismatch=0")
    }
}

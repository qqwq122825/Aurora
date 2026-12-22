// Independent client for the finite UInt16 -> UInt8 contract inferred from
// the compiled example. Keep this outside the AuroraScene module.
import AuroraScene

@main
struct PreviewCurveContract {
    static func expected(_ x: UInt16) -> UInt8 {
        if x < 0x3000 { return UInt8((x >> 8) * 2) }
        if x < 0xC000 { return UInt8((x >> 8) + 48) }
        return UInt8(240 | ((x >> 10) & 15))
    }

    static func main() {
        let curve = PreviewCurve()
        var mismatch = 0
        var total = 0
        var samples = 0
        for x in UInt16.min...UInt16.max {
            let actual = curve.level(x)
            let predicted = expected(x)
            if actual != predicted {
                if mismatch == 0 {
                    print("first difference: x=\(x) predicted=\(predicted) actual=\(actual)")
                }
                mismatch += 1
            }
            switch x {
            case 0, 0x2FFF, 0x3000, 0xBFFF, 0xC000, 0xFFFF:
                print("x=\(x) predicted=\(predicted) actual=\(actual)")
            default:
                break
            }
            total += Int(actual)
            samples += 1
        }
        print("inputs=\(samples) mismatch=\(mismatch) sum=\(total)")
        precondition(samples == 65536 && mismatch == 0, "PreviewCurve contract mismatch")
    }
}

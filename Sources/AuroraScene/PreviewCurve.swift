/// The same 16-bit preview curve as Scene.c, without a bridging header.
public struct PreviewCurve: Sendable {
    public init() {}

    @inline(never) public func level(_ sample: UInt16) -> UInt8 {
        let value = sample >> 8
        switch value {
        case 0..<48: return UInt8(value * 2)
        case 48..<192: return UInt8(value + 48)
        default: return UInt8(240 + (value - 192) / 4)
        }
    }

    public func levels<S: Sequence>(_ samples: S) -> [UInt8] where S.Element == UInt16 {
        samples.map(level)
    }
}

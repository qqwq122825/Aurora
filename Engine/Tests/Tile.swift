@inline(never)
public func tileScore(_ v: SIMD4<UInt32>, _ gain: UInt32) -> UInt32 {
    let total = v[0] &+ v[1] &+ v[2] &+ v[3]
    return (total &* gain) ^ UInt32(truncatingIfNeeded: total.nonzeroBitCount)
}

@inline(never)
public func padding(_ x: UInt32) -> UInt32 {
    let bits = x.leadingZeroBitCount &+ x.trailingZeroBitCount
    return x.byteSwapped ^ UInt32(truncatingIfNeeded: bits)
}

@inline(never)
public func neighbor(_ x: UInt32) -> UInt32 { x &+ 7 }

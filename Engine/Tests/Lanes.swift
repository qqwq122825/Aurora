@inline(never)
public func shiftChannels(_ x: SIMD4<UInt32>, _ y: SIMD4<UInt32>) -> SIMD4<UInt32> {
    let a = x &+ y
    let b = x &- y
    return (a & SIMD4(repeating: 0xff00ff00)) | (b ^ y)
}

@inline(never)
public func adjustBytes(_ x: SIMD16<UInt8>, _ bias: UInt8) -> SIMD16<UInt8> {
    (x &+ SIMD16(repeating: bias)) ^ SIMD16(repeating: 0x5a)
}

@inline(never)
public func swapHalves(_ x: SIMD8<UInt16>, _ y: SIMD8<UInt16>) -> SIMD8<UInt16> {
    SIMD8(lowHalf: x.highHalf, highHalf: x.lowHalf) &- y
}

@inline(never)
public func blend(_ x: SIMD4<Float>, _ y: SIMD4<Float>) -> SIMD4<Float> {
    (x + y) * SIMD4(repeating: 0.5)
}

@inline(never)
public func updateLanes(_ x: inout SIMD4<UInt32>, _ delta: SIMD4<UInt32>) -> UInt32 {
    let before = x
    x = before &+ delta
    return before[2] ^ x[0]
}

@inline(never)
public func choose(_ x: SIMD4<Int32>, _ y: SIMD4<Int32>) -> SIMD4<Int32> {
    let sum = x &+ y
    return sum.replacing(with: x &- y, where: x .< y)
}

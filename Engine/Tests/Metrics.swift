@inline(never) public func intensity(_ sample: Double, gain: Double) -> Double {
    let scaled = sample * gain
    if scaled < 0 { return 0 }
    if scaled > 1 { return 1 }
    return scaled
}
@inline(never) public func warmth(_ red: Float, _ blue: Float) -> Float {
    let spread = abs(red - blue)
    return spread < 0.125 ? 0 : spread
}
@inline(never) public func sumPixels(_ a: Int32, _ b: Int32) -> Int32? {
    let (value, over) = a.addingReportingOverflow(b)
    return over ? nil : value
}
@inline(never) public func fitWidth(_ pixels: Int32, _ scale: Int32) -> Int32 {
    let (v, bad) = pixels.multipliedReportingOverflow(by: scale)
    if bad { return 0 }
    return max(0, min(v, 4096))
}
@inline(never) public func channels(_ signal: UInt16) -> (UInt16, UInt16) {
    (signal >> 8, signal & 255)
}
@inline(never) public func brighten(_ x: Int32, _ delta: Int32) -> Int32 { x + delta }
@inline(never) public func endpoints(_ sample: Double, margin: Double) -> (Double, Double) {
    (sample - margin, sample + margin)
}
@inline(never) public func safeCount(_ a: Int64, _ b: Int64) -> Int64? {
    let (value, bad) = a.subtractingReportingOverflow(b)
    return bad ? nil : value
}

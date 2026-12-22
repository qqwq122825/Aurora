@inline(never) public func scale(_ x: UInt32, by k: UInt32) -> UInt32 {
    (x &* k) ^ 31
}
@inline(never) public func scale(_ x: UInt64, by k: UInt64) -> UInt64 {
    (x &* k) ^ 17
}
@inline(never) public func scale(_ x: UInt32, plus k: UInt32) -> UInt32 {
    x &+ k
}

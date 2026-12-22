// A compatibility entry and an internal helper have distinct Swift ABI labels.
// The display name alone must not pick one after the other disappears.
@inline(never)
public func left(_ value: UInt32) -> UInt32 { value &+ 2 }

@_silgen_name("$S5Twins4leftys6UInt32VADF")
private func legacy(_ value: UInt32) -> UInt32 { value &+ 3 }

public func right(_ value: UInt32) -> UInt32 { legacy(value) }

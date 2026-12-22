@inline(never)
public func sample(_ values: [UInt16], at position: Int, offset: UInt16) -> UInt16? {
    guard values.indices.contains(position) else { return nil }
    return values[position] &+ offset
}

@inline(never)
public func update(_ value: inout UInt16, by delta: UInt16) -> UInt16 {
    let was = value
    value = was &+ delta
    return was
}

@inline(never)
public func combine(_ value: inout UInt16, first: UInt16, last: UInt16) -> UInt16 {
    let start = update(&value, by: first)
    let mid = update(&value, by: last)
    return start ^ mid
}

@inline(never)
public func adjust(_ values: inout [UInt16], at position: Int, mask: UInt16) -> Bool {
    guard values.indices.contains(position) else { return false }
    values[position] ^= mask
    return true
}

@inline(never)
public func tone(_ sample: UInt16, bias: UInt16) -> UInt16 {
    let result = sample &+ bias
    return result > 60000 ? 60000 : result
}

@inline(never)
public func lookup(_ values: [UInt16], at index: Int) -> UInt16 {
    values[index] ^ 255
}

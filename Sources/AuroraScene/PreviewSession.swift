public enum SamplingError: Error, Equatable { case outsideSensorRange(Int) }

public struct PreviewFrame: Sendable, Codable, Equatable {
    public let index: Int
    public let level: UInt8
}

public actor PreviewSession {
    private var index = 0
    public init() {}

    public func next(_ reading: Int) throws(SamplingError) -> PreviewFrame {
        guard let sample = UInt16(exactly: reading) else {
            throw .outsideSensorRange(reading)
        }
        index += 1
        return PreviewFrame(index: index, level: PreviewCurve().level(sample))
    }
}

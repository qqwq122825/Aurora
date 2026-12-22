import Foundation
import AuroraScene

enum Validation: Error { case output(Int), boundary, rejected, roundTrip }

@main struct Client {
    static func main() async throws {
        let curve = PreviewCurve()
        var sum = 0
        for sample in 0..<65536 {
            let v = sample / 256
            let expected = min(v * 2, v + 48, 192 + v / 4)
            let actual = Int(curve.level(UInt16(sample)))
            guard actual == expected else { throw Validation.output(sample) }
            sum += actual
        }
        let boundaries: [UInt16] = [0, 12287, 12288, 49151, 49152, 65535]
        guard curve.levels(boundaries[...]) == [0, 94, 96, 239, 240, 255],
              curve.levels([UInt16]()).isEmpty else { throw Validation.boundary }
        let session = PreviewSession()
        for input in [-1, 65536] {
            do {
                _ = try await session.next(input)
                throw Validation.rejected
            } catch let error as SamplingError {
                guard error == .outsideSensorRange(input) else { throw Validation.rejected }
            }
        }
        let first = try await session.next(0)
        let last = try await session.next(65535)
        let json = try JSONEncoder().encode(last)
        let decoded = try JSONDecoder().decode(PreviewFrame.self, from: json)
        guard first.index == 1, first.level == 0, last.index == 2,
              last.level == 255, last == decoded else { throw Validation.roundTrip }
        print("swift6 inputs=65536 mismatch=0 sum=\(sum) generic=ok actor=ok typedThrows=ok Codable=ok")
    }
}

import SwiftUI
import AuroraScene

struct PreviewView: View {
    let input: UInt16
    var body: some View {
        Text("Preview: \(Int(PreviewCurve().level(input)))")
    }
}

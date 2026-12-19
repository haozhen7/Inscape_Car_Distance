import Foundation
import Vision
import ImageIO

struct Line: Codable {
    let text: String
    let x, y, height: Double
}
for path in CommandLine.arguments.dropFirst() {
    let url = URL(fileURLWithPath: path)
    guard let source = CGImageSourceCreateWithURL(url as CFURL, nil) else {
        throw CocoaError(.fileReadCorruptFile)
    }
    let props = CGImageSourceCopyPropertiesAtIndex(source, 0, nil) as? [CFString: Any]
    let orientation = CGImagePropertyOrientation(rawValue: props?[kCGImagePropertyOrientation] as? UInt32 ?? 1) ?? .up
    let request = VNRecognizeTextRequest()
    request.usesLanguageCorrection = false
    request.recognitionLevel = .accurate
    request.minimumTextHeight = 0.003
    request.usesCPUOnly = true
    try VNImageRequestHandler(url: url, orientation: orientation).perform([request])
    let lines = (request.results ?? []).compactMap { item -> Line? in
        guard let candidate = item.topCandidates(1).first else { return nil }
        let box = item.boundingBox
        return Line(text: candidate.string, x: box.midX, y: 1-box.midY, height: box.height)
    }
    print(String(decoding: try JSONEncoder().encode(lines), as: UTF8.self))
}

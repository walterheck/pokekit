import CoreText
import Foundation
import ImageIO
import Vision

// Usage: tools/ocr IMAGE_PATH or tools/ocr --worker (see vision_worker.py).
// Bounding boxes are in source-image pixels, with the origin at the top left.

struct PixelBox: Encodable {
    let x: Double
    let y: Double
    let width: Double
    let height: Double
}

struct TextEntry: Encodable {
    let text: String
    let confidence: Float
    let bbox: PixelBox
}

struct OCRResult: Encodable {
    let width: Int
    let height: Int
    let entries: [TextEntry]
}

func fail(_ message: String, code: Int32 = 1) -> Never {
    FileHandle.standardError.write(Data(("ocr: " + message + "\n").utf8))
    exit(code)
}

func bitmap(width: Int, height: Int) -> CGContext {
    guard let context = CGContext(data: nil, width: width, height: height,
                                  bitsPerComponent: 8, bytesPerRow: 0,
                                  space: CGColorSpaceCreateDeviceRGB(),
                                  bitmapInfo: CGImageAlphaInfo.noneSkipLast.rawValue)
    else { fail("cannot allocate OCR bitmap") }
    return context
}

func calibratedImage(_ image: CGImage) -> CGImage {
    // Mask Android status text on the calibrated Pixel only. Core Graphics
    // drawing uses the bottom-left origin. Keep CP and all coordinates intact.
    guard image.width == 1080 && image.height == 2404 else { return image }
    let context = bitmap(width: image.width, height: image.height)
    context.draw(image, in: CGRect(x: 0, y: 0, width: image.width, height: image.height))
    context.setFillColor(gray: 0, alpha: 1)
    context.fill(CGRect(x: 0, y: image.height - 109, width: image.width, height: 109))
    guard let masked = context.makeImage() else { fail("cannot mask status bar") }
    return masked
}

func recognize(_ image: CGImage) throws -> Data {
    let request = VNRecognizeTextRequest()
    request.recognitionLevel = .accurate
    request.recognitionLanguages = ["en-US"]
    request.usesLanguageCorrection = false

    let handler = VNImageRequestHandler(cgImage: calibratedImage(image), orientation: .up, options: [:])
    try handler.perform([request])
    let width = Double(image.width)
    let height = Double(image.height)
    let entries = (request.results ?? []).compactMap { observation -> TextEntry? in
        guard let candidate = observation.topCandidates(1).first else { return nil }
        let box = observation.boundingBox
        return TextEntry(
            text: candidate.string,
            confidence: candidate.confidence,
            bbox: PixelBox(
                x: Double(box.minX) * width,
                y: (1.0 - Double(box.maxY)) * height,
                width: Double(box.width) * width,
                height: Double(box.height) * height
            )
        )
    }

    let result = OCRResult(width: image.width, height: image.height, entries: entries)
    let encoder = JSONEncoder()
    encoder.outputFormatting = [.sortedKeys]
    return try encoder.encode(result)
}

func warmUp() throws {
    // Exercise both text detection and recognition before accepting any frames.
    let context = bitmap(width: 720, height: 180)
    context.setFillColor(gray: 1, alpha: 1)
    context.fill(CGRect(x: 0, y: 0, width: 720, height: 180))
    let sample = NSAttributedString(string: "Vision ready", attributes: [
        NSAttributedString.Key(kCTFontAttributeName as String): CTFontCreateWithName("Helvetica" as CFString, 64, nil)
    ])
    context.textPosition = CGPoint(x: 60, y: 60)
    CTLineDraw(CTLineCreateWithAttributedString(sample), context)
    guard let image = context.makeImage() else { fail("cannot prepare warmup") }
    _ = try recognize(image)
}

func readExactly(_ count: Int) throws -> Data? {
    var data = Data()
    while data.count < count {
        guard let part = try FileHandle.standardInput.read(upToCount: count - data.count),
              !part.isEmpty else {
            if data.isEmpty { return nil }
            fail("truncated worker message")
        }
        data.append(part)
    }
    return data
}

func serve() throws {
    let output = FileHandle.standardOutput
    try warmUp()
    try output.write(contentsOf: Data("OCRv1 OK".utf8))
    // Each direction uses two big-endian UInt32 fields: request ID, byte count.
    // The request carries PNG bytes; the response carries the CLI JSON.
    while let header = try readExactly(8) {
        try autoreleasepool {
            let size = header.suffix(4).reduce(0) { ($0 << 8) | Int($1) }
            guard size > 0, size <= 16 * 1024 * 1024,
                  let data = try readExactly(size),
                  let source = CGImageSourceCreateWithData(data as CFData, nil),
                  let image = CGImageSourceCreateImageAtIndex(source, 0, nil)
            else { fail("invalid OCR request") }
            let result = try recognize(image)
            var reply = Data(header.prefix(4))
            withUnsafeBytes(of: UInt32(result.count).bigEndian) { reply.append(contentsOf: $0) }
            reply.append(result)
            try output.write(contentsOf: reply)
        }
    }
}

guard CommandLine.arguments.count == 2 else {
    fail("usage: ocr IMAGE_PATH or ocr --worker", code: 2)
}

do {
    if CommandLine.arguments[1] == "--worker" {
        try serve()
    } else {
        let url = URL(fileURLWithPath: CommandLine.arguments[1])
        guard let source = CGImageSourceCreateWithURL(url as CFURL, nil),
              let image = CGImageSourceCreateImageAtIndex(source, 0, nil) else {
            fail("cannot decode image")
        }
        FileHandle.standardOutput.write(try recognize(image))
        FileHandle.standardOutput.write(Data([0x0a]))
    }
} catch {
    fail("recognition or transport failed")
}

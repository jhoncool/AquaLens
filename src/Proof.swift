import AVFoundation
import AppKit
import CoreImage

// Небольшие пробы для выбора цвета и проверки черновика теми же фильтрами,
// которые используются при экспорте. Путь к файлу задаёт приложение.
struct Proof: Decodable {
  let path: String
  let start, span: Double
  let times: [Double]
  let grades: [Grade]
  let zones: ZoneGuide?
  let stamp: String?
  let magnify: Bool?

  static func render(in folder: URL) throws {
    let data = FileHandle.standardInput.readDataToEndOfFile()
    let jobs = try JSONDecoder().decode([Proof].self, from: data)
    guard !jobs.isEmpty, jobs.count <= maxReelScenes, Engine.shared.kernel != nil,
      ZoneTrack.kernel != nil
    else { throw CocoaError(.fileReadCorruptFile) }
    for (i, job) in jobs.enumerated() {
      try autoreleasepool { try job.render(i, in: folder) }
    }
  }

  private func render(_ index: Int, in folder: URL) throws {
    guard let first = grades.first, grades.count <= 4, grades.allSatisfy(Engine.shared.canRender),
      times.count <= 100,
      span > 0, span <= 15.001, start >= 0
    else { throw CocoaError(.fileReadCorruptFile) }
    let asset = AVURLAsset(url: URL(fileURLWithPath: path))
    let engine = Engine.shared
    let layer = zones.flatMap { ZoneTrack(asset, start, span, first, $0) }
    let generator = AVAssetImageGenerator(asset: asset)
    generator.appliesPreferredTrackTransform = true
    let side = magnify == true && times.count == 1 ? 1920 : 480
    generator.maximumSize = CGSize(width: side, height: side)
    generator.requestedTimeToleranceBefore = CMTime(value: 1, timescale: 30)
    generator.requestedTimeToleranceAfter = generator.requestedTimeToleranceBefore
    for (j, t) in times.enumerated() {
      try autoreleasepool {
        guard t.isFinite, t >= 0 else { throw CocoaError(.fileReadCorruptFile) }
        var actual = CMTime.zero
        let original = try generator.copyCGImage(
          at: CMTime(seconds: t, preferredTimescale: 60000), actualTime: &actual)
        let at = actual.seconds.isFinite ? actual.seconds : t
        let source = CIImage(cgImage: original)
        for (k, grade) in grades.enumerated() {
          let base = engine.filter(source, grade.resolved(at: at))
          let result = engine.hideStamp(layer?.apply(base, at) ?? base, stamp)
          guard
            let data = engine.context.jpegRepresentation(
              of: result, colorSpace: engine.space, options: [:])
          else { throw CocoaError(.fileWriteUnknown) }
          try data.write(
            to: folder.appendingPathComponent("\(index)-\(j)-\(k).jpg"),
            options: .withoutOverwriting)
        }
      }
    }
  }
}

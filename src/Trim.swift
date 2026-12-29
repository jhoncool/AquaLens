import AVFoundation
import AppKit
import CoreImage

// Both layers use the same path. Core Image's y axis points up.
private struct CameraPath: Decodable, Sendable {
  let zoom: Double
  let offsets: [[Double]]

  var valid: Bool {
    (1...1.045).contains(zoom) && (2...450).contains(offsets.count)
      && offsets.allSatisfy { $0.count == 3 && $0.allSatisfy { abs($0) <= 0.03 } }
  }

  func apply(_ frame: CIImage, seconds: Double) -> CIImage {
    let rect = frame.extent
    guard seconds.isFinite else { return frame }
    let pos = min(Double(offsets.count - 1), max(0, seconds * 30))
    let i = Int(pos)
    let current = offsets[i], next = offsets[min(i + 1, offsets.count - 1)]
    func offset(_ k: Int) -> Double {
      current[k] + (next[k] - current[k]) * (pos - Double(i))
    }
    let dx = rect.width * offset(0), dy = -rect.height * offset(1)
    let angle = -offset(2)
    let transform = CGAffineTransform(translationX: rect.midX + dx, y: rect.midY + dy)
      .rotated(by: angle).scaledBy(x: zoom, y: zoom)
      .translatedBy(x: -rect.midX, y: -rect.midY)
    return frame.clampedToExtent().transformed(by: transform).cropped(to: rect)
  }
}

private struct CameraOptions: Decodable {
  let cameraPath: CameraPath?
}

// Optional corrections around verified anchors in the full-length path.
// AVFoundation can request frames out of order, so the result depends only on time.
private struct FullMap: Decodable {
  struct Window: Decodable {
    let start, span: Double
    let zones: ZoneGuide
  }
  let tracks: [Window]?
  let wholeTuning: WholeTuning?
}

private final class FullColor: @unchecked Sendable {
  struct Entry {
    let start, end, duration: Double
    let track: ZoneTrack

    func weight(_ time: Double) -> Double {
      guard time >= start, time < end else { return 0 }
      let ramp = min(0.64, (end - start) * 0.45)
      let up = start < 0.001 ? 1 : (time - start) / ramp
      let down = duration - end < 0.001 ? 1 : (end - time) / ramp
      let t = min(1, max(0, min(up, down)))
      return t * t * (3 - 2 * t)
    }
  }

  let entries: [Entry]

  init(_ asset: AVAsset, _ grade: Grade, _ map: FullMap) throws {
    let windows = map.tracks ?? []
    guard windows.count <= 8 else { throw CocoaError(.fileReadCorruptFile) }
    var items = [Entry]()
    for window in windows {
      let t = window.start, end = t + window.span
      guard t >= 0, window.span > 0, window.span <= 12.001,
        end <= asset.duration.seconds + 0.01, (t...end).contains(window.zones.center)
      else { throw CocoaError(.fileReadCorruptFile) }
      if let track = autoreleasepool(invoking: {
        ZoneTrack(asset, t, window.span, grade, window.zones)
      }) {
        items.append(Entry(start: t, end: end, duration: asset.duration.seconds, track: track))
      }
    }
    entries = items
  }

  func render(_ image: CIImage, _ time: Double) -> CIImage {
    let active = entries.compactMap { entry -> (Entry, Double)? in
      let weight = entry.weight(time)
      return weight > 0 ? (entry, weight) : nil
    }
    if active.isEmpty { return image }
    var result = image
    var total = max(0.0, 1.0 - active.reduce(0.0) { $0 + $1.1 })
    for (entry, weight) in active {
      // A dissolve between independent corrections, always from the same base.
      let candidate = entry.track.apply(image, time)
      let fraction = weight / (total + weight)
      result =
        fraction >= 1
        ? candidate
        : result.applyingFilter(
          "CIDissolveTransition",
          parameters: [kCIInputTargetImageKey: candidate, kCIInputTimeKey: fraction])
      total += weight
    }
    return result.cropped(to: image.extent)
  }
}

@main struct Trim {
  static func main() throws {
    let args = CommandLine.arguments
    if args.count == 3 && args[1] == "--proof" {
      try Proof.render(in: URL(fileURLWithPath: args[2], isDirectory: true))
      return
    }
    if args.count == 5 && args[1] == "--full" {
      try fullVideo(args[2], args[3], hevc: args[4] == "hevc")
      return
    }
    guard args.count == 6 else { exit(2) }
    let asset = AVURLAsset(url: URL(fileURLWithPath: args[1]))
    let payload = args[5] == "-" ? FileHandle.standardInput.readDataToEndOfFile() : Data(args[5].utf8)
    var options = try JSONDecoder().decode(Grade.self, from: payload)
    let stamp = options.stamp
    options.stamp = nil
    let grade = options
    let data = try JSONDecoder().decode(CutInfo.self, from: payload)
    let camera = try JSONDecoder().decode(CameraOptions.self, from: payload).cameraPath
    guard camera?.valid != false else { exit(2) }
    let start = Double(args[3])!
    let span = Double(args[4])!
    guard Engine.shared.canRender(grade),
      let session = AVAssetExportSession(
        asset: asset, presetName: AVAssetExportPresetAppleProRes422LPCM)
    else { exit(2) }
    session.outputURL = URL(fileURLWithPath: args[2])
    session.outputFileType = .mov
    session.timeRange = CMTimeRange(
      start: CMTime(seconds: start, preferredTimescale: 60000),
      duration: CMTime(seconds: span, preferredTimescale: 60000))
    let layer = data.zones.flatMap { ZoneTrack(asset, start, span, grade, $0) }
    session.videoComposition = Engine.shared.composition(
      asset,
      local: { image, time in
        let frame = Engine.shared.hideStamp(layer?.apply(image, time) ?? image, stamp)
        return camera?.apply(frame, seconds: time - start) ?? frame
      }
    ) { (grade, 0) }
    let done = DispatchSemaphore(value: 0)
    session.exportAsynchronously { done.signal() }
    done.wait()
    if session.status != .completed { exit(1) }
  }

  // Один непрерывный экспорт по временным меткам исходной видеодорожки.
  private static func fullVideo(_ path: String, _ dest: String, hevc: Bool) throws {
    let asset = AVURLAsset(url: URL(fileURLWithPath: path))
    let data = FileHandle.standardInput.readDataToEndOfFile()
    var correction = try JSONDecoder().decode(Grade.self, from: data)
    let map = try JSONDecoder().decode(FullMap.self, from: data)
    if let tuning = map.wholeTuning {
      guard tuning.valid else { throw CocoaError(.fileReadCorruptFile) }
      correction = tuning.apply(to: correction)
    }
    correction.stamp = nil
    let url = URL(fileURLWithPath: dest)
    guard Engine.shared.canRender(correction), let input = asset.tracks(withMediaType: .video).first
    else { exit(2) }
    let local = try FullColor(asset, correction, map)
    let session = try exportSession(asset, correction, url, hevc: hevc, local: local.render)
    guard let composition = session.videoComposition?.mutableCopy() as? AVMutableVideoComposition
    else { exit(2) }
    composition.sourceTrackIDForFrameTiming = input.trackID
    session.videoComposition = composition
    let done = DispatchSemaphore(value: 0)
    session.exportAsynchronously { done.signal() }
    var last = -1
    while done.wait(timeout: .now() + 0.5) == .timedOut {
      let percent = Int(session.progress * 100)
      if percent != last {
        let line = "Только цвет · Экспорт \(percent)%\n"
        FileHandle.standardOutput.write(Data(line.utf8))
        last = percent
      }
    }
    func dimensions(_ track: AVAssetTrack) -> CGSize {
      let size = track.naturalSize.applying(track.preferredTransform)
      return CGSize(width: abs(size.width).rounded(), height: abs(size.height).rounded())
    }
    let result = AVURLAsset(url: url)
    guard session.status == .completed,
      let rendered = result.tracks(withMediaType: .video).first,
      dimensions(input) == dimensions(rendered)
    else { exit(1) }
    // При переменной частоте размер последнего интервала в контейнере бывает
    // неточным. Если длины разошлись, сверяем время показа всех кадров без декодирования.
    let drift = abs(rendered.timeRange.duration.seconds - input.timeRange.duration.seconds)
    if drift > 0.002 {
      let before = try timestamps(asset, input)
      let after = try timestamps(result, rendered)
      let lastGap = max(
        input.minFrameDuration.seconds, (before.last ?? 0) - (before.dropLast().last ?? 0))
      guard !before.isEmpty, before.count == after.count,
        drift <= min(0.5, lastGap + 0.002),
        zip(before, after).allSatisfy({ abs($0 - $1) < 0.002 })
      else { exit(1) }
    }
  }

  private static func timestamps(_ asset: AVAsset, _ track: AVAssetTrack) throws -> [Double] {
    let reader = try AVAssetReader(asset: asset)
    let output = AVAssetReaderTrackOutput(track: track, outputSettings: nil)
    output.alwaysCopiesSampleData = false
    guard reader.canAdd(output) else { throw CocoaError(.fileReadUnknown) }
    reader.add(output)
    guard reader.startReading() else { throw CocoaError(.fileReadUnknown) }
    var times = [Double]()
    while let buffer = output.copyNextSampleBuffer() {
      // Учитываем сдвиг монтажной таблицы MP4, в том числе задержку кодека.
      let origin = CMSampleBufferGetOutputPresentationTimeStamp(buffer).seconds
      let offset = origin - CMSampleBufferGetPresentationTimeStamp(buffer).seconds
      for i in 0..<buffer.numSamples {
        let time = try buffer.sampleTimingInfo(at: i).presentationTimeStamp.seconds + offset
        guard time.isFinite else { throw CocoaError(.fileReadCorruptFile) }
        times.append(time)
      }
    }
    guard reader.status == .completed else { throw CocoaError(.fileReadUnknown) }
    // При наличии B-кадров декодирование и показ идут в разном порядке.
    return times.sorted()
  }
}

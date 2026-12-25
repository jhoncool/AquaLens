import AVFoundation
import AppKit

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
    var options = try JSONDecoder().decode(Grade.self, from: Data(args[5].utf8))
    let stamp = options.stamp
    options.stamp = nil
    let grade = options
    let data = try JSONDecoder().decode(CutInfo.self, from: Data(args[5].utf8))
    let start = Double(args[3])!
    let span = Double(args[4])!
    guard Engine.shared.kernel != nil,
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
        Engine.shared.hideStamp(layer?.apply(image, time) ?? image, stamp)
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
    var correction = try JSONDecoder().decode(
      Grade.self, from: FileHandle.standardInput.readDataToEndOfFile())
    correction.stamp = nil
    let url = URL(fileURLWithPath: dest)
    guard Engine.shared.kernel != nil, let input = asset.tracks(withMediaType: .video).first
    else { exit(2) }
    let session = try exportSession(asset, correction, url, hevc: hevc)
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

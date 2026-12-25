import AVFoundation
import AppKit

@main struct Trim {
  static func main() throws {
    let args = CommandLine.arguments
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
}

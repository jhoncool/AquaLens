import AVFoundation
import AppKit

enum Failure: LocalizedError {
  case message(String)
  var errorDescription: String? {
    if case .message(let s) = self { return s }
    return nil
  }
}

func exportSession(
  _ asset: AVAsset, _ grade: Grade, _ dest: URL, hevc: Bool = false,
  local: (@Sendable (CIImage, Double) -> CIImage)? = nil
) throws
  -> AVAssetExportSession
{
  guard
    let s = AVAssetExportSession(
      asset: asset,
      presetName: hevc ? AVAssetExportPresetHEVCHighestQuality : AVAssetExportPresetHighestQuality),
    s.supportedFileTypes.contains(.mp4)
  else { throw Failure.message("Экспорт MP4 для этого формата недоступен.") }
  s.outputURL = dest
  s.outputFileType = .mp4
  s.shouldOptimizeForNetworkUse = true
  s.videoComposition = Engine.shared.composition(asset, local: local) { (grade, 0) }
  return s
}
// Создаём временный файл рядом с результатом и заменяем выбранную копию только после успешного экспорта.
func temporaryMovie(_ url: URL) -> URL {
  url.deletingLastPathComponent().appendingPathComponent(".aqualens-\(UUID().uuidString).mp4")
}
func commitMovie(_ tmp: URL, _ final: URL) throws {
  let fm = FileManager.default
  if fm.fileExists(atPath: final.path) {
    _ = try fm.replaceItemAt(final, withItemAt: tmp)
  } else {
    try fm.moveItem(at: tmp, to: final)
  }
}

func sameFile(_ source: URL, _ target: URL) -> Bool {
  let a = source.resolvingSymlinksInPath().standardizedFileURL
  let b = target.resolvingSymlinksInPath().standardizedFileURL
  if a == b { return true }
  let id = try? a.resourceValues(forKeys: [.fileResourceIdentifierKey]).fileResourceIdentifier
  let other = try? b.resourceValues(forKeys: [.fileResourceIdentifierKey]).fileResourceIdentifier
  return id?.isEqual(other) == true
}

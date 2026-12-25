import AVFoundation
import SwiftUI
import UniformTypeIdentifiers

extension Studio {
  // Оба сценария выводят этап работы в stdout. При отмене сохраняем сообщение об остановке.
  func progressPipe(for job: Process) -> Pipe {
    let pipe = Pipe()
    job.standardOutput = pipe
    job.standardError = FileHandle.nullDevice
    pipe.fileHandleForReading.readabilityHandler = { [weak self, weak job] handle in
      let bytes = handle.availableData
      if bytes.isEmpty {
        handle.readabilityHandler = nil
        return
      }
      if let text = String(data: bytes, encoding: .utf8)?.split(separator: "\n").last {
        DispatchQueue.main.async {
          if let job, self?.stopping == false && self?.agentTask === job {
            self?.stage = String(text)
          }
        }
      }
    }
    return pipe
  }

  func onlyColor() {
    guard !editingReel, !analyzing, progress == nil else { return }
    let source: URL
    if let url {
      source = url
    } else {
      let panel = NSOpenPanel()
      panel.title = "Только цвет · выбери одну запись"
      panel.allowedContentTypes = [.movie, .quickTimeMovie, .mpeg4Movie]
      panel.allowsMultipleSelection = false
      guard panel.runModal() == .OK, let choice = panel.url else { return }
      source = choice
    }
    if playing { toggle() }
    let save = NSSavePanel()
    save.title = "Только цвет · сохранить копию"
    save.message =
      "\(agent.label). Вся запись «\(source.lastPathComponent)» с автоматическим цветом. Сохранятся звук, размер кадра и дата в кадре. Сжатие \(hevc ? "HEVC" : "H.264")."
    save.allowedContentTypes = [.mpeg4Movie]
    save.nameFieldStringValue = source.deletingPathExtension().lastPathComponent + "-Color.mp4"
    save.prompt = "Запустить"
    guard save.runModal() == .OK, let target = save.url else { return }
    correctWholeFile(source, target)
  }

  func correctWholeFile(_ source: URL, _ target: URL) {
    guard !editingReel, !analyzing, progress == nil else { return }
    let asset = AVURLAsset(url: source)
    guard asset.isPlayable, asset.duration.seconds.isFinite, asset.duration.seconds > 0,
      !asset.tracks(withMediaType: .video).isEmpty
    else {
      error = "Не удалось открыть исходное видео."
      return
    }
    let protected = [source] + reelFiles + [url].compactMap { $0 }
    guard !protected.contains(where: { sameFile($0, target) }) else {
      error = "Выбери другое имя, чтобы сохранить оригинал."
      return
    }
    let version = SourceVersion(source)
    let tmp = temporaryMovie(target)
    let job = agentProcess(agent)
    let pipe = progressPipe(for: job)
    let trim = Bundle.main.executableURL!.deletingLastPathComponent().appendingPathComponent("Trim")
    let script = Bundle.main.resourceURL!.appendingPathComponent("whole.py")
    job.arguments = [
      "-B", script.path, source.path, String(asset.duration.seconds), tmp.path,
      trim.path, hevc ? "hevc" : "h264",
    ]
    stage = "Только цвет · Подготовка"
    analyzing = true
    result = nil
    job.terminationHandler = { [weak self] proc in
      pipe.fileHandleForReading.readabilityHandler = nil
      DispatchQueue.main.async {
        defer { try? FileManager.default.removeItem(at: tmp) }
        guard let self, self.finishAgent() else { return }
        guard proc.terminationStatus == 0, version == SourceVersion(source) else {
          self.error =
            "Не удалось завершить «\(self.stage)». Проверь видео и доступ к папке. \(self.agent.troubleshooting)"
          return
        }
        do {
          try commitMovie(tmp, target)
          self.result = target
          NSWorkspace.shared.open(target)
        } catch { self.error = error.localizedDescription }
      }
    }
    do {
      try job.run()
      agentTask = job
    } catch {
      pipe.fileHandleForReading.readabilityHandler = nil
      analyzing = false
      self.error = error.localizedDescription
    }
  }
}

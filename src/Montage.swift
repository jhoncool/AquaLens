import AVFoundation
import SwiftUI
import UniformTypeIdentifiers

extension Studio {
  func montage() {
    guard !analyzing, progress == nil else { return }
    if playing { toggle() }
    let panel = NSOpenPanel()
    panel.title = "Автомонтаж до 30 секунд"
    panel.prompt = "Продолжить"
    panel.message =
      "Выбери одно или несколько видео. Pi подберёт цвет заново для каждого. Результат — MP4 1920 × 1080."
    panel.allowedContentTypes = [.movie, .quickTimeMovie, .mpeg4Movie]
    panel.allowsMultipleSelection = true
    guard panel.runModal() == .OK else { return }
    prepareMontage(panel.urls)
  }
  func prepareMontage(_ files: [URL]) {
    guard !files.isEmpty, !analyzing, progress == nil else { return }
    if playing { toggle() }
    var items = [[String: Any]]()
    for file in files {
      let source = AVURLAsset(url: file)
      guard source.isPlayable, source.duration.seconds.isFinite, source.duration.seconds > 0.3,
        !source.tracks(withMediaType: .video).isEmpty
      else {
        error = "Не удалось прочитать видео " + file.lastPathComponent
        return
      }
      items.append([
        "path": file.path, "duration": source.duration.seconds,
        "audio": !source.tracks(withMediaType: .audio).isEmpty,
      ])
    }
    let save = NSSavePanel()
    save.title = "Автомонтаж"
    save.message =
      "Выбрано видео: \(files.count). Pi подберёт цвет для каждого. До 30 секунд · 1920 × 1080."
    let choice = NSPopUpButton(frame: NSRect(x: 0, y: 0, width: 310, height: 28))
    choice.addItems(withTitles: ["Видео и стоп-кадры", "Только видео", "Только стоп-кадры"])
    save.accessoryView = choice
    save.prompt = "Смонтировать"
    save.allowedContentTypes = [.mpeg4Movie]
    save.nameFieldStringValue = "AquaLens-Highlights.mp4"
    guard save.runModal() == .OK, let target = save.url else { return }
    let dest = target.resolvingSymlinksInPath().standardizedFileURL
    let id = try? dest.resourceValues(forKeys: [.fileResourceIdentifierKey]).fileResourceIdentifier
    for source in files + [url].compactMap({ $0 }) {
      let other = try? source.resourceValues(forKeys: [.fileResourceIdentifierKey])
        .fileResourceIdentifier
      guard dest != source.resolvingSymlinksInPath().standardizedFileURL, id?.isEqual(other) != true
      else {
        error = "Выбери другое имя, чтобы сохранить оригинал."
        return
      }
    }
    let tmp = temporaryMovie(target)
    let job = Process()
    let root = FileManager.default.homeDirectoryForCurrentUser.appendingPathComponent(
      "Library/Application Support/AquaLens")
    job.currentDirectoryURL = root
    job.executableURL = root.appendingPathComponent("llm/bin/python")
    let pipe = Pipe()
    job.standardOutput = pipe
    job.standardError = FileHandle.nullDevice
    stage = "Подготовка монтажа…"
    analyzing = true
    result = nil
    pipe.fileHandleForReading.readabilityHandler = { [weak self] handle in
      let bytes = handle.availableData
      if bytes.isEmpty {
        handle.readabilityHandler = nil
        return
      }
      if let text = String(data: bytes, encoding: .utf8)?.split(separator: "\n").last {
        DispatchQueue.main.async { self?.stage = String(text) }
      }
    }
    job.terminationHandler = { [weak self] proc in
      pipe.fileHandleForReading.readabilityHandler = nil
      DispatchQueue.main.async {
        defer { try? FileManager.default.removeItem(at: tmp) }
        guard let self else { return }
        self.analyzing = false
        guard proc.terminationStatus == 0 else {
          self.error =
            "Монтаж прерван на этапе «" + self.stage
            + "». Проверь доступ к файлам, установку агента и место на диске."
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
      let data = try JSONSerialization.data(withJSONObject: items)
      job.arguments = [
        "-B", Bundle.main.resourceURL!.appendingPathComponent("reel.py").path,
        String(decoding: data, as: UTF8.self),
        ["mixed", "video", "photos"][choice.indexOfSelectedItem], tmp.path,
        Bundle.main.executableURL!.deletingLastPathComponent().appendingPathComponent("Trim").path,
      ]
      try job.run()
    } catch {
      pipe.fileHandleForReading.readabilityHandler = nil
      analyzing = false
      self.error = error.localizedDescription
    }
  }
}

import AVFoundation
import SwiftUI
import UniformTypeIdentifiers

struct SourceColonies {
  let version: SourceVersion
  var layers: [Colony]
}

struct WholeSettings: Encodable {
  let tuning: WholeTuning
  let colonies: [Colony]
}

extension Studio {
  func editColor() {
    guard !editingColor, !editingReel, !analyzing else { return }
    cancelPendingImport()
    if reelFiles.isEmpty {
      appendSources(pickSources("Выбери записи для настройки цвета."))
    }
    if !reelFiles.isEmpty { editingColor = true }
  }

  func colonies(for source: URL) -> [Colony] {
    guard let entry = colourSelections[source], entry.version == SourceVersion(source) else { return [] }
    return entry.layers
  }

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
    guard !editingColor, !editingReel, !analyzing else { return }
    cancelPendingImport()
    if reelFiles.isEmpty {
      appendSources(
        pickSources("Выбери одну или несколько записей. Для каждой сохранится отдельная копия."))
    }
    guard let first = reelFiles.first else { return }
    let codec = hevc ? "HEVC" : "H.264"
    let mode = colorLook.isReef ? "\(colorLook.label) · на Mac" : agent.label
    if reelFiles.count == 1 {
      let save = NSSavePanel()
      save.title = "Только цвет"
      save.message =
        "\(mode). Сохраним «\(first.lastPathComponent)» целиком, с исходным размером кадра, звуком и датой в кадре. Сжатие \(codec)."
      save.allowedContentTypes = [.mpeg4Movie]
      save.nameFieldStringValue = first.deletingPathExtension().lastPathComponent + "-Color.mp4"
      save.prompt = "Сохранить копию"
      guard save.runModal() == .OK, let target = save.url else { return }
      correctWholeFile(first, target)
    } else {
      let panel = NSOpenPanel()
      panel.title = "Только цвет · папка для копий"
      panel.message =
        "\(mode). Сохраним видео целиком, по одному MP4 на каждый исходник. Файлов в очереди — \(reelFiles.count). Сжатие \(codec)."
      panel.canChooseFiles = false
      panel.canChooseDirectories = true
      panel.canCreateDirectories = true
      panel.allowsMultipleSelection = false
      panel.prompt = "Сохранить копии"
      guard panel.runModal() == .OK, let folder = panel.url else { return }
      correctBatch(in: folder)
    }
  }

  // Одинаковые имена исходников из разных папок получают разные имена.
  // При пакетном сохранении замена существующего файла никогда не разрешена.
  static func colorDestinations(_ files: [URL], in folder: URL) -> [URL] {
    var reserved = Set<String>()
    return files.map { input in
      let base = input.deletingPathExtension().lastPathComponent + "-Color"
      var number = 1
      while true {
        let name = base + (number == 1 ? "" : "-\(number)") + ".mp4"
        let target = folder.appendingPathComponent(name)
        if reserved.insert(name.precomposedStringWithCanonicalMapping.lowercased()).inserted,
          !FileManager.default.fileExists(atPath: target.path)
        {
          return target
        }
        number += 1
      }
    }
  }

  func correctWholeFile(_ source: URL, _ target: URL) {
    guard !editingColor, !editingReel, !analyzing else { return }
    guard !([source] + reelFiles).contains(where: { sameFile($0, target) }) else {
      error = "Выбери другое имя, чтобы сохранить оригинал."
      return
    }
    outputs = []
    expectedOutputs = 1
    runColor([ColorJob(source, target)], index: 0, allowReplace: true)
  }

  func correctBatch(in folder: URL) {
    guard !editingReel, !analyzing, !reelFiles.isEmpty else { return }
    let targets = Self.colorDestinations(reelFiles, in: folder)
    let jobs = zip(reelFiles, targets).map { ColorJob($0, $1) }
    outputs = []
    expectedOutputs = jobs.count
    runColor(jobs, index: 0, allowReplace: false)
  }

  private struct ColorJob {
    let source: URL
    let target: URL
    let version: SourceVersion
    init(_ source: URL, _ target: URL) {
      self.source = source
      self.target = target
      version = SourceVersion(source)
    }
  }

  private func runColor(_ jobs: [ColorJob], index: Int, allowReplace: Bool) {
    let item = jobs[index]
    let source = item.source
    let asset = AVURLAsset(url: source)
    guard item.version == SourceVersion(source), asset.isPlayable, asset.duration.seconds.isFinite,
      asset.duration.seconds > 0, !asset.tracks(withMediaType: .video).isEmpty
    else {
      error = "Не удалось прочитать «\(source.lastPathComponent)». Проверь исходный файл."
      return
    }
    let tmp = temporaryMovie(item.target)
    let job = agentProcess(agent)
    let troubleshooting = colorLook.isReef
      ? "Проверь установку Python и FFmpeg в папке агента." : agent.troubleshooting
    let pipe = progressPipe(for: job)
    let trim = Bundle.main.executableURL!.deletingLastPathComponent().appendingPathComponent("Trim")
    let script = Bundle.main.resourceURL!.appendingPathComponent("whole.py")
    job.arguments = [
      "-B", script.path, source.path, String(asset.duration.seconds), tmp.path,
      trim.path, hevc ? "hevc" : "h264", colorLook.rawValue, "--settings",
    ]
    activity =
      jobs.count > 1
      ? "Файл \(index+1) из \(jobs.count) · \(source.lastPathComponent)" : source.lastPathComponent
    stage = "Только цвет · Подготовка"
    analyzing = true
    job.terminationHandler = { [weak self] proc in
      pipe.fileHandleForReading.readabilityHandler = nil
      DispatchQueue.main.async {
        defer { try? FileManager.default.removeItem(at: tmp) }
        guard let self, self.finishAgent() else { return }
        guard proc.terminationStatus == 0, item.version == SourceVersion(source) else {
          self.error =
            "Не удалось обработать «\(source.lastPathComponent)». Проверь видео и доступ к папке. \(troubleshooting)"
          return
        }
        do {
          if allowReplace {
            try commitMovie(tmp, item.target)
          } else {
            try FileManager.default.moveItem(at: tmp, to: item.target)
          }
          self.outputs.append(item.target)
          if index + 1 < jobs.count {
            self.runColor(jobs, index: index + 1, allowReplace: false)
          } else if jobs.count == 1 {
            NSWorkspace.shared.open(item.target)
          }
        } catch { self.error = error.localizedDescription }
      }
    }
    do {
      // A full set of colony tracks can exceed both argv and pipe buffers.
      let settings = WholeSettings(tuning: tuning, colonies: colonies(for: source))
      let url = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
      try JSONEncoder().encode(settings).write(to: url, options: .withoutOverwriting)
      defer { try? FileManager.default.removeItem(at: url) }
      let input = try FileHandle(forReadingFrom: url)
      defer { try? input.close() }
      job.standardInput = input
      try job.run()
      agentTask = job
    } catch {
      pipe.fileHandleForReading.readabilityHandler = nil
      analyzing = false
      self.error = error.localizedDescription
    }
  }
}

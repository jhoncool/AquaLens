import AVFoundation
import SwiftUI
import UniformTypeIdentifiers

struct SourceColonies {
  let version: SourceVersion
  var layers: [Colony]
}

// Use source time only. A saved plan can contribute colour decisions, never
// paths, playback speed, approval to launch another app, or a list of cuts.
struct WholeScene: Codable, Equatable {
  var start, span, center: Double
  var title, focus: String
  var subject: String?
  var box, reef: [Double]
  var accent: String?
  var actors: [Actor]?
  var habitat: String?
  var layers: [ColorPart]?
  var turtleLook: TurtleLook?
  var grade: Grade?
  var detailMix: DetailMix?
  var colorLocked: Bool?
  var analyzed: Bool?

  var end: Double { start + span }
  var canGradeTurtle: Bool {
    focus == "single" && box.count == 4 && (actors?.count ?? 0) <= 1 && (grade?.amount ?? 1) > 0
  }
  var showsTurtleLooks: Bool {
    canGradeTurtle && (turtleLook != nil || [title, subject ?? "", actors?.first?.name ?? ""].contains {
      $0.localizedCaseInsensitiveContains("черепах") || $0.localizedCaseInsensitiveContains("turtle")
    })
  }

  init(_ cut: ReelProposal.Cut) {
    start = cut.start
    span = cut.span
    center = min(cut.start + cut.span, max(cut.start, cut.center))
    title = cut.title
    subject = cut.subject
    focus = cut.focus
    box = cut.box
    reef = cut.reef
    accent = cut.accent
    actors = cut.actors
    habitat = cut.habitat
    layers = cut.layers
    turtleLook = cut.turtleLook
    grade = cut.grade
    detailMix = cut.detailMix
    colorLocked = cut.colorLocked
  }

  init(at time: Double, box: [Double], duration: Double, cuts: [Double]) {
    start = max(0, time-6, cuts.last(where: { $0 <= time }) ?? 0)
    span = min(duration, time+6, cuts.first(where: { $0 > time }) ?? duration) - start
    center = time
    title = "Черепаха"
    focus = "single"
    self.box = box
    reef = []
    actors = [Actor(name: title, box: box, palette: "natural", accent: "neutral",
                    confidence: 45, strength: 0.825)]
    turtleLook = .shell
  }

  func guide(_ tuning: WholeTuning, reefLook: Grade.ReefLook?) -> ZoneGuide {
    ZoneGuide(focus: focus, accent: accent, box: box, reef: reef, center: center,
      subjectPower: tuning.fauna * tuning.amount,
      reefPower: reefLook == nil ? tuning.reef * tuning.amount : 0, actors: actors,
      habitat: habitat, layers: layers,
      turtleLook: canGradeTurtle && (actors?.first?.strength ?? 1) > 0 ? turtleLook : nil)
  }
}

struct SourceScenes {
  let version: SourceVersion
  var scenes: [WholeScene]
  var inspected: ColorLook?
  var measured: Grade?
  var cuts: [Double] = []

  func index(at time: Double) -> Int? {
    scenes.indices.filter { scenes[$0].start <= time && time < scenes[$0].end }
      .min { abs(scenes[$0].center-time) < abs(scenes[$1].center-time) }
  }
}

struct WholeInspection: Decodable {
  let grade: Grade
  let scenes: [WholeScene]
  let cuts: [Double]
}

struct WholeSettings: Encodable {
  let tuning: WholeTuning
  let colonies: [Colony]
  let scenes: [WholeScene]
  let measured: Grade?
  let inspected, analysis, adaptive, zones: Bool
  let review, launchResolve: Bool
  let studio: FinishingOptions
  let manualMovie: String
  let returnScenes = !AutoEdition.batch
}

extension Studio {
  func wholePreviewGrade(_ shot: WholeScene?, base: Grade, colonies: [Colony], details: Bool) -> Grade {
    let options = ReelOptions(zones: wholeZones, adaptive: wholeAdaptive, subjectPower: tuning.fauna,
      reefPower: tuning.reef, reefLook: Grade.ReefLook(rawValue: colorLook.rawValue),
      detailMix: tuning.mix)
    var input = tuning.apply(to: shot?.grade ?? base)
    input.stamp = nil
    if !colonies.isEmpty { input.colonies = colonies }
    var result = options.previewGrade(input, habitat: shot?.habitat, details: shot?.detailMix, result: true)
    if !details { result.detailMix = nil; result.colonies = nil }
    return result
  }

  func scenes(for source: URL) -> SourceScenes {
    let version = SourceVersion(source)
    if var saved = colourScenes[source], saved.version == version {
      // A change of look keeps explicit masks, but not a prior base curve.
      if let inspected = saved.inspected, inspected != colorLook {
        for i in saved.scenes.indices where saved.scenes[i].analyzed == true {
          saved.scenes[i].grade = nil
        }
      }
      return saved
    }
    var result = SourceScenes(version: version, scenes: [])
    if let index = reelFiles.firstIndex(of: source), sourceVersions.indices.contains(index),
      sourceVersions[index] == version, let proposal, reel.grade, reel.zones {
      result.scenes = proposal.shots.filter { $0.source == index && !$0.photo }
        .map(WholeScene.init).sorted { $0.start < $1.start }
    }
    return result
  }

  func wholeSettings(for source: URL, target: URL, last: Bool = true, preview: Bool = false) -> WholeSettings {
    let selection = scenes(for: source)
    let inspected = selection.inspected == colorLook
    return WholeSettings(tuning: tuning, colonies: colonies(for: source),
      scenes: selection.scenes, measured: inspected ? selection.measured : nil,
      inspected: inspected, analysis: wholeAnalysis, adaptive: wholeAdaptive, zones: wholeZones,
      review: tuning.amount > 0,
      launchResolve: launchResolve && !preview,
      studio: finishingOptions(compare: wholeReview, last: last, preview: preview),
      manualMovie: target.lastPathComponent)
  }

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
    let note = tuning.amount > 0
      ? " Для экспорта нужен DaVinci Resolve. Пробы и отчёт сохранятся рядом в папке «· AquaLens»." : ""
    if reelFiles.count == 1 {
      let save = NSSavePanel()
      save.title = "Только цвет"
      save.message =
        "\(mode). Сохраним «\(first.lastPathComponent)» целиком, с исходным размером кадра, звуком и датой в кадре. Сжатие \(codec).\(note)"
      save.allowedContentTypes = [.mpeg4Movie]
      save.nameFieldStringValue = first.deletingPathExtension().lastPathComponent + "-Color.mp4"
      save.prompt = "Сохранить копию"
      guard save.runModal() == .OK, let target = save.url else { return }
      correctWholeFile(first, target)
    } else {
      let panel = NSOpenPanel()
      panel.title = "Только цвет · папка для копий"
      panel.message =
        "\(mode). Сохраним видео целиком, по одному MP4 на каждый исходник. Файлов в очереди — \(reelFiles.count). Сжатие \(codec).\(note)"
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
    let targetVersion: SourceVersion
    init(_ source: URL, _ target: URL) {
      self.source = source
      self.target = target
      version = SourceVersion(source)
      targetVersion = SourceVersion(target)
    }
  }

  private func runColor(_ jobs: [ColorJob], index: Int, allowReplace: Bool, preview: Bool = false) {
    let item = jobs[index]
    let source = item.source
    guard preview || item.targetVersion == SourceVersion(item.target) else {
      presentError("Файл назначения изменился. Выбери место для новой копии.")
      return
    }
    let asset = AVURLAsset(url: source)
    guard item.version == SourceVersion(source), asset.isPlayable, asset.duration.seconds.isFinite,
      asset.duration.seconds > 0, !asset.tracks(withMediaType: .video).isEmpty
    else {
      error = "Не удалось прочитать «\(source.lastPathComponent)». Проверь исходный файл."
      return
    }
    let settings = wholeSettings(for: source, target: item.target, last: index + 1 == jobs.count, preview: preview)
    retryFinish = nil
    let output: MontageOutput?
    do {
      output = settings.review
        ? try MontageOutput(destination: item.target, automatic: false, launchResolve: launchResolve)
        : nil
    } catch {
      self.error = "Не удалось создать папку для проб цвета. " + error.localizedDescription
      return
    }
    let tmp = output?.movie ?? temporaryMovie(item.target)
    let cache = tmp.appendingPathExtension("scenes")
    let look = colorLook
    let job = agentProcess(colorLook.isReef ? .qwen : agent)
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
        defer {
          if proc.terminationStatus == 0, let output, !preview, let url = output.keepVerifiedMovie() {
            self?.presentError("Готовое видео сохранено в папке проекта. " + url.path)
          } else { try? FileManager.default.removeItem(at: tmp) }
          if settings.returnScenes { try? FileManager.default.removeItem(at: cache) }
        }
        guard let self, self.finishAgent() else { return }
        if settings.returnScenes, item.version == SourceVersion(source),
          let data = try? Data(contentsOf: cache),
          let analysis = try? JSONDecoder().decode(WholeInspection.self, from: data) {
          self.colourScenes[source] = SourceScenes(version: item.version, scenes: analysis.scenes,
            inspected: look, measured: analysis.grade, cuts: analysis.cuts)
        }
        if proc.terminationStatus != 0, let output,
          self.pausedFinish(in: output.directory, retry: { [weak self] draft in
            self?.runColor(jobs, index: index, allowReplace: allowReplace, preview: draft)
          }) { return }
        guard proc.terminationStatus == 0, item.version == SourceVersion(source) else {
          self.error =
            "Не удалось обработать «\(source.lastPathComponent)». Проверь видео и доступ к папке. \(troubleshooting)"
          return
        }
        if preview, let output {
          self.showLocalPreview(output.directory)
          return
        }
        guard item.targetVersion == SourceVersion(item.target) else {
          self.presentError("Файл назначения изменился во время экспорта.")
          return
        }
        do {
          if allowReplace {
            try commitMovie(tmp, item.target)
          } else {
            try FileManager.default.moveItem(at: tmp, to: item.target)
          }
          if let output {
            self.readMontageResult(in: output.directory)
          } else {
            self.colorReport = nil
            self.finishStatus = "Экспорт в AquaLens · Без дополнительных проб"
          }
          if jobs.count > 1 {
            self.finishStatus = item.target.lastPathComponent + " · " + self.finishStatus
          }
          self.outputs.append(item.target)
          AutoEdition.log("Готово · " + item.target.path + " · " + self.finishStatus)
          if index + 1 < jobs.count {
            self.runColor(jobs, index: index + 1, allowReplace: false)
          } else if AutoEdition.batch {
            DispatchQueue.main.async { exit(0) }
          } else if jobs.count == 1 {
            NSWorkspace.shared.open(item.target)
          }
        } catch { self.error = error.localizedDescription }
      }
    }
    do {
      // A full set of colony tracks can exceed both argv and pipe buffers.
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

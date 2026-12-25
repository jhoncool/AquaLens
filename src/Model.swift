import AVFoundation
import SwiftUI
import UniformTypeIdentifiers

enum AnalysisAgent: String, Codable {
  case qwen
  case astra = "gpt-6.3-astra"

  var label: String { self == .qwen ? "Qwen · на Mac" : "GPT-6.3 Astra · облако" }
  var troubleshooting: String {
    self == .qwen
      ? "Проверь локального агента и свободную память."
      : "Проверь интернет, Codex CLI, вход через codex login и лимит Astra. Можно выбрать Qwen."
  }
}

// Выбор относится только к текущему запуску. Документы не меняют маршрут анализа.
func agentProcess(_ agent: AnalysisAgent) -> Process {
  let custom = UserDefaults.standard.string(forKey: "AgentDirectory")
  let root: URL
  if let custom, custom.hasPrefix("/") {
    root = URL(fileURLWithPath: custom, isDirectory: true)
  } else {
    root = FileManager.default.homeDirectoryForCurrentUser.appendingPathComponent(
      "Library/Application Support/AquaLens")
  }
  let job = Process()
  job.executableURL = root.appendingPathComponent("llm/bin/python")
  job.currentDirectoryURL = root
  var environment = ProcessInfo.processInfo.environment
  environment["AQUALENS_AGENT_DIR"] = root.path
  environment["AQUALENS_AGENT"] = agent.rawValue
  environment["AQUALENS_CODEX_CLI"] = UserDefaults.standard.string(forKey: "CodexCLIPath")
  environment["PYTHONDONTWRITEBYTECODE"] = "1"
  job.environment = environment
  return job
}

enum Profile: String, CaseIterable {
  case shallow = "Снорклинг"
  case medium = "Фридайвинг"
  case deep = "Дайвинг"
  var grade: Grade {
    switch self {
    case .shallow: return .snorkel
    case .medium: return .free
    case .deep: return .dive
    }
  }
  var symbol: String {
    switch self {
    case .shallow: return "sun.max"
    case .medium: return "water.waves"
    case .deep: return "arrow.down.to.line"
    }
  }
}

final class StateBox: @unchecked Sendable {
  private let lock = NSLock()
  private var value: (Grade, Double) = (.dive, 0.5)
  func set(_ grade: Grade, _ position: Double) {
    lock.lock()
    value = (grade, position)
    lock.unlock()
  }
  func read() -> (Grade, Double) {
    lock.lock()
    defer { lock.unlock() }
    return value
  }
}
@MainActor final class Studio: ObservableObject {
  @Published var agent: AnalysisAgent = .qwen
  var analyzeOnOpen: Bool { automatic && agent == .qwen }
  func chooseAgent(_ next: AnalysisAgent) {
    guard next != agent, !analyzing, progress == nil else { return }
    if next == .astra {
      let alert = NSAlert()
      alert.messageText = "Использовать GPT-6.3 Astra через Codex CLI?"
      alert.informativeText = """
        При запуске анализа в OpenAI передаются уменьшенные кадры, замеры, описания сцен и пожелания. На кадрах могут быть лица и дата съёмки. Видео и звук целиком остаются на Mac.

        Запросы расходуют лимит Codex. Для полного плана нужно от пяти запросов. Автокоррекция при открытии приостановлена. При следующем запуске снова будет выбран локальный Qwen.
        """
      alert.addButton(withTitle: "Выбрать Astra")
      alert.addButton(withTitle: "Отмена")
      guard alert.runModal() == .alertFirstButtonReturn else { return }
    }
    agent = next
  }
  @Published var stamp = UserDefaults.standard.string(forKey: "stampMode") ?? "crop" {
    didSet {
      UserDefaults.standard.set(stamp, forKey: "stampMode")
      result = nil
      refresh()
    }
  }
  @Published var hevc = (UserDefaults.standard.object(forKey: "hevc") as? Bool) ?? true {
    didSet { UserDefaults.standard.set(hevc, forKey: "hevc") }
  }
  @Published var adaptiveColor = true {
    didSet {
      result = nil
      refresh()
    }
  }
  var exportGrade: Grade {
    var copy = grade
    copy.stamp = stamp
    if !adaptiveColor { copy.curve = nil }
    return copy
  }
  var savedReel: ReelOptions?
  var sourceVersions: [SourceVersion] = []
  @Published var proposal: ReelProposal?
  @Published var showReport = false
  @Published var preview: PreviewSelection?
  @Published var limitAgent = false { didSet { if oldValue != limitAgent { discardPlan() } } }
  @Published var reel = ReelOptions() {
    didSet { if oldValue.prompt != reel.prompt || oldValue.calm != reel.calm { discardPlan() } }
  }
  @Published var lengthText = "30" {
    didSet { if limitAgent && oldValue != lengthText { discardPlan() } }
  }
  var validSeconds: Int? {
    guard let n = Int(lengthText), (5...180).contains(n) else { return nil }
    return n
  }
  @Published var reelFiles: [URL] = [] { didSet { if oldValue != reelFiles { discardPlan() } } }
  @Published var editingReel = false
  @Published var reelError = ""
  let player = AVPlayer()
  @Published var stage = ""
  @Published var stopping = false
  var agentTask: Process?
  var quitAfterStop = false
  func stopAgent() {
    guard let agentTask, !stopping else { return }
    stopping = true
    stage = "Остановка агента…"
    if agentTask.isRunning { agentTask.terminate() }
  }
  func finishAgent() -> Bool {
    let cancelled = stopping
    agentTask = nil
    analyzing = false
    stopping = false
    if quitAfterStop {
      quitAfterStop = false
      DispatchQueue.main.async { NSApp.terminate(nil) }
    }
    return !cancelled
  }
  @Published var analyzing = false
  @Published var suggestion = ""
  @Published var automatic = UserDefaults.standard.bool(forKey: "autoPi") {
    didSet { UserDefaults.standard.set(automatic, forKey: "autoPi") }
  }
  @Published var previous: (Profile, Grade)?
  func undoPi() {
    if let old = previous {
      profile = old.0
      grade = old.1
    }
    previous = nil
    suggestion = ""
  }
  struct Advice: Decodable {
    let profile: String, reason: String
    let curve: [GradeKey]?
    let light: SceneLight?
    let amount, warmth, water, contrast, detail, exposure: Double
  }
  func analyze() {
    guard !editingReel else { return }
    guard let url, !analyzing, progress == nil else { return }
    if playing { toggle() }
    let job = agentProcess(agent)
    job.arguments = [
      Bundle.main.resourceURL!.appendingPathComponent("analyze.py").path, url.path,
      String(duration),
    ]
    let pipe = Pipe()
    job.standardOutput = pipe
    job.standardError = FileHandle.nullDevice
    stage = "\(agent.label) · Анализ кадров…"
    analyzing = true
    // Длинная кривая может превысить буфер Pipe. Читаем параллельно с анализом.
    do {
      try job.run()
      agentTask = job
    } catch {
      analyzing = false
      self.error = error.localizedDescription
      return
    }
    DispatchQueue.global(qos: .userInitiated).async { [weak self] in
      let data = pipe.fileHandleForReading.readDataToEndOfFile()
      job.waitUntilExit()
      let advice = try? JSONDecoder().decode(Advice.self, from: data)
      DispatchQueue.main.async {
        guard let self else { return }
        guard self.finishAgent() else { return }
        guard self.url == url else { return }
        guard job.terminationStatus == 0, let d = advice else {
          self.error =
            "Агент не вернул настройки. \(self.agent.troubleshooting) Текущая коррекция сохранена."
          return
        }
        self.previous = (self.profile, self.grade)
        self.profile = d.profile == "deep" ? .deep : (d.profile == "medium" ? .medium : .shallow)
        self.grade = Grade(
          amount: d.amount, warmth: d.warmth, water: d.water, contrast: d.contrast,
          detail: d.detail, exposure: d.exposure, curve: d.curve, light: d.light)
        self.suggestion = d.reason
        self.viewMode = 1
      }
    }
  }
  @Published var dropping = false
  private let box = StateBox()
  @Published var grade = Grade.dive {
    didSet {
      result = nil
      refresh()
    }
  }
  @Published var profile = Profile.deep
  @Published var position = 0.50 { didSet { refresh() } }
  @Published var viewMode = 1 { didSet { refresh() } }
  @Published var url: URL?
  @Published var info = ""
  @Published var aspect = 16.0 / 9
  @Published var time = 0.0
  @Published var duration = 0.0
  @Published var playing = false
  @Published var progress: Double?
  @Published var result: URL?
  @Published var error: String?
  @Published var muted = false { didSet { player.isMuted = muted } }
  private var asset: AVAsset?
  private var observer: Any?
  private var endToken: Any?
  private var status: NSKeyValueObservation?
  private var writer: AVAssetExportSession?
  private var timer: Timer?
  private var update: DispatchWorkItem?
  private var resume = false

  func choose() {
    guard !editingReel else { return }
    guard progress == nil, !analyzing else { return }
    let panel = NSOpenPanel()
    panel.allowedContentTypes = [.movie, .mpeg4Movie, .quickTimeMovie]
    panel.allowsMultipleSelection = true
    panel.message =
      "Один ролик откроется в редакторе, несколько — в автомонтаже. Выделяй файлы с ⌘ или ⇧."
    if panel.runModal() == .OK { openFiles(panel.urls) }
  }
  func openFiles(_ files: [URL]) {
    guard !analyzing, progress == nil, let first = files.first else { return }
    if files.count == 1 { load(first) } else { prepareMontage(files) }
  }
  func receiveDrop(_ providers: [NSItemProvider]) {
    let group = DispatchGroup()
    var files = [URL?](repeating: nil, count: providers.count)
    for (index, provider) in providers.enumerated() {
      group.enter()
      provider.loadDataRepresentation(forTypeIdentifier: UTType.fileURL.identifier) { data, _ in
        let file = data.flatMap { URL(dataRepresentation: $0, relativeTo: nil) }
        DispatchQueue.main.async {
          if let file, file.isFileURL { files[index] = file }
          group.leave()
        }
      }
    }
    group.notify(queue: .main) { [weak self] in
      let urls = files.compactMap { $0 }
      guard urls.count == providers.count else {
        self?.error =
          "Не удалось получить все файлы из Finder. Попробуй выбрать их через «Открыть»."
        return
      }
      self?.openFiles(urls)
    }
  }
  func load(_ file: URL) {
    guard progress == nil, !analyzing else { return }
    let a = AVURLAsset(url: file)
    guard a.isPlayable, a.duration.seconds.isFinite, a.duration.seconds > 0,
      let v = a.tracks(withMediaType: .video).first
    else {
      error = "Не удалось открыть ролик. Выбери локальный файл MP4 или MOV."
      return
    }
    guard Engine.shared.kernel != nil else {
      error = "На этом Mac не удалось запустить фильтр Core Image."
      return
    }
    player.pause()
    if let observer { player.removeTimeObserver(observer) }
    if let endToken { NotificationCenter.default.removeObserver(endToken) }
    status = nil
    player.replaceCurrentItem(with: nil)
    previous = nil
    suggestion = ""
    discardPlan()
    asset = a
    grade.curve = nil
    grade.light = nil
    url = file
    time = 0
    duration = a.duration.seconds
    playing = false
    result = nil
    let size = v.naturalSize.applying(v.preferredTransform)
    aspect = abs(size.width / size.height)
    let fps = String(format: "%.2f", v.nominalFrameRate).replacingOccurrences(of: ".00", with: "")
    info = "\(Int(abs(size.width))) × \(Int(abs(size.height)))   ·   \(fps) кадр/с"
    box.set(exportGrade, split)
    let item = AVPlayerItem(asset: a)
    item.videoComposition = Engine.shared.composition(a) { [box] in box.read() }
    status = item.observe(\.status, options: [.new]) { [weak self] it, _ in
      if it.status == .failed {
        let message = it.error?.localizedDescription ?? "Не удалось воспроизвести видео"
        DispatchQueue.main.async { self?.error = message }
      }
    }
    player.replaceCurrentItem(with: item)
    endToken = NotificationCenter.default.addObserver(
      forName: .AVPlayerItemDidPlayToEndTime, object: item, queue: .main
    ) { [weak self] _ in
      Task { @MainActor in
        self?.playing = false
        self?.seek(0)
      }
    }
    observer = player.addPeriodicTimeObserver(
      forInterval: CMTime(value: 1, timescale: 15), queue: .main
    ) { [weak self] t in
      Task { @MainActor in if let self, self.playing, t.seconds.isFinite { self.time = t.seconds } }
    }
    if analyzeOnOpen { analyze() }
  }

  var split: Double { viewMode == 1 ? position : (viewMode == 0 ? 1 : 0) }
  func refresh() {
    box.set(exportGrade, split)
    guard !playing, let item = player.currentItem else { return }
    update?.cancel()
    let action = DispatchWorkItem { [weak item] in
      if let c = item?.videoComposition?.mutableCopy() as? AVMutableVideoComposition {
        item?.videoComposition = c
      }
    }
    update = action
    DispatchQueue.main.asyncAfter(deadline: .now() + 0.025, execute: action)
  }
  func setProfile(_ p: Profile) {
    profile = p
    grade = p.grade
  }
  func toggle() {
    guard url != nil, progress == nil else { return }
    if playing { player.pause() } else { player.play() }
    playing.toggle()
  }
  func seek(_ t: Double) {
    time = min(duration, max(0, t))
    player.seek(
      to: CMTime(seconds: min(time, max(0, duration - 0.02)), preferredTimescale: 60000),
      toleranceBefore: .zero, toleranceAfter: .zero)
  }
  func dragTime(_ active: Bool) {
    if active {
      resume = playing
      if playing { toggle() }
    } else if resume {
      resume = false
      toggle()
    }
  }
  func cancel() { writer?.cancelExport() }
  func save() {
    guard !editingReel else { return }
    guard !analyzing, writer == nil, let asset, let url else { return }
    if playing { toggle() }
    let panel = NSSavePanel()
    panel.allowedContentTypes = [.mpeg4Movie]
    panel.nameFieldStringValue = url.deletingPathExtension().lastPathComponent + "-AquaLens.mp4"
    panel.title = "Сохранить обработанное видео"
    guard panel.runModal() == .OK, let target = panel.url else { return }
    guard !sameFile(url, target) else {
      error = "Выбери другое имя, чтобы сохранить оригинал."
      return
    }
    let tmp = temporaryMovie(target)
    do {
      let session = try exportSession(asset, exportGrade, tmp, hevc: hevc)
      progress = 0
      result = nil
      writer = session
      timer = Timer.scheduledTimer(withTimeInterval: 0.2, repeats: true) { [weak self] _ in
        Task { @MainActor in if let self, let s = self.writer { self.progress = Double(s.progress) }
        }
      }
      session.exportAsynchronously { [weak self] in
        DispatchQueue.main.async {
          guard let self, let session = self.writer else { return }
          self.timer?.invalidate()
          self.writer = nil
          self.progress = nil
          defer { try? FileManager.default.removeItem(at: tmp) }
          if session.status == .completed {
            do {
              try commitMovie(tmp, target)
              self.result = target
            } catch { self.error = error.localizedDescription }
          } else if session.status != .cancelled {
            self.error = session.error?.localizedDescription ?? "Экспорт прерван"
          }
        }
      }
    } catch { self.error = error.localizedDescription }
  }
}

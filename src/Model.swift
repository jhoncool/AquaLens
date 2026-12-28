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

enum ColorLook: String, CaseIterable {
  case automatic, gentle, vivid, reefSoft, reefVivid

  var isReef: Bool { self == .reefSoft || self == .reefVivid }

  var label: String {
    switch self {
    case .automatic: return "Автоматически"
    case .gentle: return "Мягче"
    case .vivid: return "Насыщеннее"
    case .reefSoft: return "Риф · мягкий"
    case .reefVivid: return "Риф · красочный"
    }
  }
}

@MainActor final class Studio: ObservableObject {
  @Published var colorLook: ColorLook = .reefVivid
  @Published var agent: AnalysisAgent = .qwen
  func chooseAgent(_ next: AnalysisAgent) {
    guard next != agent, !analyzing else { return }
    if next == .astra {
      let alert = NSAlert()
      alert.messageText = "Использовать GPT-6.3 Astra через Codex CLI?"
      alert.informativeText = """
        При запуске анализа в OpenAI передаются уменьшенные кадры, замеры, описания сцен и пожелания. На кадрах могут быть лица и дата съёмки. Видео и звук целиком остаются на Mac.

        Запросы расходуют лимит Codex. Для полного плана нужно от пяти запросов. При следующем запуске снова будет выбран локальный Qwen.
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
    }
  }
  @Published var hevc = (UserDefaults.standard.object(forKey: "hevc") as? Bool) ?? true {
    didSet { UserDefaults.standard.set(hevc, forKey: "hevc") }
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
  // Импорт только меняет список. Ни количество файлов, ни перетаскивание
  // не определяют режим и не дают согласия на запуск агента.
  @Published var reelFiles: [URL] = [] {
    didSet {
      if oldValue != reelFiles {
        discardPlan()
        outputs = []
      }
    }
  }
  @Published var editingReel = false
  @Published var reelError = ""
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
  @Published var dropping = false
  @Published var error: String?
  @Published var activity = ""
  @Published var outputs: [URL] = []
  @Published var expectedOutputs = 0

  func choose() {
    guard !editingReel, !analyzing else { return }
    openFiles(pickSources())
  }

  func openFiles(_ files: [URL]) {
    guard !editingReel, !analyzing else { return }
    appendSources(files)
  }

  func appendSources(_ files: [URL]) {
    guard !analyzing, !files.isEmpty else { return }
    var unique = Set(reelFiles.map { $0.resolvingSymlinksInPath().standardizedFileURL })
    var next = reelFiles
    for file in files {
      // Основные расширения работают и без доступного каталога Launch Services.
      let ext = file.pathExtension.lowercased()
      let resolved = file.resolvingSymlinksInPath().standardizedFileURL
      guard file.isFileURL,
        (try? resolved.resourceValues(forKeys: [.isRegularFileKey]).isRegularFile) == true,
        ["mp4", "mov", "m4v"].contains(ext)
          || UTType(filenameExtension: ext)?.conforms(to: .movie) == true
      else {
        let message = "Выбери видео с диска, например MP4 или MOV."
        if editingReel { reelError = message } else { error = message }
        return
      }
      if unique.insert(resolved).inserted {
        next.append(file)
      }
    }
    if next != reelFiles { reelFiles = next }
  }

  func presentError(_ message: String) {
    if editingReel { reelError = message } else { error = message }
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
          "Не удалось получить все файлы из Finder. Попробуй выбрать их через «Выбрать видео»."
        return
      }
      self?.openFiles(urls)
    }
  }
}

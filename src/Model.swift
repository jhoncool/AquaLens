import AVFoundation
import ApplicationServices
import SwiftUI
import UniformTypeIdentifiers

// Attach to the active sheet as well as the main window. A parent alert
// cannot receive input while the montage sheet is presented.
struct StudioAlert: ViewModifier {
  @ObservedObject var s: Studio
  let inMontage: Bool

  func body(content: Content) -> some View {
    content.alert("AquaLens", isPresented: Binding(
      get: { s.editingReel == inMontage && s.error != nil },
      set: { if !$0 { s.error = nil; s.retryFinish = nil; s.bestPreview = nil } }
    )) {
      if let preview = s.bestPreview {
        Button("Открыть сохранённую пробу") { NSWorkspace.shared.open(preview) }
      }
      if let retry = s.retryFinish {
        Button("Повторить экспорт") { DispatchQueue.main.async { retry(false) } }
        Button("Локальная проба") { DispatchQueue.main.async { retry(true) } }
      }
      Button("OK", role: .cancel) {}
    } message: {
      Text(s.error ?? "")
    }
  }
}

// The bundle enables automatic import. A saved document or model reply cannot enable it.
enum AutoEdition {
  static let name = Bundle.main.object(forInfoDictionaryKey: "CFBundleName") as? String ?? "AquaLens"
  static let enabled = Bundle.main.object(forInfoDictionaryKey: "AquaLensAutopilot") as? Bool == true
  static let batch = enabled && CommandLine.arguments.dropFirst().first == "--batch"

  // The default may reuse a background console but must not open Resolve or
  // restore its console. In batch mode only the caller can opt into a launch.
  static func canLaunchResolve(arguments: [String], saved: Bool) -> Bool {
    guard !arguments.contains("--quiet") else { return false }
    return arguments.first == "--batch" ? arguments.contains("--launch-resolve") : saved
  }

  static func destination() throws -> URL {
    let manager = FileManager.default
    let parent: URL
    if batch, let value = ProcessInfo.processInfo.environment["AQUALENS_OUTPUT_DIR"],
      value.hasPrefix("/")
    {
      parent = URL(fileURLWithPath: value, isDirectory: true)
    } else {
      parent = manager.homeDirectoryForCurrentUser.appendingPathComponent("Movies/AquaLens")
    }
    try manager.createDirectory(at: parent, withIntermediateDirectories: true)
    let day = DateFormatter()
    day.locale = Locale(identifier: "en_US_POSIX")
    day.dateFormat = "yyyy-MM-dd HH.mm.ss"
    let id = day.string(from: Date()) + " " + UUID().uuidString.prefix(6)
    let dir = parent.appendingPathComponent(id, isDirectory: true)
    try manager.createDirectory(
      at: dir, withIntermediateDirectories: false, attributes: [.posixPermissions: 0o700])
    return dir.appendingPathComponent("AquaLens.mp4")
  }

  static func log(_ value: String) {
    if batch { FileHandle.standardOutput.write(Data((value + "\n").utf8)) }
  }
}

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
  let original = Bundle.main.bundleIdentifier == "local.aqualens.autopilot"
    ? UserDefaults(suiteName: "local.aqualens.editor") : nil
  let custom = UserDefaults.standard.string(forKey: "AgentDirectory")
    ?? original?.string(forKey: "AgentDirectory")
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

struct ResolveCheck: Decodable {
  let connected: Bool
  let message: String
  let needsAccess: Bool
}

// Runtime-only permissions and local paths must not travel in a shared cut plan.
struct FinishingOptions: Encodable {
  let sam, depth, compare, closeResolve, preview: Bool
  let library: String?
}

private struct PausedFinish: Decodable {
  let message: String
  let needsAccess: Bool
  let bestPreview: String?
}

@MainActor final class Studio: ObservableObject {
  @Published var autoImport = AutoEdition.enabled && (AutoEdition.batch
    || (UserDefaults.standard.object(forKey: "autoImport") as? Bool ?? true)) {
    didSet {
      if !autoImport { cancelPendingImport() }
      if AutoEdition.enabled && !AutoEdition.batch {
        UserDefaults.standard.set(autoImport, forKey: "autoImport")
      }
    }
  }
  @Published var launchResolve = AutoEdition.enabled && AutoEdition.canLaunchResolve(
    arguments: Array(CommandLine.arguments.dropFirst()),
    saved: UserDefaults.standard.bool(forKey: "launchResolve")
  ) {
    didSet {
      if AutoEdition.enabled && !AutoEdition.batch {
        UserDefaults.standard.set(launchResolve, forKey: "launchResolve")
      }
    }
  }
  @Published var finishStatus = ""
  @Published var needsResolveAccess = !AXIsProcessTrusted()
  @Published var colorReport: URL?
  @Published var maskLibrary: URL?
  @Published var lastMasks: URL?
  @Published var retryFinish: ((Bool) -> Void)?
  @Published var bestPreview: URL?
  @Published var useSAM = UserDefaults.standard.object(forKey: "UseSAM") as? Bool ?? true {
    didSet { UserDefaults.standard.set(useSAM, forKey: "UseSAM") }
  }
  @Published var useDepth = UserDefaults.standard.bool(forKey: "UseDepth") {
    didSet { if !AutoEdition.batch { UserDefaults.standard.set(useDepth, forKey: "UseDepth") } }
  }
  func finishingOptions(compare: Bool = true, last: Bool = true, preview: Bool = false) -> FinishingOptions {
    FinishingOptions(sam: useSAM, depth: useDepth, compare: compare, closeResolve: last && !preview, preview: preview,
                     library: maskLibrary?.path)
  }

  func chooseMasks() {
    let picker = NSOpenPanel()
    picker.canChooseDirectories = true
    picker.canChooseFiles = false
    picker.prompt = "Выбрать Masks"
    picker.message = "Выберите папку Masks с index.json и исправленными в sam-ui масками manual.mp4."
    picker.directoryURL = lastMasks
    guard picker.runModal() == .OK, let url = picker.url else { return }
    guard FileManager.default.isReadableFile(atPath: url.appendingPathComponent("index.json").path)
    else { presentError("В выбранной папке нет списка масок AquaLens."); return }
    maskLibrary = url
  }

  func pausedFinish(in directory: URL, retry: @escaping (Bool) -> Void) -> Bool {
    guard let data = try? Data(contentsOf: directory.appendingPathComponent("paused.json")),
      let paused = try? JSONDecoder().decode(PausedFinish.self, from: data)
    else { return false }
    if paused.needsAccess { needsResolveAccess = true }
    let url = directory.appendingPathComponent("AquaLens-Best-Preview.mp4")
    let values = try? url.resourceValues(forKeys: [.isRegularFileKey, .isSymbolicLinkKey])
    bestPreview = paused.bestPreview != nil && values?.isRegularFile == true && values?.isSymbolicLink == false
      ? url : nil
    retryFinish = retry
    finishStatus = bestPreview == nil ? "Экспорт приостановлен" : "Экспорт приостановлен · Проба сохранена"
    error = "Финальный MP4 не сохранён. " + paused.message + " Настройки сохранены. Можно повторить экспорт."
    return true
  }

  func showLocalPreview(_ directory: URL) {
    let page = directory.appendingPathComponent("AquaLens-Preview.html")
    guard FileManager.default.isReadableFile(atPath: page.path) else {
      presentError("Не удалось подготовить локальные пробы.")
      return
    }
    finishStatus = "Локальные пробы AquaLens · Итоговый фильм не экспортирован"
    colorReport = page
    NSWorkspace.shared.open(page)
  }
  private var pendingImport: DispatchWorkItem?
  @Published var colorLook = ColorLook(
    rawValue: UserDefaults.standard.string(forKey: "WholeLook") ?? "") ?? .reefVivid {
    didSet { UserDefaults.standard.set(colorLook.rawValue, forKey: "WholeLook") }
  }
  @Published var tuning: WholeTuning = {
    guard let data = UserDefaults.standard.data(forKey: "WholeTuning"),
      let value = try? JSONDecoder().decode(WholeTuning.self, from: data), value.valid
    else { return WholeTuning() }
    return value
  }() {
    didSet {
      if let data = try? JSONEncoder().encode(tuning) {
        UserDefaults.standard.set(data, forKey: "WholeTuning")
      }
    }
  }
  @Published var wholeAdaptive = true
  @Published var wholeZones = true
  @Published var wholeAnalysis = true
  @Published var wholeReview = true
  @Published var colourScenes: [URL: SourceScenes] = [:]
  @Published var editingColor = false
  @Published var colourSelections: [URL: SourceColonies] = [:]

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
    didSet { if !AutoEdition.batch { UserDefaults.standard.set(hevc, forKey: "hevc") } }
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
  // In the ordinary edition, importing files only changes the list.
  @Published var reelFiles: [URL] = [] {
    didSet {
      if oldValue != reelFiles {
        discardPlan()
        colourScenes = colourScenes.filter { reelFiles.contains($0.key) }
        colourSelections = colourSelections.filter { reelFiles.contains($0.key) }
        outputs = []
      }
    }
  }
  @Published var editingReel = false
  @Published var reelError = ""
  @Published var stage = "" { didSet { AutoEdition.log(stage) } }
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
  @Published var error: String? {
    didSet {
      if AutoEdition.batch, let error {
        AutoEdition.log("Ошибка · " + error)
        DispatchQueue.main.async { exit(1) }
      }
    }
  }
  @Published var activity = ""
  @Published var outputs: [URL] = [] {
    didSet {
      if outputs.isEmpty {
        finishStatus = ""
        colorReport = nil
      }
    }
  }
  @Published var expectedOutputs = 0

  // The native prompt is reserved for a deliberate click. Imports and batch
  // checks may report a missing permission but must never ask for it.
  func requestResolveAccess() {
    guard !AutoEdition.batch else { return }
    let prompt = kAXTrustedCheckOptionPrompt.takeUnretainedValue() as String
    needsResolveAccess = !AXIsProcessTrustedWithOptions([prompt: true] as CFDictionary)
    if needsResolveAccess,
      let url = URL(string: "x-apple.systempreferences:com.apple.preference.security?Privacy_Accessibility")
    {
      NSWorkspace.shared.open(url)
    }
  }

  func checkResolve() {
    guard !analyzing, !editingReel else { return }
    cancelPendingImport()
    let job = agentProcess(.qwen)
    let pipe = Pipe()
    job.standardInput = FileHandle.nullDevice
    job.standardOutput = pipe
    job.standardError = FileHandle.nullDevice
    job.arguments = [
      "-B", Bundle.main.resourceURL!.appendingPathComponent("director.py").path,
      launchResolve ? "check-resolve" : "check-resolve-quiet",
    ]
    activity = "Проверяем DaVinci Resolve"
    stage = launchResolve ? "Запуск или подключение к служебному проекту…" : "Проверяем готовое фоновое подключение…"
    analyzing = true
    job.terminationHandler = { [weak self] proc in
      let data = pipe.fileHandleForReading.readDataToEndOfFile()
      DispatchQueue.main.async {
        guard let self, self.finishAgent() else { return }
        guard proc.terminationStatus == 0,
          let result = try? JSONDecoder().decode(ResolveCheck.self, from: data)
        else {
          self.presentError("Не удалось проверить Resolve. Проверь установку локального агента и моста MCP.")
          return
        }
        if AutoEdition.batch {
          AutoEdition.log(result.message)
          exit(result.connected ? 0 : 1)
        }
        self.needsResolveAccess = result.needsAccess || !AXIsProcessTrusted()
        let alert = NSAlert()
        alert.messageText = result.connected ? "Resolve подключён" : "Нет подключения к Resolve"
        alert.informativeText = result.message
        if result.needsAccess {
          alert.informativeText += "\n\nРазреши доступ установленной AquaLens, вернись и повтори проверку."
          alert.addButton(withTitle: "Запросить доступ…")
          alert.addButton(withTitle: "Закрыть")
        }
        if alert.runModal() == .alertFirstButtonReturn && result.needsAccess {
          self.requestResolveAccess()
        }
      }
    }
    do {
      try job.run()
      agentTask = job
    } catch {
      analyzing = false
      presentError("Не удалось запустить проверку. Проверь установку локального агента.")
    }
  }

  func choose() {
    guard !editingColor, !editingReel, !analyzing else { return }
    openFiles(pickSources())
  }

  func openFiles(_ files: [URL]) {
    guard !editingColor, !editingReel, !analyzing, !files.isEmpty else { return }
    let previous = reelFiles
    appendSources(files)
    guard AutoEdition.enabled, autoImport, agent == .qwen, previous != reelFiles else { return }
    pendingImport?.cancel()
    let batch = reelFiles
    let work = DispatchWorkItem { [weak self] in
      guard let self, self.autoImport, self.agent == .qwen, self.reelFiles == batch,
        !self.analyzing, !self.editingColor, !self.editingReel, self.error == nil else { return }
      do {
        let target = try AutoEdition.destination()
        self.startMontage(to: target, automatic: true)
      } catch { self.presentError(error.localizedDescription) }
    }
    pendingImport = work
    DispatchQueue.main.asyncAfter(deadline: .now() + (AutoEdition.batch ? 0 : 1.2), execute: work)
  }

  func cancelPendingImport() {
    pendingImport?.cancel()
    pendingImport = nil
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

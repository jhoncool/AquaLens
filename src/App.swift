import AVFoundation
import ApplicationServices
import SwiftUI
import UniformTypeIdentifiers

let aqua = Color(red: 0.25, green: 0.85, blue: 0.78)
struct Screen: NSViewRepresentable {
  let player: AVPlayer
  func makeNSView(context: Context) -> NSView {
    let v = NSView()
    v.layer = AVPlayerLayer(player: player)
    v.wantsLayer = true
    return v
  }
  func updateNSView(_ view: NSView, context: Context) {}
}
struct AgentMenu: View {
  @ObservedObject var s: Studio
  var body: some View {
    Menu {
      Button {
        s.chooseAgent(.qwen)
      } label: {
        Label("Qwen · локально на Mac", systemImage: "desktopcomputer")
      }
      Button {
        s.chooseAgent(.astra)
      } label: {
        Label("GPT-6.3 Astra · Codex CLI", systemImage: "cloud")
      }
    } label: {
      Label(
        s.agent == .qwen ? "Qwen" : "Astra",
        systemImage: s.agent == .qwen ? "desktopcomputer" : "cloud")
    }
    .fixedSize()
    .help("Агент для нового анализа. \(s.agent.label). Сохранённый план экспортируется локально.")
    .accessibilityLabel("Агент для анализа")
    .accessibilityValue(s.agent.label)
    .disabled(s.analyzing)
  }
}
private struct ModeStyle: ButtonStyle {
  let accent: Color
  func makeBody(configuration: Configuration) -> some View {
    configuration.label
      .background(
        LinearGradient(
          colors: [
            accent.opacity(configuration.isPressed ? 0.28 : 0.15),
            accent.opacity(configuration.isPressed ? 0.16 : 0.055),
          ], startPoint: .topLeading, endPoint: .bottomTrailing),
        in: RoundedRectangle(cornerRadius: 18)
      )
      .overlay {
        RoundedRectangle(cornerRadius: 18).strokeBorder(
          accent.opacity(configuration.isPressed ? 0.85 : 0.36))
      }
  }
}

private struct ModeButton: View {
  let title, symbol, detail: String
  let accent: Color
  let action: () -> Void
  var body: some View {
    Button(action: action) {
      VStack(alignment: .leading, spacing: 12) {
        HStack {
          Image(systemName: symbol).font(.system(size: 25, weight: .medium)).foregroundStyle(accent)
          Spacer()
          Image(systemName: "arrow.right.circle.fill").font(.system(size: 24)).foregroundStyle(
            accent)
        }.accessibilityHidden(true)
        Text(title).font(.system(size: 22, weight: .semibold))
        Text(detail).font(.system(size: 14)).foregroundStyle(.white.opacity(0.8))
          .lineSpacing(3).fixedSize(horizontal: false, vertical: true)
          .frame(maxWidth: .infinity, minHeight: 42, alignment: .topLeading)
      }.padding(22).frame(maxWidth: .infinity, alignment: .leading)
        .contentShape(RoundedRectangle(cornerRadius: 18))
    }.buttonStyle(ModeStyle(accent: accent))
      .accessibilityLabel(title).accessibilityHint(detail)
  }
}

struct Home: View {
  @ObservedObject var s: Studio

  private var resolveHelp: String {
    "Для экспорта с цветом нужен Resolve. Если запуск выключен, доступно только готовое фоновое подключение. После рендера AquaLens сохранит служебный проект и закроет Resolve, если он свободен."
  }

  private var header: some View {
    HStack(spacing: 14) {
      Image(systemName: "water.waves").font(.system(size: 26, weight: .medium))
        .foregroundStyle(aqua).accessibilityHidden(true)
      HStack(alignment: .firstTextBaseline, spacing: 8) {
        Text(AutoEdition.name)
          .font(.system(size: 20, weight: .semibold))
        if let version = Bundle.main.object(forInfoDictionaryKey: "CFBundleShortVersionString")
          as? String, !version.isEmpty
        {
          Text("v\(version)").font(.callout.monospacedDigit()).foregroundStyle(.secondary)
            .accessibilityLabel("Версия \(version)")
        }
      }.fixedSize()
      Spacer()
      Label(s.agent.label, systemImage: s.agent == .qwen ? "desktopcomputer" : "cloud")
        .foregroundStyle(s.agent == .qwen ? Color.secondary : aqua)
      Menu {
        if AutoEdition.enabled {
          Toggle("Автомонтаж при добавлении", isOn: $s.autoImport).disabled(s.agent != .qwen)
          Toggle("Разрешить запуск Resolve", isOn: $s.launchResolve)
            .help(resolveHelp)
          Button("Проверить Resolve…", action: s.checkResolve)
            .help("Проверить связь с редактором без анализа видео и экспорта фильма.")
          Toggle("Выделять героев через SAM", isOn: $s.useSAM)
            .help("Локальное выделение и сопровождение героя для обоих режимов. Увеличивает время обработки.")
          Toggle("Сравнивать цвет с учётом глубины", isOn: $s.useDepth)
            .help("Мягкая поправка на ближнем рифе в обоих режимах. Нужна локальная модель Video Depth Anything. Увеличивает время обработки.")
          Button("Выбрать маски sam-ui…", action: s.chooseMasks)
          if s.maskLibrary != nil {
            Button("Отключить ручные маски") { s.maskLibrary = nil }
          }
          if let masks = s.lastMasks {
            Button("Показать библиотеку масок") { NSWorkspace.shared.open(masks) }
          }
          Divider()
        }
        Picker("Агент", selection: Binding(get: { s.agent }, set: { s.chooseAgent($0) })) {
          Text("Qwen · на Mac").tag(AnalysisAgent.qwen)
          Text("GPT-6.3 Astra · Codex CLI").tag(AnalysisAgent.astra)
        }.pickerStyle(.menu)
        Picker("Только цвет", selection: $s.colorLook) {
          ForEach(ColorLook.allCases, id: \.self) { look in
            Text(look.label).tag(look)
          }
        }.pickerStyle(.menu)
        Button("Только цвет · настроить слои…", action: s.editColor)
        Picker("Сжатие MP4", selection: $s.hevc) {
          Text("HEVC · компактно").tag(true)
          Text("H.264 · совместимость").tag(false)
        }.pickerStyle(.menu)
        Divider()
        Button("Пожелания и план монтажа…", action: s.montageSettings)
      } label: {
        Label("Настройки", systemImage: "slider.horizontal.3")
      }.fixedSize().controlSize(.large).disabled(s.analyzing)
    }.padding(.horizontal, 26).frame(height: 68)
  }

  private var sources: some View {
    Group {
      if s.reelFiles.isEmpty {
        VStack(spacing: 12) {
          Image(systemName: "film.stack").font(.system(size: 34, weight: .light)).foregroundStyle(
            aqua
          )
          .accessibilityHidden(true)
          Text("Перетащи видео сюда").font(.title2.weight(.semibold))
          Text(s.autoImport && s.agent == .qwen
            ? "Qwen соберёт фильм на Mac и сохранит его в Фильмы / AquaLens"
            : "Один или несколько файлов MP4 или MOV").foregroundStyle(.secondary)
          Button(action: s.choose) {
            Label("Выбрать видео…", systemImage: "plus").padding(.horizontal, 8)
          }.controlSize(.large).buttonStyle(.borderedProminent).padding(.top, 3)
        }
      } else {
        VStack(spacing: 10) {
          HStack(spacing: 16) {
            Text("Выбрано видео · \(s.reelFiles.count)").font(.headline)
            Spacer()
            Button("Очистить") { s.reelFiles = [] }.buttonStyle(.plain).foregroundStyle(.secondary)
              .help("Убрать из списка. Файлы останутся на диске.")
            Button(action: s.choose) { Label("Добавить…", systemImage: "plus") }
          }
          ScrollView {
            LazyVStack(spacing: 4) {
              ForEach(s.reelFiles, id: \.self) { file in
                HStack(spacing: 10) {
                  Image(systemName: "film").foregroundStyle(aqua).accessibilityHidden(true)
                  Text(file.lastPathComponent).lineLimit(1).truncationMode(.middle).help(file.path)
                  Spacer()
                  Button {
                    s.reelFiles.removeAll { $0 == file }
                  } label: {
                    Image(systemName: "xmark.circle").padding(5).contentShape(Rectangle())
                  }.buttonStyle(.plain).foregroundStyle(.secondary)
                    .accessibilityLabel("Убрать \(file.lastPathComponent) из списка")
                }.padding(.vertical, 2).padding(.horizontal, 10)
                  .background(.white.opacity(0.045), in: RoundedRectangle(cornerRadius: 7))
              }
            }.padding(.trailing, 6)
          }
        }.padding(18)
      }
    }.frame(maxWidth: .infinity).frame(height: 196)
      .background(
        s.dropping ? aqua.opacity(0.1) : .white.opacity(0.025),
        in: RoundedRectangle(cornerRadius: 18)
      )
      .overlay {
        RoundedRectangle(cornerRadius: 18).strokeBorder(
          s.dropping ? aqua : .white.opacity(0.23),
          style: StrokeStyle(
            lineWidth: s.dropping ? 2 : 1, dash: s.reelFiles.isEmpty ? [6, 5] : [])
        ).allowsHitTesting(false)
      }
  }

  private var actions: some View {
    HStack(alignment: .top, spacing: 16) {
      ModeButton(
        title: "Только цвет", symbol: "wand.and.stars",
        detail: "\(s.colorLook.label). Сохранить каждое видео целиком с исходным звуком.",
        accent: aqua, action: s.onlyColor)
      ModeButton(
        title: "Автомонтаж", symbol: "scissors",
        detail: s.proposal == nil
          ? "Выбрать моменты и цвет для каждой сцены. Собрать один короткий фильм."
          : (s.reel.grade ? "Сравнить цвет по сценам и собрать один фильм по готовому плану."
                          : "Собрать один фильм по готовому плану без коррекции цвета."),
        accent: Color(red: 0.48, green: 0.75, blue: 1), action: s.startMontage)
    }
  }

  private var footer: some View {
    VStack(alignment: .leading, spacing: 6) {
      resultActions
      if !s.finishStatus.isEmpty {
        Text(s.finishStatus).font(.callout).foregroundStyle(.secondary)
          .lineLimit(2).help(s.finishStatus)
      }
    }
  }

  private var resultActions: some View {
    HStack(spacing: 12) {
      if !s.outputs.isEmpty {
        Image(systemName: s.outputs.count == s.expectedOutputs ? "checkmark.circle.fill" : "folder")
          .foregroundStyle(aqua).accessibilityHidden(true)
        Text(
          s.outputs.count == s.expectedOutputs
            ? (s.outputs.count == 1
              ? s.outputs[0].lastPathComponent : "Готово файлов · \(s.outputs.count)")
            : "Сохранено \(s.outputs.count) из \(s.expectedOutputs)"
        )
        .lineLimit(1).truncationMode(.middle)
        if let report = s.colorReport {
          Button("Сравнить цвет") { NSWorkspace.shared.open(report) }
        }
        Button("Показать в Finder") { NSWorkspace.shared.activateFileViewerSelecting(s.outputs) }
      } else {
        Label("Оригиналы останутся на месте", systemImage: "checkmark.shield").foregroundStyle(
          .secondary)
      }
      Spacer()
      Button("Настроить цвет…", action: s.editColor)
      if s.proposal != nil {
        Button("Изменить план…", action: s.montageSettings)
      }
    }.frame(height: 32)
  }

  private var running: some View {
    VStack(spacing: 24) {
      ProgressView().controlSize(.large)
      Text(s.activity).font(.title2.weight(.semibold)).multilineTextAlignment(.center)
        .lineLimit(2).truncationMode(.middle)
      Text(s.stage).foregroundStyle(.secondary).multilineTextAlignment(.center)
      Button("Отменить", action: s.stopAgent).disabled(s.stopping).controlSize(.large)
    }.frame(maxWidth: .infinity, maxHeight: .infinity)
  }

  var body: some View {
    VStack(spacing: 0) {
      header
      Divider()
      if s.analyzing && !s.editingReel {
        running.padding(36)
      } else {
        VStack(alignment: .leading, spacing: 20) {
          sources
          if AutoEdition.enabled {
            HStack {
              Toggle("Автомонтаж при добавлении", isOn: $s.autoImport)
                .toggleStyle(.switch).disabled(s.agent != .qwen)
                .help(s.agent == .qwen ? "Сразу собрать фильм при добавлении видео. Кнопка «Автомонтаж» работает и без этого." : "Для автозапуска выбери Qwen.")
              Spacer()
              if s.launchResolve && s.needsResolveAccess {
                Button("Нужен доступ…", action: s.requestResolveAccess)
                  .help("Запросить системное разрешение для управления Resolve.")
              }
              Toggle("Разрешить запуск Resolve", isOn: $s.launchResolve)
                .toggleStyle(.switch).help(resolveHelp)
            }
          } else {
            Text("Что сделать с видео?").font(.system(size: 24, weight: .semibold)).padding(.top, 4)
          }
          actions
          footer
        }.frame(maxWidth: 788).padding(.horizontal, 26).padding(.vertical, 24)
          .frame(maxHeight: .infinity)
      }
    }
    .frame(minWidth: 840, minHeight: 626)
    .background(
      LinearGradient(
        colors: [
          Color(red: 0.065, green: 0.115, blue: 0.16),
          Color(red: 0.04, green: 0.072, blue: 0.11),
        ],
        startPoint: .top, endPoint: .bottom)
    )
    .tint(aqua).preferredColorScheme(.dark)
    .onReceive(NotificationCenter.default.publisher(for: NSApplication.didBecomeActiveNotification)) { _ in
      s.needsResolveAccess = !AXIsProcessTrusted()
    }
    .onDrop(of: [UTType.fileURL], isTargeted: $s.dropping) { items in
      guard !items.isEmpty, !s.editingColor, !s.editingReel, !s.analyzing else { return false }
      s.receiveDrop(items)
      return true
    }
    .sheet(isPresented: $s.editingColor) {
      DetailEditor(s: s, scene: nil)
    }
    .sheet(isPresented: $s.editingReel) {
      MontageSheet(s: s).interactiveDismissDisabled(s.analyzing)
    }
    .modifier(StudioAlert(s: s, inMontage: false))
  }
}

@MainActor final class Delegate: NSObject, NSApplicationDelegate, NSWindowDelegate {
  let studio = Studio()
  var window: NSWindow!
  func applicationDidFinishLaunching(_ notification: Notification) {
    if AutoEdition.batch {
      let args = CommandLine.arguments.dropFirst(2)
      if args.contains("--check-resolve") {
        studio.checkResolve()
        return
      }
      if args.contains("--h264") { studio.hevc = false }
      if args.contains("--depth") { studio.useDepth = true }
      if args.contains("--no-depth") { studio.useDepth = false }
      if let value = args.first(where: { $0.hasPrefix("--seconds=") }) {
        studio.limitAgent = true
        studio.lengthText = String(value.dropFirst("--seconds=".count))
      }
      let files = args.filter { !$0.hasPrefix("--") }.map { URL(fileURLWithPath: $0) }
      if files.isEmpty { studio.presentError("Нет видео для обработки.") }
      else if args.contains("--only-color") {
        studio.appendSources(files)
        guard studio.error == nil, !studio.reelFiles.isEmpty else { return }
        do {
          studio.correctBatch(in: try AutoEdition.destination().deletingLastPathComponent())
        } catch { studio.presentError(error.localizedDescription) }
      } else { studio.openFiles(files) }
      return
    }
    let menu = NSMenu()
    let main = NSMenu()
    main.addItem(
      withTitle: "Завершить AquaLens", action: #selector(NSApplication.terminate(_:)),
      keyEquivalent: "q")
    menu.addItem(withTitle: "", action: nil, keyEquivalent: "").submenu = main
    let file = NSMenu(title: "Файл")
    file.addItem(withTitle: "Выбрать видео…", action: #selector(choose), keyEquivalent: "o")
      .target = self
    file.addItem(withTitle: "Только цвет…", action: #selector(onlyColor), keyEquivalent: "I")
      .target = self
    file.addItem(withTitle: "Автомонтаж…", action: #selector(montage), keyEquivalent: "M").target =
      self
    file.addItem(
      withTitle: "Пожелания и план монтажа…", action: #selector(settings), keyEquivalent: ","
    ).target = self
    file.addItem(.separator())
    file.addItem(
      withTitle: "Закрыть", action: #selector(NSWindow.performClose(_:)), keyEquivalent: "w")
    menu.addItem(withTitle: "", action: nil, keyEquivalent: "").submenu = file
    let edit = NSMenu(title: "Правка")
    for (name, action, key) in [
      ("Вырезать", "cut:", "x"), ("Копировать", "copy:", "c"), ("Вставить", "paste:", "v"),
      ("Выбрать всё", "selectAll:", "a"),
    ] {
      edit.addItem(withTitle: name, action: NSSelectorFromString(action), keyEquivalent: key)
    }
    menu.addItem(withTitle: "", action: nil, keyEquivalent: "").submenu = edit
    NSApp.mainMenu = menu
    window = NSWindow(
      contentRect: NSRect(x: 0, y: 0, width: 980, height: 682),
      styleMask: [.titled, .closable, .miniaturizable, .resizable], backing: .buffered, defer: false
    )
    window.delegate = self
    window.title = AutoEdition.name
    window.appearance = NSAppearance(named: .darkAqua)
    window.isReleasedWhenClosed = false
    window.contentView = NSHostingView(rootView: Home(s: studio))
    window.setContentSize(NSSize(width: 980, height: 682))
    window.center()
    window.makeKeyAndOrderFront(nil)
    NSApp.activate(ignoringOtherApps: true)
    let inputs = CommandLine.arguments.dropFirst().filter { $0.hasPrefix("/") }
    studio.openFiles(inputs.map { URL(fileURLWithPath: $0) })
  }
  func application(_ application: NSApplication, open urls: [URL]) {
    studio.openFiles(urls)
  }
  @objc func choose() { studio.choose() }
  @objc func onlyColor() { studio.onlyColor() }
  @objc func montage() { if !studio.editingReel { studio.startMontage() } }
  @objc func settings() { studio.montageSettings() }
  func applicationShouldTerminate(_ sender: NSApplication) -> NSApplication.TerminateReply {
    if studio.analyzing {
      requestStop()
      return .terminateCancel
    }
    return .terminateNow
  }
  func requestStop() {
    if studio.stopping {
      studio.quitAfterStop = true
      return
    }
    let alert = NSAlert()
    alert.messageText = "Остановить обработку и выйти?"
    alert.informativeText =
      "Незавершённый результат не сохранится. Исходные видео останутся на месте."
    alert.addButton(withTitle: "Продолжить работу")
    alert.addButton(withTitle: "Остановить и выйти")
    if alert.runModal() == .alertSecondButtonReturn {
      if studio.analyzing {
        studio.quitAfterStop = true
        studio.stopAgent()
      } else {
        DispatchQueue.main.async { NSApp.terminate(nil) }
      }
    }
  }
  func windowShouldClose(_ sender: NSWindow) -> Bool {
    if studio.analyzing {
      requestStop()
      return false
    }
    return true
  }
  func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool { true }
}
#if !AQUALENS_TESTS
  @main struct AquaLens {
    @MainActor static func main() {
      let app = NSApplication.shared
      let delegate = Delegate()
      app.setActivationPolicy(AutoEdition.batch ? .prohibited : .regular)
      app.delegate = delegate
      withExtendedLifetime(delegate) { app.run() }
    }
  }

#endif

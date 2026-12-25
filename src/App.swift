import AVFoundation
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
struct Viewer: View {
  @ObservedObject var s: Studio
  var body: some View {
    GeometryReader { geo in
      let w = min(geo.size.width, geo.size.height * s.aspect)
      let h = w / s.aspect
      ZStack {
        Screen(player: s.player)
        if s.viewMode == 1 {
          HStack {
            Text("До").padding(7).background(.black.opacity(0.6), in: Capsule())
            Spacer()
            Text("После").padding(7).background(.black.opacity(0.6), in: Capsule())
          }.font(.headline).padding(12).frame(height: h, alignment: .top)
          Rectangle().fill(.white).frame(width: 2, height: h)
            .overlay {
              Image(systemName: "chevron.left.chevron.right").font(.caption.bold()).foregroundStyle(
                .black
              ).frame(width: 30, height: 30).background(.white, in: Circle())
            }
            .shadow(radius: 3).position(x: w * s.position, y: h / 2)
          Color.clear.contentShape(Rectangle()).gesture(
            DragGesture(minimumDistance: 0).onChanged { d in
              s.position = min(0.97, max(0.03, d.location.x / max(w, 1)))
            })
        }
      }.frame(width: w, height: h).clipped().position(x: geo.size.width / 2, y: geo.size.height / 2)
    }.background(.black)
  }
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
    .disabled(s.analyzing || s.progress != nil)
  }
}
struct Panel: View {
  @ObservedObject var s: Studio
  func control(_ name: String, _ val: Binding<Double>, _ low: Double = 0) -> some View {
    VStack(spacing: 2) {
      HStack {
        Text(name)
        Spacer()
        Text(String(format: low < 0 ? "%+.0f" : "%.0f", val.wrappedValue * 100)).monospacedDigit()
          .foregroundStyle(aqua)
      }
      Slider(value: val, in: low...1, step: 0.01).controlSize(.small)
    }
  }
  var body: some View {
    VStack(alignment: .leading, spacing: 7) {
      if s.agent == .qwen {
        Toggle("Автокоррекция при открытии", isOn: $s.automatic).toggleStyle(.switch).controlSize(
          .small)
      } else {
        Label("Astra · анализ по запросу", systemImage: "cloud").foregroundStyle(aqua)
      }
      HStack {
        Button(action: s.analyze) { Label("Автокоррекция", systemImage: "sparkles") }
          .disabled(s.url == nil).keyboardShortcut("i")
          .help("Подобрать параметры в редакторе без сохранения файла")
        if s.previous != nil {
          Button("Отменить", action: s.undoPi).buttonStyle(.plain).foregroundStyle(aqua)
        }
      }
      Text("Профиль").font(.title3.bold())
      ForEach(Profile.allCases, id: \.self) { p in
        Button {
          s.setProfile(p)
        } label: {
          HStack {
            Image(systemName: p.symbol).frame(width: 22)
            Text(p.rawValue)
            Spacer()
            if s.profile == p { Image(systemName: "checkmark") }
          }.padding(.horizontal, 9).padding(.vertical, 7).foregroundStyle(
            s.profile == p ? aqua : .white
          )
          .background(
            s.profile == p ? aqua.opacity(0.15) : .white.opacity(0.045),
            in: RoundedRectangle(cornerRadius: 8))
        }.buttonStyle(.plain)
      }
      Divider()
      HStack {
        Text("Коррекция").font(.title3.bold())
        Spacer()
        Button("Сбросить") { s.setProfile(s.profile) }.buttonStyle(.plain).foregroundStyle(aqua)
      }
      if s.grade.curve != nil {
        Toggle("Адаптация по времени", isOn: $s.adaptiveColor).controlSize(.small)
          .help("Учитывать смену света в записи. Ползунки изменяют базу для всех участков.")
      }
      control("Сила коррекции", $s.grade.amount)
      control("Теплота", $s.grade.warmth, -1)
      control("Синева воды", $s.grade.water, -1)
      control("Контраст", $s.grade.contrast)
      control("Детали", $s.grade.detail)
      control("Экспозиция", $s.grade.exposure, -1)
      Divider()
      StampPicker(s: s)
      Picker("Сжатие", selection: $s.hevc) {
        Text("HEVC · компактно").tag(true)
        Text("H.264 · совместимость").tag(false)
      }
      Spacer(minLength: 0)
    }.padding(.horizontal, 20).padding(.vertical, 12).frame(width: 290).disabled(
      s.progress != nil || s.analyzing)
  }
}
struct Editor: View {
  @ObservedObject var s: Studio
  func stamp(_ secs: Double) -> String {
    String(format: "%02d:%02d.%d", Int(secs) / 60, Int(secs) % 60, Int(secs * 10) % 10)
  }
  var transport: some View {
    HStack(spacing: 14) {
      Button {
        s.toggle()
      } label: {
        Image(systemName: s.playing ? "pause.fill" : "play.fill").frame(width: 18)
      }
      .keyboardShortcut(.space, modifiers: [])
      Text(stamp(s.time))
      Slider(
        value: Binding(get: { s.time }, set: s.seek), in: 0...max(s.duration, 0.01),
        onEditingChanged: s.dragTime)
      Text(stamp(s.duration)).foregroundStyle(.secondary)
      Button {
        s.muted.toggle()
      } label: {
        Image(systemName: s.muted ? "speaker.slash.fill" : "speaker.wave.2.fill").frame(width: 24)
      }
    }.buttonStyle(.plain).monospacedDigit().padding(18)
  }
  var header: some View {
    HStack(spacing: 10) {
      Image(systemName: "water.waves").foregroundStyle(aqua).font(.title)
      Text("AquaLens").font(.title2.bold())
      Spacer()
      if !s.analyzing && s.progress == nil {
        AgentMenu(s: s)
        Button(action: s.onlyColor) { Label("Только цвет…", systemImage: "wand.and.stars") }
          .keyboardShortcut("i", modifiers: [.command, .shift])
          .help("Автокоррекция всей записи в отдельный MP4. Сохраняются звук и кадрирование.")
        Button(action: s.montage) { Label("Автомонтаж", systemImage: "film.stack") }
          .keyboardShortcut("m", modifiers: [.command, .shift])
      }
      if s.analyzing {
        ProgressView().controlSize(.small)
        Text(s.stage).lineLimit(1).truncationMode(.middle)
        Button("Отменить", action: s.stopAgent).disabled(s.stopping)
      }
      if let p = s.progress {
        ProgressView(value: p).frame(width: 140)
        Text("\(Int(p*100)) %").monospacedDigit()
        Button("Отменить", action: s.cancel)
      } else {
        if let u = s.result {
          Button("В Finder") { NSWorkspace.shared.activateFileViewerSelecting([u]) }
        }
        Button(action: s.choose) { Label("Открыть", systemImage: "folder") }.disabled(s.analyzing)
          .keyboardShortcut("o")
        Button(action: s.save) { Label("Экспорт MP4", systemImage: "square.and.arrow.up") }
          .buttonStyle(.borderedProminent).keyboardShortcut("s").disabled(
            s.url == nil || s.analyzing)
      }
    }.controlSize(.large).padding(.horizontal, 20).frame(height: 64)
  }
  var body: some View {
    VStack(spacing: 0) {
      header
      Divider()
      HStack(spacing: 0) {
        VStack(spacing: 0) {
          if let u = s.url {
            HStack {
              Text(u.lastPathComponent).lineLimit(1).truncationMode(.middle)
              Spacer()
              Text(s.info).foregroundStyle(.secondary)
            }.padding(16)
            Viewer(s: s)
            if !s.suggestion.isEmpty {
              Text(s.suggestion).lineLimit(3).foregroundStyle(aqua).padding(.horizontal).padding(
                .top, 8)
            }
            transport
            Picker("", selection: $s.viewMode) {
              Text("Оригинал").tag(0)
              Text("Сравнение").tag(1)
              Text("Результат").tag(2)
            }.labelsHidden().pickerStyle(.segmented).frame(width: 340).padding(.bottom, 20)
          } else {
            VStack(spacing: 16) {
              Image(systemName: "water.waves").font(.system(size: 56)).foregroundStyle(aqua)
              Text("Перетащи одно или несколько видео").font(.title.bold()).multilineTextAlignment(
                .center)
              Text("Один ролик — редактор  ·  Несколько — настройки монтажа").foregroundStyle(
                .secondary)
              Button("Выбрать видео", action: s.choose).controlSize(.large)
            }.frame(maxWidth: .infinity, maxHeight: .infinity)
          }
        }.background(Color.black.opacity(0.32)).disabled(s.progress != nil)
        Divider()
        ScrollView {
          Panel(s: s)
        }.frame(width: 290)
      }
    }.frame(minWidth: 960, minHeight: 670).background(Color(red: 0.07, green: 0.10, blue: 0.14))
      .tint(aqua)
      .preferredColorScheme(.dark)
      .overlay {
        if s.dropping {
          RoundedRectangle(cornerRadius: 12).stroke(aqua, lineWidth: 4).allowsHitTesting(false)
        }
      }
      .onDrop(of: [UTType.fileURL], isTargeted: $s.dropping) { items in
        guard !items.isEmpty, s.progress == nil, !s.analyzing else { return false }
        s.receiveDrop(items)
        return true
      }
      .sheet(isPresented: $s.editingReel) {
        MontageSheet(s: s).interactiveDismissDisabled(s.analyzing)
      }
      .alert(
        "AquaLens", isPresented: Binding(get: { s.error != nil }, set: { if !$0 { s.error = nil } })
      ) {
        Button("OK") { s.error = nil }
      } message: {
        Text(s.error ?? "")
      }
  }
}
@MainActor final class Delegate: NSObject, NSApplicationDelegate, NSWindowDelegate {
  let studio = Studio()
  var window: NSWindow!
  func applicationDidFinishLaunching(_ notification: Notification) {
    let menu = NSMenu()
    let main = NSMenu()
    main.addItem(
      withTitle: "Завершить AquaLens", action: #selector(NSApplication.terminate(_:)),
      keyEquivalent: "q")
    menu.addItem(withTitle: "", action: nil, keyEquivalent: "").submenu = main
    let file = NSMenu(title: "Файл")
    file.addItem(withTitle: "Открыть…", action: #selector(choose), keyEquivalent: "o").target = self
    file.addItem(withTitle: "Автокоррекция", action: #selector(analyze), keyEquivalent: "i")
      .target =
      self
    file.addItem(withTitle: "Только цвет…", action: #selector(onlyColor), keyEquivalent: "I")
      .target = self
    file.addItem(withTitle: "Автомонтаж…", action: #selector(montage), keyEquivalent: "M").target =
      self
    file.addItem(withTitle: "Экспорт…", action: #selector(save), keyEquivalent: "s").target = self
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
      contentRect: NSRect(x: 0, y: 0, width: 1160, height: 730),
      styleMask: [.titled, .closable, .miniaturizable, .resizable], backing: .buffered, defer: false
    )
    window.delegate = self
    window.title = "AquaLens"
    window.appearance = NSAppearance(named: .darkAqua)
    window.isReleasedWhenClosed = false
    window.contentView = NSHostingView(rootView: Editor(s: studio))
    window.setContentSize(NSSize(width: 1160, height: 730))
    window.center()
    window.makeKeyAndOrderFront(nil)
    NSApp.activate(ignoringOtherApps: true)
    let studio = self.studio
    if let path = CommandLine.arguments.dropFirst().first, path.hasPrefix("/"), studio.url == nil {
      studio.load(URL(fileURLWithPath: path))
    }
  }
  @objc func choose() { studio.choose() }
  @objc func analyze() { studio.analyze() }
  @objc func onlyColor() { studio.onlyColor() }
  @objc func montage() { studio.montage() }
  @objc func save() { studio.save() }
  func applicationShouldTerminate(_ sender: NSApplication) -> NSApplication.TerminateReply {
    if studio.analyzing {
      requestStop()
      return .terminateCancel
    }
    if studio.progress != nil {
      studio.error = "Дождись завершения экспорта или отмени его."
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
    if studio.progress != nil {
      studio.error = "Дождись завершения операции или отмени экспорт."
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
      app.setActivationPolicy(.regular)
      app.delegate = delegate
      withExtendedLifetime(delegate) { app.run() }
    }
  }

#endif

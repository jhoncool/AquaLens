import AVFoundation
import CoreImage
import SwiftUI

// Use the property wrapper even with Command Line Tools lacking the State macro.
typealias ViewState<Value> = SwiftUI.State<Value>

extension DetailChannel {
  var title: String {
    switch self {
    case .fish: return "Ближние рыбки"
    case .distant: return "Мелкие рыбки"
    case .fins: return "Тёплые плавники"
    case .spots: return "Голубые пятна"
    case .body: return "Окраска тела"
    case .bars: return "Светлые полосы"
    case .water: return "Глубина воды"
    }
  }
}

extension Colony.Tint {
  var title: String {
    switch self {
    case .cream: return "Кремовый"
    case .coral: return "Коралловый"
    case .amber: return "Янтарный"
    case .lemon: return "Лимонный"
    case .lime: return "Салатовый"
    case .mint: return "Мятный"
    case .blue: return "Синий"
    case .violet: return "Фиолетовый"
    case .rose: return "Розовый"
    }
  }
}

private struct Level: View {
  let title: String
  @Binding var value: Double
  var range: ClosedRange<Double> = 0...1

  var body: some View {
    HStack(spacing: 7) {
      Text(title).frame(width: 130, alignment: .leading)
      Slider(value: $value, in: range, step: 0.05).controlSize(.small).accessibilityLabel(title)
      Text("\(Int((value * 100).rounded()))%").monospacedDigit().frame(width: 46, alignment: .trailing)
    }
  }
}

struct DetailSliders: View {
  @Binding var mix: DetailMix
  var mask: Binding<DetailChannel?>? = nil

  private func palette(_ channel: DetailChannel) -> some View {
    let tint = mix[channel]
    return Menu {
      Button("Автоматически") { mix[channel] = nil }
      Divider()
      ForEach(Colony.Tint.allCases, id: \.self) { next in
        Button { mix[channel] = next } label: {
          if tint == next { Label(next.title, systemImage: "checkmark") }
          else { Text(next.title) }
        }
      }
    } label: {
      if let c = tint?.rgb {
        Circle().fill(Color(red: c.0, green: c.1, blue: c.2)).frame(width: 13, height: 13)
      } else {
        Image(systemName: "paintpalette").foregroundStyle(.secondary)
      }
    }.menuStyle(.borderlessButton).menuIndicator(.hidden).fixedSize()
      .help("Оттенок слоя «\(channel.title)» · \(tint?.title ?? "автоматически")")
      .accessibilityLabel("Оттенок слоя «\(channel.title)»")
  }

  var body: some View {
    VStack(spacing: 12) {
      ForEach(DetailChannel.allCases, id: \.self) { channel in
        HStack {
          Level(title: channel.title, value: $mix[dynamicMember: channel.key])
          palette(channel)
          if let mask {
            Button {
              mask.wrappedValue = mask.wrappedValue == channel ? nil : channel
            } label: {
              Image(systemName: mask.wrappedValue == channel ? "eye.fill" : "eye")
                .foregroundStyle(mask.wrappedValue == channel ? aqua : .secondary)
            }.buttonStyle(.plain).help("Маска слоя «\(channel.title)»")
          }
        }
      }
      HStack {
        Button("Выключить") { mix = .off }
        Button("По умолчанию") { mix = DetailMix() }
        Button("Сочно") {
          mix = DetailMix(fish: 1, distant: 0.8, fins: 0.85, spots: 1, body: 0.75, bars: 0.7, water: 0.4)
        }
      }.controlSize(.small)
    }
  }
}

// A cancellable local process for the low-resolution survey or a single
// user-selected colony. No model request is made by the editor.
@MainActor private final class DetailPreview: ObservableObject {
  @Published var frame: CGImage?
  @Published var grade: Grade?
  @Published var message = ""
  @Published var busy = false
  private var process: Process?
  private var renderTask: Task<Void, Never>?
  private var cached: (URL, Double, CGImage)?
  func ready(_ url: URL, at time: Double) -> Bool {
    frame != nil && cached?.0 == url && cached?.1 == time
  }

  func stop() {
    if let process, process.isRunning { process.terminate() }
    process = nil
    busy = false
    renderTask?.cancel()
  }

  func run(_ args: [String], _ text: String, then: @escaping (Data) throws -> Void) {
    stop()
    let out = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
    let job = agentProcess(.qwen)
    let script = Bundle.main.resourceURL!.appendingPathComponent("whole.py")
    job.arguments = ["-B", script.path] + args.map { $0 == "{out}" ? out.path : $0 }
    job.standardOutput = FileHandle.nullDevice
    job.standardError = FileHandle.nullDevice
    message = text
    busy = true
    process = job
    job.terminationHandler = { [weak self] ended in
      DispatchQueue.main.async {
        defer { try? FileManager.default.removeItem(at: out) }
        guard let self, self.process === ended else { return }
        self.busy = false
        self.process = nil
        self.message = ""
        do {
          guard ended.terminationStatus == 0 else { throw CocoaError(.fileReadUnknown) }
          try then(Data(contentsOf: out))
        } catch {
          self.message = "Не удалось выполнить анализ. Проверь видео, FFmpeg и OpenCV в папке агента."
        }
      }
    }
    do { try job.run() } catch {
      busy = false
      process = nil
      message = "Не удалось запустить Python из папки агента."
    }
  }

  func render(_ url: URL, time: Double, grade: Grade, mask: DetailChannel?, colony: UUID?) {
    renderTask?.cancel()
    let original = cached.flatMap { $0.0 == url && $0.1 == time ? $0.2 : nil }
    renderTask = Task {
      do {
        try await Task.sleep(for: .milliseconds(65))
        let (frame, output) = try await Task.detached(priority: .userInitiated) {
          let engine = Engine.shared
          guard engine.canRender(grade) else { throw CocoaError(.fileReadCorruptFile) }
          let raw = try original ?? engine.frame(AVURLAsset(url: url), at: time, grade: nil, width: 1280)
          let input = CIImage(cgImage: raw)
          let image = engine.filter(input, grade.resolved(at: time), mask: mask, colonyMask: colony)
          guard let result = engine.context.createCGImage(
            image, from: input.extent, format: .RGBA8, colorSpace: engine.space)
          else { throw CocoaError(.fileReadUnknown) }
          return (raw, result)
        }.value
        try Task.checkCancellation()
        self.cached = (url, time, frame)
        self.frame = output
      } catch {
        if !Task.isCancelled { self.message = "Нет кадра в этой точке. Передвинь ползунок." }
      }
    }
  }
}

struct DetailEditor: View {
  @ObservedObject var s: Studio
  let scene: PreviewSelection?
  @Environment(\.dismiss) private var dismiss
  @StateObject private var preview = DetailPreview()
  @ViewState private var file = 0
  @ViewState private var time = 0.0
  @ViewState private var last = 0.0
  @ViewState private var tab = 1
  @ViewState private var mode = 2
  @ViewState private var mask: DetailChannel?
  @ViewState private var colonyMask: UUID?
  @ViewState private var selected: UUID?
  @ViewState private var drawing: CGRect?
  @ViewState private var freehand = false
  @ViewState private var points: [CGPoint] = []
  @ViewState private var marking = false
  @ViewState private var version: SourceVersion?

  private var url: URL {
    scene?.url ?? (s.reelFiles.indices.contains(file) ? s.reelFiles[file] : URL(fileURLWithPath: "/"))
  }
  private var cut: ReelProposal.Cut? {
    guard let scene, let plan = s.proposal, plan.shots.indices.contains(scene.id) else { return nil }
    return plan.shots[scene.id]
  }
  private var start: Double { cut?.start ?? 0 }
  private var mix: Binding<DetailMix> {
    Binding(get: {
      scene == nil ? s.tuning.mix : (cut?.detailMix ?? s.reel.detailMix ?? .off)
    }, set: { value in
      mode = 2
      if let scene { s.proposal?.shots[scene.id].detailMix = value }
      else { s.tuning.mix = value }
    })
  }
  private var colonies: [Colony] {
    get {
      if let cut { return cut.grade.colonies ?? [] }
      return s.colourSelections[url].flatMap { $0.version == version ? $0.layers : nil } ?? []
    }
    nonmutating set {
      if let scene {
        s.proposal?.shots[scene.id].grade.colonies = newValue.isEmpty ? nil : newValue
      } else if let version {
        s.colourSelections[url] = SourceColonies(version: version, layers: newValue)
      }
    }
  }
  private var rendered: Grade {
    if mode == 0 { return Grade(amount: 0) }
    var g: Grade
    if let cut {
      g = s.reel.previewGrade(cut, result: true)
    } else {
      g = preview.grade ?? .dive
      g.reefLook = s.colorLook == .reefSoft ? .reefSoft : .reefVivid
      g = s.tuning.apply(to: g)
    }
    g.detailMix = mode == 2 ? mix.wrappedValue : nil
    g.colonies = mode == 2 && !colonies.isEmpty ? colonies : nil
    return g
  }

  private func refresh() {
    preview.render(url, time: time, grade: rendered, mask: mode == 2 ? mask : nil,
                   colony: mode == 2 ? colonyMask : nil)
  }

  private func load() {
    preview.stop()
    preview.frame = nil
    preview.message = ""
    drawing = nil
    points = []
    preview.grade = nil
    version = SourceVersion(url)
    selected = colonies.first?.id
    marking = false
    colonyMask = nil
    let duration = AVURLAsset(url: url).duration.seconds
    guard duration.isFinite, duration > 0 else {
      preview.message = "Нет доступной видеодорожки."
      return
    }
    last = max(start, min(duration, start + (cut?.span ?? duration)) - 1.0/30)
    time = min(last, cut?.center ?? duration/2)
    refresh()
    if scene == nil {
      preview.run(["--preview", url.path, String(duration), "{out}"], "Анализ цвета на Mac…") { data in
        preview.grade = try JSONDecoder().decode(Grade.self, from: data)
      }
      refresh()
    }
  }

  private struct Trace: Decodable {
    let path: [ColonyKey]
    let contour: ColonyContour
  }

  private func track(_ box: CGRect, size: CGSize) {
    guard box.width >= 12, box.height >= 12, colonies.count < Colony.limit,
          (!freehand || points.count >= 3), preview.ready(url, at: time),
          version == SourceVersion(url) else {
      preview.message = "Выдели колонию крупнее или проверь исходный файл."
      return
    }
    marking = false
    let anchor = time
    var args: [Double] = [start, last, anchor, box.midX/size.width, box.midY/size.height,
                           box.width/size.width, box.height/size.height]
    if freehand {
      for i in stride(from: 0, to: points.count, by: (points.count+511)/512) {
        args += [points[i].x/size.width, points[i].y/size.height]
      }
    }
    preview.run(["--colony", url.path, "{out}"] + args.map { String($0) },
                "Отслеживание ветвей…") { data in
      guard let trace = try JSONDecoder().decode(Trace?.self, from: data) else {
        preview.message = "Границу не удалось найти. Обведи ветви вручную."
        freehand = true
        return
      }
      let layer = Colony(anchor: anchor, path: trace.path, contour: trace.contour)
      guard layer.valid, version == SourceVersion(url) else { throw CocoaError(.fileReadCorruptFile) }
      mode = 2
      if let existing = colonies.first(where: { $0.overlaps(layer) }) {
        selected = existing.id
        preview.message = "Эта колония уже выделена. Измени оттенок её слоя."
        return
      }
      colonies.append(layer)
      selected = layer.id
      if trace.path.count == 1 { preview.message = "Движение не подтверждено. Акцент только у опорного кадра." }
    }
  }

  private var picture: some View {
    ZStack {
      Color.black
      if let frame = preview.frame {
        Image(decorative: frame, scale: 1).resizable().aspectRatio(contentMode: .fit)
          .overlay {
            GeometryReader { geo in
              let size = geo.size
              let bounds = CGRect(origin: .zero, size: size)
              if tab == 2, mode == 2, colonyMask == nil,
                let layer = colonies.first(where: { $0.id == selected }),
                let outline = layer.outline(at: time)
              {
                let border = Path { path in
                  path.addLines(stride(from: 0, to: outline.count, by: 2).map {
                    CGPoint(x: outline[$0]*size.width, y: outline[$0+1]*size.height)
                  })
                  path.closeSubpath()
                }
                border.stroke(.black.opacity(0.60), lineWidth: 2)
                border.stroke(.white.opacity(0.9), style: StrokeStyle(lineWidth: 1.25, dash: [5,4]))
              }
              if freehand && !points.isEmpty {
                Path { path in path.addLines(points); path.closeSubpath() }.stroke(aqua, lineWidth: 2)
              } else if let drawing {
                Ellipse().stroke(aqua, lineWidth: 2).frame(width: drawing.width, height: drawing.height)
                  .position(x: drawing.midX, y: drawing.midY)
              }
              if marking {
                Color.clear.contentShape(Rectangle()).gesture(DragGesture(minimumDistance: 2)
                  .onChanged { v in
                    if freehand {
                      if points.isEmpty { points.append(v.startLocation) }
                      let p = CGPoint(x: min(size.width, max(0, v.location.x)),
                                      y: min(size.height, max(0, v.location.y)))
                      if let last = points.last, hypot(last.x-p.x, last.y-p.y) >= 2 { points.append(p) }
                      drawing = (drawing ?? CGRect(origin: v.startLocation, size: .zero))
                        .union(CGRect(origin: p, size: .zero)).intersection(bounds)
                    } else {
                      drawing = CGRect(origin: v.startLocation, size: v.translation).standardized.intersection(bounds)
                    }
                  }.onEnded { _ in
                    if let drawing { track(drawing, size: size) }
                    drawing = nil
                    points = []
                  })
              }
            }.clipped()
          }
      }
    }.frame(width: 544, height: 306)
  }

  private var colonyControls: some View {
    VStack(alignment: .leading, spacing: 12) {
      Text(freehand ? "Обведи один куст по краю. Линия замкнётся, когда отпустишь мышь."
           : "Потяни по ветвям одного куста. AquaLens найдёт его границу и создаст один слой.")
        .font(.callout).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
      Picker("Граница", selection: $freehand) {
        Text("Автоматически").tag(false)
        Text("Обвести вручную").tag(true)
      }.labelsHidden().pickerStyle(.segmented)
      Button(marking ? "Отменить выделение" : "Выделить колонию…") {
        marking.toggle()
        if marking { mode = 2; colonyMask = nil; selected = nil }
      }.disabled(preview.busy || colonies.count >= Colony.limit || !preview.ready(url, at: time))
      if !colonies.isEmpty {
        Picker("Слой", selection: $selected) {
          Text("Без контура").tag(UUID?.none)
          ForEach(Array(colonies.enumerated()), id: \.element.id) { i, layer in
            Text("\(i+1) · \(layer.tint.title)").tag(Optional(layer.id))
          }
        }.onChange(of: selected) { _, _ in colonyMask = nil }
      }
      if let layer = colonies.first(where: { $0.id == selected }) {
        let binding = Binding<Colony>(get: { colonies.first { $0.id == layer.id } ?? layer },
          set: { updated in
            mode = 2
            if updated.tint != layer.tint { colonyMask = nil }
            if let index = colonies.firstIndex(where: { $0.id == updated.id }) { colonies[index] = updated }
          })
        Picker("Оттенок", selection: binding.tint) {
          ForEach(Colony.Tint.allCases, id: \.self) { tint in
            Text(tint.title).tag(tint)
          }
        }
        HStack(spacing: 7) {
          ForEach(Colony.Tint.allCases, id: \.self) { tint in
            let rgb = tint.rgb
            Button { binding.wrappedValue.tint = tint } label: {
              Circle().fill(Color(red: rgb.0, green: rgb.1, blue: rgb.2)).frame(width: 25, height: 25)
                .overlay(Circle().stroke(.white, lineWidth: layer.tint == tint ? 2 : 0))
            }.buttonStyle(.plain).help(tint.title).accessibilityLabel(tint.title)
          }
        }
        Level(title: "Сила", value: binding.strength)
        if let a = layer.path.first, let b = layer.path.last {
          Text(String(format: "Отслеживание  %.2f – %.2f с", a.at, b.at)).monospacedDigit()
            .foregroundStyle(layer.position(at: time) == nil ? Color.orange : .secondary)
        }
        HStack {
          Button("К выделению") { time = layer.anchor }
          Button(colonyMask == layer.id ? "Результат" : "Маска") {
            mode = 2
            colonyMask = colonyMask == layer.id ? nil : layer.id
          }
          Button("Удалить", role: .destructive) {
            colonies.removeAll { $0.id == layer.id }
            colonyMask = nil
            selected = colonies.first?.id
          }
        }
      }
    }
  }

  private var settings: some View {
    VStack(alignment: .leading, spacing: 14) {
      Picker("Параметры", selection: $tab) {
        if scene == nil { Text("Баланс").tag(0) }
        Text("Детали").tag(1)
        Text("Кораллы").tag(2)
      }.labelsHidden().pickerStyle(.segmented)
      if tab == 0 {
        Picker("Обработка", selection: $s.colorLook) {
          ForEach(ColorLook.allCases, id: \.self) { Text($0.label).tag($0) }
        }
        Level(title: "Сила коррекции", value: $s.tuning.amount)
        Level(title: "Теплее", value: $s.tuning.warmth, range: -0.5...0.5)
        Level(title: "Контраст", value: $s.tuning.contrast, range: -0.5...0.5)
        if s.colorLook.isReef {
          Level(title: "Риф", value: $s.tuning.reef)
          Level(title: "Чешуя", value: $s.tuning.fauna)
        }
        Button("Сбросить баланс и детали") { s.tuning = WholeTuning() }
      } else if tab == 1 {
        DetailSliders(mix: mix, mask: Binding(get: { mask }, set: { mask = $0; mode = 2 }))
        Text("Палитра меняет оттенок слоя. Нажми на глаз, чтобы увидеть его маску.")
          .font(.callout).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
        if let scene {
          Button("Использовать настройки фильма") {
            s.proposal?.shots[scene.id].detailMix = nil
          }.disabled(cut?.detailMix == nil)
        }
      } else { colonyControls }
      Spacer(minLength: 0)
    }.frame(width: 322)
  }

  var body: some View {
    VStack(alignment: .leading, spacing: 14) {
      HStack {
        Text(scene == nil ? "Только цвет" : "Детали сцены").font(.title2.bold())
        Spacer()
        if scene == nil {
          Picker("Видео", selection: $file) {
            ForEach(s.reelFiles.indices, id: \.self) { i in
              Text(s.reelFiles[i].lastPathComponent).tag(i)
            }
          }.frame(width: 385)
        }
      }
      HStack(alignment: .top, spacing: 20) {
        VStack(spacing: 10) {
          picture
          HStack {
            Slider(value: $time, in: start...max(start+0.001,last)).disabled(last <= start || marking)
            Text(String(format: "%.2f с", time)).monospacedDigit()
          }
          Picker("Кадр", selection: $mode) {
            Text("Исходник").tag(0)
            Text("Без деталей").tag(1)
            Text("Результат").tag(2)
          }.pickerStyle(.segmented).labelsHidden()
          HStack {
            Text(preview.message).lineLimit(2).foregroundStyle(.secondary)
            Spacer()
            if preview.busy { Button("Остановить") { preview.stop(); preview.message = "" } }
          }.frame(height: 32)
        }.frame(width: 544)
        settings
      }.frame(height: 440, alignment: .top)
      HStack {
        Text(scene != nil ? "Правки только для этой сцены. Слои агента видны при воспроизведении."
          : s.colorLook.isReef ? "Баланс и детали для всей очереди. Выбранные колонии только для этого файла."
          : "Проба на местной базе рифа. Агент уточнит цвет при экспорте.")
          .foregroundStyle(.secondary).font(.callout).fixedSize(horizontal: false, vertical: true)
        Spacer()
        Button("Готово") { dismiss() }.keyboardShortcut(.cancelAction)
        if scene == nil {
          Button(s.reelFiles.count == 1 ? "Сохранить копию…" : "Сохранить копии…") {
            s.editingColor = false
            DispatchQueue.main.async { s.onlyColor() }
          }.buttonStyle(.borderedProminent).disabled(preview.busy)
        }
      }
    }.frame(width: 886).padding(20).tint(aqua).preferredColorScheme(.dark)
      .onAppear { load() }
      .onDisappear { preview.stop() }
      .onChange(of: file) { _, _ in load() }
      .onChange(of: tab) { _, _ in marking = false; mask = nil; colonyMask = nil; drawing = nil; points = [] }
      .onChange(of: time) { _, _ in refresh() }
      .onChange(of: mode) { _, value in
        if value != 2 { mask = nil; colonyMask = nil; marking = false }
        refresh()
      }
      .onChange(of: mask) { _, _ in refresh() }
      .onChange(of: colonyMask) { _, _ in refresh() }
      .onChange(of: rendered) { _, _ in refresh() }
  }
}

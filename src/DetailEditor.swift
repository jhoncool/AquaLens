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

// The initial survey and manual selection use no model. Only the explicit
// scene inspection asks the selected colourist to confirm subjects.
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
    tracking?.task.cancel()
    tracking = nil
    trackingMask = false
  }

  func run(_ args: [String], _ text: String, agent: AnalysisAgent = .qwen, then: @escaping (Data) throws -> Void) {
    stop()
    let out = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
    let job = agentProcess(agent)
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

  // A scrub or a switch between shell views only changes the displayed
  // frame. Reuse Vision's pending or completed track for that same scene.
  private struct Geometry: Equatable {
    let url: URL
    let start, span, center: Double
    let focus: String
    let boxes: [[Double]]
    let shell: Bool
    let layers: [ColorPart]?
    let grade: Grade
    let hasSubject, hasReef: Bool
  }
  private var tracking: (key: Geometry, task: Task<ZoneTrack?, Never>)?
  @Published var trackingMask = false

  func render(_ url: URL, time: Double, grade: Grade, mask: DetailChannel?, colony: UUID?,
              actor: WholeScene?, tuning: WholeTuning, turtleMask: Bool,
              fallback: Grade?, cuts: [Double]) {
    renderTask?.cancel()
    trackingMask = false
    let original = cached.flatMap { $0.0 == url && $0.1 == time ? $0.2 : nil }
    renderTask = Task {
      do {
        try await Task.sleep(for: .milliseconds(100))
        let raw = try await Task.detached(priority: .userInitiated) {
          try original ?? Engine.shared.frame(AVURLAsset(url: url), at: time, grade: nil, width: 1280)
        }.value
        try Task.checkCancellation()
        self.cached = (url, time, raw)
        let guide = actor?.guide(tuning, reefLook: grade.reefLook)
        var layer: ZoneTrack?
        if let actor, var anchor = guide, (!actor.box.isEmpty || !actor.reef.isEmpty), grade.amount > 0,
          mask == nil, colony == nil {
          let key = Geometry(url: url, start: actor.start, span: actor.span, center: actor.center,
            focus: actor.focus, boxes: [actor.box, actor.reef] + (actor.actors ?? []).map(\.box),
            shell: actor.showsTurtleLooks, layers: actor.layers, grade: grade,
            hasSubject: anchor.subjectPower > 0, hasReef: anchor.reefPower > 0)
          if tracking?.key != key {
            tracking?.task.cancel()
            anchor.turtleLook = nil
            let input = anchor
            let job = Task.detached(priority: .userInitiated) {
              ZoneTrack(AVURLAsset(url: url), actor.start, actor.span, grade, input,
                        previewTurtle: key.shell)
            }
            tracking = (key, job)
            self.frame = raw
          }
          trackingMask = true
          layer = await tracking?.task.value
          try Task.checkCancellation()
          trackingMask = false
        }
        let track = layer
        let output = try await Task.detached(priority: .userInitiated) {
          let engine = Engine.shared
          guard engine.canRender(grade) else { throw CocoaError(.fileReadCorruptFile) }
          let asset = AVURLAsset(url: url)
          let input = CIImage(cgImage: raw)
          let image = engine.filter(input, grade.resolved(at: time), mask: mask, colonyMask: colony)
          var result = track?.apply(image, time, subject: guide?.subjectPower, reef: guide?.reefPower,
            tone: guide?.accent, actors: guide?.actors, turtleLook: guide?.turtleLook,
            showTurtleMask: turtleMask) ?? image
          if let actor, let fallback, !turtleMask, mask == nil, colony == nil {
            let w = FullMap.Window(start: actor.start, span: actor.span, zones: guide,
              hardStart: cuts.contains { abs($0-actor.start) < 0.00001 },
              hardEnd: cuts.contains { abs($0-actor.end) < 0.00001 })
            let weight = w.weight(time, duration: asset.duration.seconds)
            if weight < 1 {
              result = FullColor.blend(engine.filter(input, fallback.resolved(at: time)), result, weight)
            }
          }
          guard let rendered = engine.context.createCGImage(
            result, from: input.extent, format: .RGBA8, colorSpace: engine.space)
          else { throw CocoaError(.fileReadUnknown) }
          return rendered
        }.value
        try Task.checkCancellation()
        self.frame = output
        if turtleMask && track?.samples.contains(where: { $0.turtle != nil }) != true {
          self.message = "Маска панциря не найдена. Выдели черепаху на другом кадре."
        }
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
      scene == nil ? (subject?.detailMix ?? s.tuning.mix) : (cut?.detailMix ?? s.reel.detailMix ?? .off)
    }, set: { value in
      mode = 2
      if let scene { s.proposal?.shots[scene.id].detailMix = value }
      else if subject?.detailMix != nil { editSubject { $0.detailMix = value } }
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
  @ViewState private var cuts: [Double] = []
  @ViewState private var turtleMask = false
  @ViewState private var actorIndex = 0
  @ViewState private var showLayers = false
  @ViewState private var selectedLayer = 0
  @ViewState private var duration = 0.0

  private var selection: SourceScenes {
    get { s.scenes(for: url) }
    nonmutating set {
      guard newValue.version == version, version == SourceVersion(url) else { return }
      s.colourScenes[url] = newValue
    }
  }
  private var subject: WholeScene? {
    guard scene == nil else { return nil }
    let value = selection
    guard let i = value.index(at: time) else { return nil }
    return value.scenes[i]
  }

  private func editSubject(lock: Bool = true, _ edit: (inout WholeScene) -> Void) {
    var value = selection
    guard let i = value.index(at: time) else { return }
    edit(&value.scenes[i])
    if lock { value.scenes[i].colorLocked = true }
    selection = value
    mode = 2
  }

  private func markTurtle(_ rect: CGRect, _ size: CGSize) {
    marking = false
    guard rect.width >= 12, rect.height >= 12, preview.ready(url, at: time),
      version == SourceVersion(url) else {
      preview.message = "Выдели черепаху целиком, вместе с ластами."
      return
    }
    var value = selection
    let box: [Double] = [rect.minX/size.width, rect.minY/size.height, rect.maxX/size.width, rect.maxY/size.height]
    var marked = WholeScene(at: time, box: box, duration: duration, cuts: cuts)
    if let i = value.index(at: time) {
      let old = value.scenes.remove(at: i)
      marked.start = old.start
      marked.span = old.span
      marked.grade = old.grade
      if marked.grade?.amount == 0 { marked.grade = nil }
      marked.detailMix = old.detailMix
      marked.turtleLook = old.turtleLook ?? .shell
    } else {
      let end = min(marked.end, value.scenes.filter { $0.start > time }.map(\.start).min() ?? duration)
      marked.start = max(marked.start, value.scenes.filter { $0.end <= time }.map(\.end).max() ?? 0)
      marked.span = end - marked.start
    }
    guard value.scenes.count < maxReelScenes, marked.span > 0 else { return }
    value.scenes.append(marked)
    value.scenes.sort { $0.start < $1.start }
    selection = value
    actorIndex = 0
    mode = 2
    preview.message = ""
  }

  private struct Survey: Decodable { let cuts: [Double] }

  private func inspectScenes() {
    let trim = Bundle.main.executableURL!.deletingLastPathComponent().appendingPathComponent("Trim")
    let original = selection
    let look = s.colorLook
    let source = url
    let args = ["--subjects", url.path, String(duration), "{out}", trim.path, look.rawValue]
    preview.run(args, "Колорист проверяет сцены и героев…", agent: look.isReef ? .qwen : s.agent) { data in
      let result = try JSONDecoder().decode(WholeInspection.self, from: data)
      guard source == url, original.version == SourceVersion(url), s.colorLook == look else { return }
      guard !result.scenes.isEmpty else {
        preview.message = "Нет подтверждённых сцен. Можно выделить черепаху вручную."
        return
      }
      var value = original
      let added = result.scenes.filter { new in
        !original.scenes.contains { $0.start < new.end && $0.end > new.start }
      }
      value.scenes += added.prefix(max(0, maxReelScenes - value.scenes.count))
      value.scenes.sort { $0.start < $1.start }
      value.inspected = look
      value.measured = result.grade
      value.cuts = result.cuts
      selection = value
      cuts = result.cuts
      preview.grade = result.grade
      let first = value.scenes.first { $0.turtleLook != nil } ?? value.scenes.first { !$0.box.isEmpty }
      if let first { time = min(last, first.center) }
      mode = 2
      refresh()
    }
  }

  private func wholeGrade(_ shot: WholeScene?) -> Grade {
    s.wholePreviewGrade(shot, base: preview.grade ?? .dive, colonies: colonies, details: mode == 2)
  }

  private var rendered: Grade {
    if mode == 0 { return Grade(amount: 0) }
    if let cut {
      var g = s.reel.previewGrade(cut, result: true)
      g.detailMix = mode == 2 ? mix.wrappedValue : nil
      g.colonies = mode == 2 && !colonies.isEmpty ? colonies : nil
      return g
    }
    return wholeGrade(s.wholeZones ? subject : nil)
  }

  private func refresh() {
    let actor = mode == 2 && s.wholeZones ? subject : nil
    preview.render(url, time: time, grade: rendered, mask: mode == 2 ? mask : nil,
      colony: mode == 2 ? colonyMask : nil, actor: actor, tuning: s.tuning,
      turtleMask: turtleMask && actor?.turtleLook != nil,
      fallback: actor == nil ? nil : wholeGrade(nil), cuts: cuts)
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
    cuts = []
    actorIndex = 0
    showLayers = false
    selectedLayer = 0
    turtleMask = false
    duration = AVURLAsset(url: url).duration.seconds
    guard duration.isFinite, duration > 0 else {
      preview.message = "Нет доступной видеодорожки."
      return
    }
    last = max(start, min(duration, start + (cut?.span ?? duration)) - 1.0/30)
    time = min(last, cut?.center ?? duration/2)
    if scene == nil, selection.inspected == s.colorLook, let measured = selection.measured {
      preview.grade = measured
      cuts = selection.cuts
      if let turtle = selection.scenes.first(where: { $0.turtleLook != nil }) {
        time = min(last,turtle.center)
      }
      refresh()
      return
    }
    refresh()
    if scene == nil {
      preview.run(["--preview", url.path, String(duration), "{out}"], "Анализ цвета на Mac…") { data in
        cuts = try JSONDecoder().decode(Survey.self, from: data).cuts
        let measured = try JSONDecoder().decode(Grade.self, from: data)
        preview.grade = selection.inspected == s.colorLook ? selection.measured ?? measured : measured
        refresh()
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
                Group {
                  if tab == 3 { RoundedRectangle(cornerRadius: 4).stroke(aqua, lineWidth: 2) }
                  else { Ellipse().stroke(aqua, lineWidth: 2) }
                }.frame(width: drawing.width, height: drawing.height)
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
                    if let drawing {
                      if tab == 3 { markTurtle(drawing, size) }
                      else { track(drawing, size: size) }
                    }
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

  private var heroControls: some View {
    VStack(alignment: .leading, spacing: 10) {
      HStack {
        Toggle("Коррекция по зонам", isOn: $s.wholeZones)
        Spacer()
        Button("Найти героев", action: inspectScenes)
          .disabled(!s.wholeZones || preview.busy || marking || selection.inspected == s.colorLook)
      }
      if !selection.scenes.isEmpty {
        Picker("Сцена", selection: Binding(get: { selection.index(at: time) ?? -1 }, set: { i in
          guard selection.scenes.indices.contains(i) else { return }
          time = min(last, selection.scenes[i].center)
        })) {
          Text("Между сценами").tag(-1)
          ForEach(Array(selection.scenes.enumerated()), id: \.offset) { i, item in
            Text(String(format: "%.1f с · %@", item.start, item.title)).tag(i)
          }
        }.disabled(marking)
      }
      HStack {
        Button(marking ? "Отмена" : "Выделить черепаху…") {
          mode = 2
          turtleMask = false
          drawing = nil
          freehand = false
          marking.toggle()
        }.disabled(!s.wholeZones || !preview.ready(url, at: time))
        if let shot = subject, shot.turtleLook != nil {
          Toggle("Маска", isOn: $turtleMask).toggleStyle(.button)
            .disabled(mode != 2 || !s.wholeZones || s.tuning.fauna == 0 || s.tuning.amount == 0
              || shot.actors?.first?.strength == 0)
        }
      }
      if marking {
        Text("Протяни рамку вокруг одной черепахи вместе с ластами.").foregroundStyle(.secondary)
      } else if let shot = subject {
        Toggle("Закрепить цвет сцены", isOn: Binding(get: { shot.colorLocked == true },
          set: { locked in editSubject(lock: false) { $0.colorLocked = locked } }))
          .help("Сохранить выбранную обработку в Resolve без подбора другой палитры.")
        HStack {
          Text(String(format: "%.2f–%.2f с  ·  %@", shot.start, shot.end, shot.title))
            .font(.callout).foregroundStyle(.secondary).lineLimit(1)
          Spacer()
          if let parts = shot.layers, !parts.isEmpty,
            ColorPart.valid(parts, actors: shot.actors?.count ?? 0, reef: shot.reef, habitat: shot.habitat) {
            Button("Слои · \(parts.count)") { showLayers.toggle() }
              .popover(isPresented: $showLayers) {
                LayerGuide(cut: shot, parts: parts, selected: $selectedLayer, source: url)
              }
          }
        }
        if shot.showsTurtleLooks {
          Picker("Черепаха", selection: Binding(get: { shot.turtleLook }, set: { look in
            turtleMask = false
            editSubject { $0.turtleLook = look }
          })) {
            Text("Выкл.").tag(TurtleLook?.none)
            ForEach(TurtleLook.allCases, id: \.self) { look in
              Text(look.title).tag(Optional(look))
            }
          }.pickerStyle(.segmented).disabled(!s.wholeZones)
        }
        if let actors = shot.actors, !actors.isEmpty {
          let index = min(actorIndex, actors.count - 1)
          if actors.count > 1 {
            Picker("Герой", selection: $actorIndex) {
              ForEach(actors.indices, id: \.self) { i in Text(actors[i].name).tag(i) }
            }
          }
          Level(title: "Сила героя", value: Binding(get: { actors[index].strength }, set: { power in
            if power == 0 { turtleMask = false }
            editSubject { $0.actors?[index].strength = power }
          }))
          Picker("Оттенок", selection: Binding(get: { actors[index].palette }, set: { palette in
            editSubject { scene in
              guard var cast = scene.actors, cast.indices.contains(index) else { return }
              cast[index].choosePalette(palette)
              scene.actors = cast
              scene.accent = cast[0].accent
            }
          })) {
            ForEach(Actor.palettes, id: \.self) { value in
              Text(Actor.title(value)).tag(value)
            }
          }.disabled(!s.wholeZones)
        } else if !shot.box.isEmpty {
          Picker("Оттенок героя", selection: Binding(get: { shot.accent ?? "neutral" }, set: { accent in
            editSubject { $0.accent = accent }
          })) {
            Text("Нейтральный").tag("neutral")
            Text("Теплее").tag("warm")
            Text("Холоднее").tag("cool")
          }
        }
        Button("Убрать правки этой сцены") {
          var value = selection
          if let i = value.index(at: time) {
            value.scenes.remove(at: i)
            selection = value
            turtleMask = false
          }
        }
      } else {
        Text("Найди героев в записи или выбери момент и выдели черепаху вручную. Для вида сверху выбери «У дна», для крупного плана сбоку — «Панцирь».")
          .font(.callout).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
      }
      Spacer(minLength: 0)
      Toggle("Искать героев при экспорте", isOn: $s.wholeAnalysis).disabled(!s.wholeZones)
      Toggle("Сравнить пробы цвета", isOn: $s.wholeReview)
        .help("Агент сравнит варианты в Resolve и проверит движение. При выключении сохранится выбранный цвет.")
      Toggle("Сравнивать цвет с учётом глубины", isOn: $s.useDepth)
        .disabled(!s.wholeReview || !s.wholeZones || !s.wholeAdaptive)
        .help("Дополнительная проба для ближнего рифа в обоих режимах. Нужна локальная модель глубины.")
      Toggle("Разрешить запуск Resolve", isOn: $s.launchResolve)
        .help("Для экспорта цвета требуется Resolve. При выключении используется только готовое подключение.")
    }.disabled(preview.busy)
  }

  private var settings: some View {
    VStack(alignment: .leading, spacing: 14) {
      Picker("Параметры", selection: $tab) {
        if scene == nil { Text("Баланс").tag(0) }
        if scene == nil { Text("Герои").tag(3) }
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
        Level(title: "Риф / корпус", value: $s.tuning.reef)
        Level(title: "Герой / стая", value: $s.tuning.fauna)
        Toggle("Адаптация к освещению", isOn: $s.wholeAdaptive)
        Toggle("Коррекция по зонам", isOn: $s.wholeZones)
        Button("Сбросить баланс и детали") { s.tuning = WholeTuning() }
      } else if tab == 1 {
        if scene == nil, subject != nil {
          Toggle("Только для этой сцены", isOn: Binding(
            get: { subject?.detailMix != nil },
            set: { enabled in editSubject { $0.detailMix = enabled ? s.tuning.mix : nil } }))
        }
        DetailSliders(mix: mix, mask: Binding(get: { mask }, set: { mask = $0; mode = 2 }))
        Text("Палитра меняет оттенок слоя. Нажми на глаз, чтобы увидеть его маску.")
          .font(.callout).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
        if let scene {
          Button("Использовать настройки фильма") {
            s.proposal?.shots[scene.id].detailMix = nil
          }.disabled(cut?.detailMix == nil)
        }
      } else if tab == 3 {
        ScrollView { heroControls.frame(minHeight: 378) }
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
            Text(preview.trackingMask ? "Отслеживание героя и маски…" : preview.message).lineLimit(2).foregroundStyle(.secondary)
            Spacer()
            if preview.busy { Button("Остановить") { preview.stop(); preview.message = "" } }
          }.frame(height: 32)
        }.frame(width: 544)
        settings
      }.frame(height: 440, alignment: .top)
      HStack {
        Text(scene != nil ? "Правки только для этой сцены. Слои агента видны при воспроизведении."
          : tab == 3 ? "Выбор героя действует на эту сцену. Варианты Resolve сравниваются при экспорте."
          : "Баланс и детали для всей очереди. Для проверки сцен открой «Герои».")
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
      .onAppear { if scene == nil { tab = 3 }; load() }
      .onDisappear { preview.stop() }
      .onChange(of: file) { _, _ in load() }
      .onChange(of: s.colorLook) { _, _ in if scene == nil { load() } }
      .onChange(of: tab) { _, _ in marking = false; mask = nil; colonyMask = nil; drawing = nil; points = []; turtleMask = false }
      .onChange(of: time) { _, _ in refresh() }
      .onChange(of: subject) { old, new in
        if old?.center != new?.center {
          actorIndex = 0; turtleMask = false
          showLayers = false; selectedLayer = 0
        }
        refresh()
      }
      .onChange(of: turtleMask) { _, _ in refresh() }
      .onChange(of: s.wholeZones) { _, _ in turtleMask = false; refresh() }
      .onChange(of: s.tuning) { _, _ in refresh() }
      .onChange(of: mode) { _, value in
        if value != 2 { mask = nil; colonyMask = nil; marking = false; turtleMask = false }
        refresh()
      }
      .onChange(of: mask) { _, _ in refresh() }
      .onChange(of: colonyMask) { _, _ in refresh() }
      .onChange(of: rendered) { _, _ in refresh() }
  }
}

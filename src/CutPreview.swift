import AVFoundation
import SwiftUI

struct PreviewSelection: Identifiable {
  let id: Int
  let shot: ReelProposal.Cut
  let url: URL
}

// Смотрим сам исходник в диапазоне плана. Переключение цвета не вызывает модель
// и не требует промежуточного файла или повторного анализа масок.
@MainActor private final class CutPlayer: ObservableObject {
  let player = AVPlayer()
  @Published var selectedActor = 0
  @Published var selectedPart = 0
  @Published var showLayers = false
  @Published var elapsed = 0.0
  @Published var mode = 2
  var resume = false
  @Published var playing = false
  @Published var ready = false
  @Published var failed = false
  @Published var hasMask = false
  @Published var hasShell = false
  @Published var showTurtleMask = false
  private var tracking: Task<ZoneTrack?, Never>?
  private var layer: ZoneTrack?
  private var observer: Any?
  private var end: Any?
  private var status: NSKeyValueObservation?
  private var initialView = true
  private var from = 0.0
  private var duration = 0.0

  func prepare(_ url: URL, cut: ReelProposal.Cut, grade: Grade) async {
    from = cut.start
    duration = cut.span
    player.isMuted = true
    let zones = ZoneGuide(
      focus: cut.focus, accent: cut.accent, box: cut.box, reef: cut.reef, center: cut.center,
      subjectPower: 1, reefPower: 1, actors: cut.actors, habitat: cut.habitat,
      layers: cut.layers)
    let job = Task.detached(priority: .userInitiated) {
      ZoneTrack(
        AVURLAsset(url: url), cut.start, cut.span, grade, zones,
        previewTurtle: cut.showsTurtleLooks)
    }
    tracking = job
    let result = await job.value
    guard !job.isCancelled, !Task.isCancelled else { return }
    tracking = nil
    layer = result
    hasMask = result?.samples.contains { $0.mask != nil } ?? false
    hasShell = result?.samples.contains { $0.turtle != nil } ?? false
    let item = AVPlayerItem(url: url)
    item.forwardPlaybackEndTime = CMTime(seconds: from + duration, preferredTimescale: 60000)
    player.replaceCurrentItem(with: item)
    status = item.observe(\.status, options: [.initial, .new]) { [weak self] item, _ in
      if item.status == .failed { Task { @MainActor in self?.failed = true } }
    }
    observer = player.addPeriodicTimeObserver(
      forInterval: CMTime(value: 1, timescale: 15), queue: .main
    ) { [weak self] time in
      Task { @MainActor in
        guard let self, self.playing, time.seconds.isFinite else { return }
        self.elapsed = max(0, min(self.duration, time.seconds - self.from))
      }
    }
    end = NotificationCenter.default.addObserver(
      forName: .AVPlayerItemDidPlayToEndTime, object: item, queue: .main
    ) { [weak self] _ in
      Task { @MainActor in
        guard let self else { return }
        self.playing = false
        self.elapsed = self.duration
      }
    }
    seek(cut.photo ? 0 : cut.center - from)
    initialView = true
    ready = true
  }

  func update(
    _ grade: Grade, stamp: String, subject: Double, reef: Double, tone: String,
    actors: [Actor]? = nil, turtleLook: TurtleLook? = nil
  ) {
    guard let item = player.currentItem else { return }
    let zones = subject > 0 || reef > 0 ? layer : nil
    let mask = showTurtleMask
    item.videoComposition = Engine.shared.composition(
      item.asset,
      local: { image, time in
        let result = zones?.apply(
          image, time, subject: subject, reef: reef, tone: tone, actors: actors,
          turtleLook: turtleLook, showTurtleMask: mask)
        return Engine.shared.hideStamp(result ?? image, stamp)
      }
    ) { (grade, 0) }
  }

  func seek(_ offset: Double) {
    initialView = false
    elapsed = min(max(0, duration - 1.0 / 30), max(0, offset))
    player.seek(
      to: CMTime(seconds: from + elapsed, preferredTimescale: 60000),
      toleranceBefore: .zero, toleranceAfter: .zero)
  }

  func toggle() {
    if playing {
      player.pause()
    } else {
      if initialView || elapsed >= duration - 0.06 { seek(0) }
      player.play()
    }
    playing.toggle()
  }

  func close() {
    tracking?.cancel()
    tracking = nil
    player.pause()
    if let observer { player.removeTimeObserver(observer) }
    if let end { NotificationCenter.default.removeObserver(end) }
    observer = nil
    end = nil
    status = nil
    player.replaceCurrentItem(with: nil)
    layer = nil
  }
}

// Read-only view of the colors used to find details at the anchor.
// A box is the search area. The exported mask also depends on color and motion.
struct LayerGuide: View {
  let cut: WholeScene
  let parts: [ColorPart]
  @Binding var selected: Int
  var thumbnail: Data? = nil
  var source: URL? = nil
  @ViewState private var anchor: NSImage?

  private func name(_ key: ColorPart) -> String {
    switch key.part {
    case "protect": return "Защита цвета"
    case "mark": return "Рисунок"
    case "coral": return "Цвет колонии"
    case "metal": return "Рельеф"
    default: return "Окраска"
    }
  }

  private func owner(_ key: ColorPart) -> String {
    if key.owner == 0 { return cut.habitat == "wreck" ? "Корпус" : "Риф" }
    guard let actors = cut.actors, actors.indices.contains(key.owner - 1) else { return "" }
    return actors[key.owner - 1].name
  }

  private var entries: some View {
    VStack(spacing: 2) {
      ForEach(parts.indices, id: \.self) { index in
        let key = parts[index]
        Button {
          selected = index
        } label: {
          HStack {
            Circle().fill(Color(.sRGB, red: key.rgb[0], green: key.rgb[1], blue: key.rgb[2]))
              .overlay(Circle().stroke(.white.opacity(0.5), lineWidth: 1))
              .frame(width: 15, height: 15)
            Text(name(key)).fontWeight(.medium)
            Spacer()
            Text(owner(key)).foregroundStyle(.secondary).lineLimit(1)
          }.padding(.horizontal, 9).frame(height: 30)
            .background(
              index == selected ? aqua.opacity(0.15) : .clear,
              in: RoundedRectangle(cornerRadius: 6)
            )
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .accessibilityAddTraits(index == selected ? .isSelected : [])
      }
    }
  }

  var body: some View {
    VStack(alignment: .leading, spacing: 10) {
      Text("Цветовые слои").font(.headline)
      if let image = anchor ?? thumbnail.flatMap({ NSImage(data: $0) }), parts.indices.contains(selected) {
        let key = parts[selected]
        Image(nsImage: image).resizable().aspectRatio(contentMode: .fit)
          .overlay {
            ScenePreview.outline(
              key.searchArea(in: cut), key.owner == 0 ? .orange : aqua)
          }
          .clipShape(RoundedRectangle(cornerRadius: 6))
          .frame(width: 352, height: 198)
          .accessibilityLabel("Область поиска · \(owner(key)) · \(name(key))")
      }
      Text(
        "Выбери пробу цвета. Рамка показывает область поиска на опорном кадре. "
          + "Внутри неё слой действует только на близкие оттенки."
      )
      .font(.callout).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
      if parts.count <= 7 {
        entries
      } else {
        ScrollView { entries }.frame(height: 192)
      }
    }.frame(width: 352).padding(16)
      .task(id: cut.center) {
        guard let source else { return }
        anchor = nil
        let time = cut.center
        let frame = await Task.detached(priority: .userInitiated) {
          try? Engine.shared.frame(AVURLAsset(url: source), at: time, grade: nil, width: 704)
        }.value
        if let frame, !Task.isCancelled {
          anchor = NSImage(cgImage: frame, size: .zero)
        }
      }
  }
}

extension ColorPart {
  func searchArea(in cut: ReelProposal.Cut) -> [Double] {
    searchArea(in: WholeScene(cut))
  }

  func searchArea(in cut: WholeScene) -> [Double] {
    let parent: [Double]
    if owner == 0 {
      parent = cut.reef
    } else if let actors = cut.actors, owner > 0, owner <= actors.count {
      parent = actors[owner - 1].box
    } else {
      return []
    }
    guard parent.count == 4, box.count == 4 else { return [] }
    let track = CGRect(
      x: parent[0], y: parent[1], width: parent[2] - parent[0],
      height: parent[3] - parent[1])
    let area = region(track)
    return [area.x, area.y, area.z, area.w]
  }
}

struct CutPreview: View {
  @ObservedObject var s: Studio
  let index: Int
  let cut: ReelProposal.Cut
  let url: URL
  @StateObject private var video = CutPlayer()
  @ViewState private var editingDetails = false
  private var mode: Int { video.mode }

  private var grade: Grade {
    s.reel.previewGrade(current, result: mode == 2)
  }
  private var current: ReelProposal.Cut {
    guard let plan = s.proposal, plan.shots.indices.contains(index) else { return cut }
    return plan.shots[index]
  }
  private var actors: [Actor] {
    guard let plan = s.proposal, plan.shots.indices.contains(index) else { return [] }
    return plan.shots[index].actors ?? []
  }
  private var palette: Binding<String> {
    Binding(
      get: {
        actors.indices.contains(video.selectedActor)
          ? actors[video.selectedActor].palette : "natural"
      },
      set: { value in
        guard actors.indices.contains(video.selectedActor) else { return }
        var cast = actors
        cast[video.selectedActor].choosePalette(value)
        s.proposal?.shots[index].actors = cast
        s.proposal?.shots[index].accent = cast[0].accent
        s.proposal?.shots[index].colorLocked = true
      })
  }
  private var actorPower: Binding<Double> {
    Binding(
      get: {
        actors.indices.contains(video.selectedActor) ? actors[video.selectedActor].strength : 0
      },
      set: { value in
        guard actors.indices.contains(video.selectedActor) else { return }
        s.proposal?.shots[index].actors?[video.selectedActor].strength = value
        s.proposal?.shots[index].colorLocked = true
      })
  }
  private var turtleLook: Binding<TurtleLook?> {
    Binding(
      get: { current.turtleLook },
      set: { value in
        guard s.proposal?.shots.indices.contains(index) == true else { return }
        s.proposal?.shots[index].turtleLook = value
      })
  }
  private var canShowTurtleMask: Bool {
    mode == 2 && s.reel.grade && s.reel.zones && current.turtleLook != nil
      && video.hasShell && s.reel.subjectPower > 0 && (actors.first?.strength ?? 1) > 0
  }
  private var tone: Binding<String> {
    Binding(
      get: {
        guard let plan = s.proposal, plan.shots.indices.contains(index) else { return "neutral" }
        return plan.shots[index].accent ?? "neutral"
      },
      set: { color in
        guard s.proposal?.shots.indices.contains(index) == true else { return }
        s.proposal?.shots[index].accent = color
        s.proposal?.shots[index].colorLocked = true
      })
  }
  private func refresh() {
    if video.showTurtleMask && !canShowTurtleMask { video.showTurtleMask = false }
    let zones = mode == 2 && s.reel.zones && cut.grade.amount > 0
    video.update(
      mode == 0 ? Grade(amount: 0) : grade, stamp: s.stamp,
      subject: zones ? s.reel.subjectPower : 0,
      reef: zones && grade.reefLook == nil ? s.reel.reefPower : 0, tone: tone.wrappedValue,
      actors: actors, turtleLook: zones && s.reel.grade ? current.turtleLook : nil)
  }

  var body: some View {
    VStack(spacing: 14) {
      HStack {
        Text(cut.title).font(.title2.bold()).lineLimit(1)
        Spacer()
        Button("Детали…") {
          if video.playing { video.toggle() }
          editingDetails = true
        }.disabled(!s.reel.zones || !s.reel.grade || cut.grade.amount <= 0 || mode != 2)
        if let parts = cut.layers, !parts.isEmpty,
          ColorPart.valid(parts, actors: actors.count, reef: cut.reef, habitat: cut.habitat)
        {
          Button {
            video.showLayers.toggle()
          } label: {
            Label("Слои · \(parts.count)", systemImage: "square.3.layers.3d")
          }
          .help("Посмотреть пробы цвета и области поиска на кадре")
          .popover(isPresented: $video.showLayers) {
            LayerGuide(cut: WholeScene(cut), parts: parts, selected: $video.selectedPart,
                       thumbnail: cut.thumbnail)
          }
        }
        Picker("Цвет", selection: $video.mode) {
          Text("Исходник").tag(0)
          Text("База").tag(1)
          Text("Результат").tag(2)
        }.pickerStyle(.segmented).labelsHidden().frame(width: 305)
      }
      ZStack {
        Color.black
        Screen(player: video.player)
        if video.failed {
          Text("Не удалось воспроизвести сцену.")
        } else if !video.ready {
          ProgressView("Подготовка сцены…")
        }
      }.frame(width: 720, height: 405).clipShape(RoundedRectangle(cornerRadius: 8))
      if !cut.photo {
        HStack(spacing: 13) {
          Button {
            video.seek(0)
          } label: {
            Image(systemName: "backward.end.fill")
          }.help("К началу сцены")
          Button(action: video.toggle) {
            Image(systemName: video.playing ? "pause.fill" : "play.fill").frame(width: 16)
          }.keyboardShortcut(.space, modifiers: [])
          Slider(value: Binding(get: { video.elapsed }, set: video.seek), in: 0...cut.span) {
            Text("Позиция")
          } onEditingChanged: { moving in
            if moving { video.resume = video.playing }
            if video.resume { video.toggle() }
          }.labelsHidden()
          Text(String(format: "%.1f / %.1f с   ·   1×", video.elapsed, cut.span)).monospacedDigit()
        }.buttonStyle(.plain).disabled(!video.ready || video.failed)
      }
      if cut.grade.amount > 0 {
        HStack(spacing: 18) {
          Toggle("Зоны", isOn: $s.reel.zones)
          Toggle("Закрепить цвет", isOn: Binding(get: { current.colorLocked == true },
            set: { s.proposal?.shots[index].colorLocked = $0 }))
            .help("При экспорте Resolve сохранит выбранную коррекцию этой сцены без автоподбора.")
          if !cut.box.isEmpty {
            power("Герой / стая", $s.reel.subjectPower, aqua)
          }
          if !cut.reef.isEmpty || s.reel.reefLook != nil {
            power(cut.habitat == "wreck" ? "Корпус" : "Кораллы", $s.reel.reefPower, .orange)
          }
          Spacer(minLength: 0)
        }.disabled(mode != 2)
          .help(
            "Сила выделения действует на весь монтаж. Оттенок героя выбирается отдельно для этой сцены."
          )
      }
      if cut.showsTurtleLooks {
        HStack {
          Label("Черепаха", systemImage: "tortoise")
          Picker("Обработка черепахи", selection: turtleLook) {
            Text("Выкл.").tag(TurtleLook?.none)
            ForEach(TurtleLook.allCases, id: \.self) { look in
              Text(look.title).tag(Optional(look))
            }
          }.pickerStyle(.segmented).labelsHidden().frame(width: 260)
            .disabled(!s.reel.zones || !s.reel.grade || mode != 2
              || (video.ready && !video.hasShell && current.turtleLook == nil))
          Toggle(isOn: $video.showTurtleMask) {
            Label("Маска", systemImage: "eye")
          }.toggleStyle(.button)
            .disabled(!canShowTurtleMask)
            .help("Показать области обработки. Панцирь выделен медным, голова и ласты бирюзовым.")
          Spacer()
          Text(video.ready && !video.hasShell ? "Панцирь не найден" : "Только для этой сцены")
            .font(.callout).foregroundStyle(.secondary)
        }
        .help("«У дна» для вида сверху, «Панцирь» для крупного плана сбоку. Цвет и резкость следуют за контуром черепахи.")
      }
      HStack {
        if !actors.isEmpty {
          HStack(spacing: 12) {
            Picker("Герой", selection: $video.selectedActor) {
              ForEach(actors.indices, id: \.self) { i in
                Text(actors[i].name).lineLimit(1).tag(i)
              }
            }.frame(width: 196)
            Picker("Оттенок", selection: palette) {
              ForEach(Actor.palettes, id: \.self) { value in
                Text(Actor.title(value)).tag(value)
              }
            }.frame(width: 202)
            power("Сила", actorPower, aqua).frame(width: 172)
          }.disabled(!s.reel.zones || mode != 2)
            .help("Эти настройки влияют на выбранного героя только в этой сцене.")
        } else if !cut.box.isEmpty {
          Picker("Оттенок героя", selection: tone) {
            Text("Тёплый").tag("warm")
            Text("Нейтральный").tag("neutral")
            Text("Холодный").tag("cool")
          }.frame(width: 244).disabled(!s.reel.zones || mode != 2)
          if cut.focus == "single", video.ready {
            Text(video.hasMask ? "Контур Vision" : "Мягкий акцент по области")
              .font(.callout).foregroundStyle(.secondary)
          }
        } else {
          Text(
            cut.reef.isEmpty
              ? "Общий план" : cut.habitat == "wreck" ? "Детали корпуса" : "Выделение рифа"
          )
          .foregroundStyle(.secondary)
        }
        Spacer()
        Button("Готово") { s.preview = nil }.keyboardShortcut(.cancelAction).controlSize(.large)
      }
    }.padding(20).frame(width: 760).background(Color(red: 0.07, green: 0.10, blue: 0.14))
      .preferredColorScheme(.dark).tint(aqua)
      .task {
        await video.prepare(url, cut: cut, grade: grade)
        refresh()
      }
      .sheet(isPresented: $editingDetails, onDismiss: { refresh() }) {
        DetailEditor(s: s, scene: PreviewSelection(id: index, shot: current, url: url))
      }
      .onChange(of: mode) { _, _ in refresh() }
      .onChange(of: actors) { _, _ in refresh() }
      .onChange(of: current.turtleLook) { _, _ in refresh() }
      .onChange(of: video.showTurtleMask) { _, _ in refresh() }
      .onChange(of: tone.wrappedValue) { _, _ in refresh() }
      .onChange(of: s.reel) { _, _ in refresh() }
      .onDisappear { video.close() }
  }

  private func power(_ title: String, _ value: Binding<Double>, _ tint: Color) -> some View {
    HStack(spacing: 7) {
      Text(title).foregroundStyle(tint)
      Slider(value: value, in: 0...1, step: 0.05).tint(tint).controlSize(.small)
      Text("\(Int((value.wrappedValue*100).rounded()))%").frame(width: 42, alignment: .trailing)
        .monospacedDigit()
    }.disabled(!s.reel.zones)
  }
}

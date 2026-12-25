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
  @Published var elapsed = 0.0
  @Published var mode = 2
  var resume = false
  @Published var playing = false
  @Published var ready = false
  @Published var failed = false
  @Published var hasMask = false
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
      subjectPower: 1, reefPower: 1, actors: cut.actors)
    let job = Task.detached(priority: .userInitiated) {
      ZoneTrack(AVURLAsset(url: url), cut.start, cut.span, grade, zones)
    }
    tracking = job
    let result = await job.value
    guard !job.isCancelled, !Task.isCancelled else { return }
    tracking = nil
    layer = result
    hasMask = result?.samples.contains { $0.mask != nil } ?? false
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
    actors: [Actor]? = nil
  ) {
    guard let item = player.currentItem else { return }
    let zones = subject > 0 || reef > 0 ? layer : nil
    item.videoComposition = Engine.shared.composition(
      item.asset,
      local: { image, time in
        let result = zones?.apply(
          image, time, subject: subject, reef: reef, tone: tone, actors: actors)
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

struct CutPreview: View {
  @ObservedObject var s: Studio
  let index: Int
  let cut: ReelProposal.Cut
  let url: URL
  @StateObject private var video = CutPlayer()
  private var mode: Int { video.mode }

  private var grade: Grade {
    var value = cut.grade
    if !s.reel.grade { value.amount = 0 }
    if !s.reel.adaptive { value.curve = nil }
    return value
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
        cast[video.selectedActor].palette = value
        cast[video.selectedActor].accent =
          ["amber", "olive", "red"].contains(value)
          ? "warm"
          : ["teal", "blue", "violet"].contains(value) ? "cool" : "neutral"
        cast[video.selectedActor].confidence = 100
        s.proposal?.shots[index].actors = cast
        s.proposal?.shots[index].accent = cast[0].accent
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
      })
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
      })
  }
  private func refresh() {
    let zones = mode == 2 && s.reel.zones
    video.update(
      mode == 0 ? Grade(amount: 0) : grade, stamp: s.stamp,
      subject: zones ? s.reel.subjectPower : 0,
      reef: zones ? s.reel.reefPower : 0, tone: tone.wrappedValue, actors: actors)
  }

  var body: some View {
    VStack(spacing: 14) {
      HStack {
        Text(cut.title).font(.title2.bold()).lineLimit(1)
        Spacer()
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
      if !cut.box.isEmpty || !cut.reef.isEmpty {
        HStack(spacing: 18) {
          Toggle("Зоны", isOn: $s.reel.zones)
          if !cut.box.isEmpty {
            power("Герой / стая", $s.reel.subjectPower, aqua)
          }
          if !cut.reef.isEmpty {
            power("Кораллы", $s.reel.reefPower, .orange)
          }
          Spacer(minLength: 0)
        }.disabled(mode != 2)
          .help(
            "Сила выделения действует на весь монтаж. Оттенок героя выбирается отдельно для этой сцены."
          )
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
            }.frame(width: 178)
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
          Text(cut.reef.isEmpty ? "Общий план" : "Выделение рифа").foregroundStyle(.secondary)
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
      .onChange(of: mode) { _, _ in refresh() }
      .onChange(of: actors) { _, _ in refresh() }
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

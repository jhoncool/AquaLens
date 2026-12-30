import AVFoundation
import SwiftUI
import UniformTypeIdentifiers

// Automatic imports already own a new directory. Never let the finishing tools
// write their fixed filenames into a directory chosen in the save panel.
struct MontageOutput {
  let directory: URL
  let movie: URL
  let manualName: String?
  let mode: String

  // Called only after a successful export. Keep the checked file if the
  // destination changed or Finder could not move it into place.
  func keepVerifiedMovie() -> URL? {
    let fm = FileManager.default
    guard fm.fileExists(atPath: movie.path) else { return nil }
    let copy = directory.appendingPathComponent("AquaLens-Verified.mp4")
    do {
      try fm.moveItem(at: movie, to: copy)
      return copy
    } catch { return movie }
  }

  init(destination: URL, automatic: Bool, launchResolve: Bool) throws {
    mode = launchResolve ? "auto" : "auto-quiet"
    let parent = destination.deletingLastPathComponent()
    manualName = automatic ? nil : destination.lastPathComponent
    if automatic {
      directory = parent
    } else {
      let stem = destination.deletingPathExtension().lastPathComponent
      let name = stem.utf8.count <= 190 ? stem + " · AquaLens" : "AquaLens"
      var number = 1
      while true {
        let folder = parent.appendingPathComponent(
          number == 1 ? name : "\(name) \(number)", isDirectory: true)
        do {
          try FileManager.default.createDirectory(
            at: folder, withIntermediateDirectories: false, attributes: [.posixPermissions: 0o700])
          directory = folder
          break
        } catch CocoaError.fileWriteFileExists {
          number += 1
        }
      }
    }
    movie = temporaryMovie(directory.appendingPathComponent(destination.lastPathComponent))
  }
}

private struct MontageResult: Decodable {
  let engine: String
  let choices: [String]?
  let report: Bool?
  let explanation: String?
  let fallback: String?
  let resolveClosed: Bool?
  let maskLibrary: Int?
  let proofEngine: String?
  let maskLibraryError: Bool?
  let needsReview: Int?
  let codec: String?
  let codecFallback: Bool?
  let depthRequested: Bool?
  let depthUsed: Int?
  let depthAvailable: Int?

  var status: String {
    if engine == "Resolve" {
      guard let choices, !choices.isEmpty else { return "Экспорт в DaVinci Resolve" }
      let base = choices.filter { $0 == "A" }.count
      if proofEngine == nil {
        return "Экспорт в DaVinci Resolve · Сцен с цветом AquaLens — \(base), с обработкой Resolve — \(choices.count - base)"
      }
      var note = "Пробы и рендер в DaVinci Resolve · MP4 в AquaLens · Основа \(base), с коррекцией Resolve \(choices.count - base)"
      if depthRequested == true {
        if let used = depthUsed, used > 0 { note += " · Глубина в сценах \(used) из \(choices.count)" }
        else { note += depthAvailable == 0 ? " · Нет подходящей пробы с глубиной" : " · Выбран цвет без глубины" }
      }
      if codecFallback == true { note += " · Резервный кодек " + (codec == "hevc" ? "HEVC" : "H.264") }
      if let needsReview, needsReview > 0 { note += " · Проверить сцен \(needsReview)" }
      if resolveClosed == false { note += " · Resolve остался открыт" }
      if maskLibraryError == true { note += " · Маски для sam-ui не сохранены" }
      return note
    }
    guard engine == "AquaLens" else { return "Нет данных о способе экспорта" }
    return ["Экспорт в AquaLens", explanation].compactMap { $0 }.joined(separator: " · ")
  }
}

struct ReelOptions: Codable, Equatable {
  var seconds = 30
  var clip = 5
  var mode = "video"
  var hold = 2
  var ending = "fade"
  var sound = true
  var grade = true
  var prompt = ""
  var stamp = "crop"
  var codec = "hevc"
  var zones = true
  var calm = true
  var adaptive = true
  var subjectPower = 0.85
  var reefPower = 0.40
  // Missing in older saved plans, which keep their original tracked correction.
  var reefLook: Grade.ReefLook? = .reefVivid
  var detailMix: DetailMix? = DetailMix()

  func previewGrade(_ cut: ReelProposal.Cut, result: Bool) -> Grade {
    previewGrade(cut.grade, habitat: cut.habitat, details: cut.detailMix, result: result)
  }

  func previewGrade(_ original: Grade, habitat: String?, details: DetailMix?, result: Bool) -> Grade {
    var value = original
    if !grade { value.amount = 0 }
    value.detailMix = result && grade && zones ? (details ?? detailMix) : nil
    if !result || !grade || !zones { value.colonies = nil }
    if !adaptive {
      if (value.detailMix != nil || value.colonies != nil),
        value.curve?.contains(where: { $0.accents?.isEmpty == false }) == true {
        value.fixedLighting = true
      } else {
        value.curve = nil
      }
    }
    value.reefLook = result && grade && zones && habitat != "wreck" ? reefLook : nil
    value.vividFilm = value.reefLook == .reefVivid
    value.reefPower = value.reefLook == nil ? nil : reefPower
    value.faunaPower = value.reefLook == nil ? nil : subjectPower
    return value
  }
}

struct ReelProposal: Codable {
  struct Cut: Codable {
    let source, frames: Int
    let center, start, span: Double
    let title, focus: String
    var accent: String?
    let box, reef: [Double]
    let thumbnail: Data
    let photo: Bool
    var grade: Grade
    var detailMix: DetailMix? = nil
    var colorLocked: Bool? = nil
    var turtleLook: TurtleLook? = nil
    var actors: [Actor]? = nil
    var habitat: String? = nil
    var layers: [ColorPart]? = nil
    var event, subject, look: String?
    var confidence: Int?
    var lead: Bool?
    var conditions: [String]?

    var supportsTurtleLook: Bool {
      WholeScene(self).canGradeTurtle
    }

    // The label suggests a control, never an automatic colour change.
    var showsTurtleLooks: Bool {
      WholeScene(self).showsTurtleLooks
    }
  }
  let summary, ending: String
  let sound: Bool
  var shots: [Cut]
  var hero: String?
  var review: DirectorReport?
  var length: Double { Double(shots.reduce(0) { $0 + $1.frames }) / 30 }
}

// Не применяем старые координаты к новому файлу с тем же именем.
struct SourceVersion: Equatable {
  let size: Int?
  let modified: Date?

  init(_ url: URL) {
    let values = try? URL(fileURLWithPath: url.path).resourceValues(forKeys: [
      .fileSizeKey, .contentModificationDateKey,
    ])
    size = values?.fileSize
    modified = values?.contentModificationDate
  }
}

struct StampPicker: View {
  @ObservedObject var s: Studio
  var body: some View {
    Picker("Дата и время", selection: $s.stamp) {
      Text("Убрать · обрезка").tag("crop")
      Text("Размыть штамп").tag("blur")
      Text("Оставить").tag("keep")
    }.help(
      "Обрезка убирает 5 % снизу и по 2,5 % с боков. Размытие скрывает штамп в правом нижнем углу.")
  }
}

struct ScenePreview: View {
  let shot: ReelProposal.Cut
  static func outline(_ box: [Double], _ color: Color) -> some View {
    GeometryReader { g in
      if box.count == 4 {
        Rectangle().stroke(color, lineWidth: 1.3)
          .frame(
            width: max(0, box[2] - box[0]) * g.size.width,
            height: max(0, box[3] - box[1]) * g.size.height
          )
          .offset(x: box[0] * g.size.width, y: box[1] * g.size.height)
      }
    }
  }
  var body: some View {
    HStack(spacing: 10) {
      if let thumb = NSImage(data: shot.thumbnail) {
        Image(nsImage: thumb).resizable().frame(width: 96, height: 54)
          .overlay { Self.outline(shot.reef, .orange) }
          .overlay {
            Self.outline(shot.box, aqua)
            ForEach(Array((shot.actors ?? []).dropFirst().enumerated()), id: \.offset) { _, actor in
              Self.outline(actor.box, .yellow)
            }
          }
          .clipShape(RoundedRectangle(cornerRadius: 5))
      }
      VStack(alignment: .leading, spacing: 5) {
        HStack(spacing: 6) {
          Text(shot.title).fontWeight(.medium).lineLimit(1).help(shot.title)
          if let look = shot.turtleLook {
            Text(look.title).font(.caption.bold()).foregroundStyle(aqua).fixedSize()
          }
        }
        Text(
          String(
            format: "№%d · %02d:%02d · %@ %.1f с", shot.source + 1, Int(shot.start) / 60,
            Int(shot.start) % 60, shot.photo ? "Фото" : "План", Double(shot.frames) / 30)
        )
        .foregroundStyle(.secondary).font(.caption).monospacedDigit()
      }
      Spacer(minLength: 0)
    }
  }
}

struct MontageSheet: View {
  @ViewState private var showMix = false
  @ObservedObject var s: Studio

  var canAsk: Bool {
    !s.reelFiles.isEmpty && !s.analyzing && s.reel.prompt.count <= 1000
      && (!s.limitAgent || s.validSeconds != nil)
  }

  var sources: some View {
    VStack(alignment: .leading, spacing: 10) {
      HStack {
        Text("Исходники (\(s.reelFiles.count))").font(.headline)
        Spacer()
        if !s.reelFiles.isEmpty {
          Button("Очистить") { s.reelFiles = [] }.buttonStyle(.plain).foregroundStyle(.secondary)
            .help("Очистить список и план. Видео останутся на диске.")
        }
        Button("Добавить…") { s.addSources() }
      }
      ScrollView {
        VStack(spacing: 4) {
          if s.reelFiles.isEmpty {
            Text("Добавь одно или несколько видео").foregroundStyle(.secondary).padding(.top, 38)
          }
          ForEach(Array(s.reelFiles.enumerated()), id: \.offset) { index, file in
            HStack {
              Text("\(index+1)").monospacedDigit().foregroundStyle(aqua)
              Text(file.lastPathComponent).lineLimit(1).truncationMode(.middle).help(file.path)
              Spacer()
              Button {
                s.reelFiles.removeAll { $0 == file }
              } label: {
                Image(systemName: "xmark.circle")
              }
              .buttonStyle(.plain).help("Убрать из монтажа")
            }.padding(7).background(.white.opacity(0.055), in: RoundedRectangle(cornerRadius: 6))
          }
        }
      }.frame(height: 99)
      HStack {
        Text("Пожелания для агента").font(.headline)
        Spacer()
        Text("\(s.reel.prompt.count) / 1000").foregroundStyle(
          s.reel.prompt.count > 1000 ? Color.red : Color.secondary
        ).font(.caption)
      }
      TextEditor(text: $s.reel.prompt).font(.body).scrollContentBackground(.hidden)
        .padding(6).frame(height: 74).background(
          .black.opacity(0.26), in: RoundedRectangle(cornerRadius: 8)
        )
        .overlay(RoundedRectangle(cornerRadius: 8).stroke(.white.opacity(0.16)))
      Text(
        s.proposal == nil
          ? "Можно оставить пустым или попросить показать стаю, детали рифа и спокойный финал."
          : "При изменении исходников или пожеланий план нужно будет составить заново."
      )
      .foregroundStyle(.secondary).font(.callout).fixedSize(horizontal: false, vertical: true)
      Toggle("Избегать резких движений", isOn: $s.reel.calm)
        .help("Сдвинуть границы планов к плавным участкам. Скорость видео остаётся 1×.")
      Button(action: s.propose) {
        Label(
          s.proposal == nil ? "Сначала показать план" : "Составить новый план",
          systemImage: "sparkles"
        )
        .fontWeight(.medium).frame(maxWidth: .infinity).padding(.vertical, 3)
      }.controlSize(.large).disabled(!canAsk)
      if s.proposal != nil {
        Button("Сбросить план") { s.discardPlan() }.buttonStyle(.plain).foregroundStyle(aqua)
      }
    }
  }

  var ending: some View {
    Picker("Финал", selection: $s.reel.ending) {
      Text("Плавное затемнение").tag("fade")
      Text("Долгое затемнение").tag("slow")
      Text("Без затемнения").tag("cut")
    }
  }

  func power(_ name: String, _ value: Binding<Double>, _ tint: Color) -> some View {
    HStack {
      Text(name).foregroundStyle(tint).frame(width: 108, alignment: .leading)
      Slider(value: value, in: 0...1, step: 0.05).controlSize(.small).tint(tint)
      Text("\(Int((value.wrappedValue*100).rounded()))%").monospacedDigit().frame(
        width: 40, alignment: .trailing)
    }.disabled(!s.reel.zones)
  }

  func storyboard(_ plan: ReelProposal) -> some View {
    VStack(alignment: .leading, spacing: 9) {
      HStack {
        Text("План агента").font(.headline)
        Spacer()
        Text(String(format: "%.1f с · Сцен %d", plan.length, plan.shots.count)).foregroundStyle(
          aqua
        ).monospacedDigit()
      }
      Text(plan.summary).lineLimit(2).font(.callout).help(plan.summary)
      ScrollView {
        VStack(spacing: 6) {
          ForEach(Array(plan.shots.enumerated()), id: \.offset) { index, cut in
            Button {
              if s.checkPlan(), s.reelFiles.indices.contains(cut.source) {
                s.preview = PreviewSelection(id: index, shot: cut, url: s.reelFiles[cut.source])
              }
            } label: {
              HStack(spacing: 4) {
                ScenePreview(shot: cut)
                Image(systemName: cut.photo ? "eye" : "play.circle").font(.title3).foregroundStyle(
                  aqua)
              }.contentShape(Rectangle())
            }.buttonStyle(.plain).help(
              "Сравнить исходник, базовую коррекцию и выделение героя. Рамки на миниатюре приблизительные."
            )
          }
        }
      }.frame(height: 174)
      Divider()
      Toggle("Коррекция по зонам", isOn: $s.reel.zones).font(.headline)
        .help(
          "Обработать героя, риф и детали корпуса отдельно от воды. Нажми на сцену, чтобы увидеть результат."
        )
      power("Герой / стая", $s.reel.subjectPower, aqua)
      power("Риф и корпус", $s.reel.reefPower, .orange)
      ending
      HStack(spacing: 18) {
        Toggle("Цвет", isOn: $s.reel.grade).help("Базовая коррекция плана")
        adaptation
        Toggle("Звук", isOn: $s.reel.sound).disabled(plan.shots.allSatisfy { $0.photo })
      }
    }
  }

  var adaptation: some View {
    Toggle("Адаптация", isOn: $s.reel.adaptive).disabled(!s.reel.grade)
      .help("Менять коррекцию плавно вместе со светом внутри каждого плана.")
  }

  var preferences: some View {
    VStack(alignment: .leading, spacing: 15) {
      Text("Длительность").font(.headline)
      Toggle("Ограничить длину фильма", isOn: $s.limitAgent)
      if s.limitAgent {
        HStack {
          Text("До")
          TextField("30", text: $s.lengthText).frame(width: 54).multilineTextAlignment(.trailing)
            .accessibilityLabel("Максимальная длина в секундах")
          Text("секунд")
          Stepper(
            "", value: Binding(get: { s.validSeconds ?? 30 }, set: { s.lengthText = String($0) }),
            in: 5...180
          ).labelsHidden()
            .accessibilityLabel("Изменить длительность")
        }
        if s.validSeconds == nil { Text("Введи число от 5 до 180.").foregroundStyle(.orange) }
      } else {
        Text("Длина зависит от событий. Один проплыв можно оставить целиком, несколько встреч собрать в фильм до трёх минут.").foregroundStyle(.secondary)
          .fixedSize(horizontal: false, vertical: true)
      }
      Divider()
      Text("Как пройдёт монтаж").font(.headline)
      Label(
        "Агент выберет сюжет, цвет и порядок сцен, проверит стыки и черновик.",
        systemImage: "sparkles")
      Label("«Начать монтаж» сразу соберёт фильм и сохранит MP4.", systemImage: "film.stack")
      Label(
        "«Сначала показать план» позволит проверить сцены перед сохранением.", systemImage: "eye")
    }.font(.callout).fixedSize(horizontal: false, vertical: true).frame(
      maxWidth: .infinity, alignment: .leading)
  }

  var body: some View {
    VStack(alignment: .leading, spacing: 13) {
      HStack {
        Label("Настройки монтажа", systemImage: "film.stack").font(.title2.bold())
        Button("Детали") { showMix = true }
          .disabled(s.analyzing || !s.reel.zones || !s.reel.grade)
          .popover(isPresented: $showMix) {
            VStack(alignment: .leading) {
              Text("Детали всего фильма").font(.headline)
              DetailSliders(mix: Binding(
                get: { s.reel.detailMix ?? .off }, set: { s.reel.detailMix = $0 }))
              Text("Индивидуальные поправки сцен имеют приоритет.").font(.caption)
            }.padding().frame(width: 355)
          }
        AgentMenu(s: s)
        Menu("План") {
          Button("Быстрый план · один запрос", action: s.quickPlan).disabled(!canAsk)
          Divider()
          Button("Открыть план…", action: s.readPlan)
          Button("Сохранить план…", action: s.writePlan).disabled(s.proposal == nil)
        }.fixedSize().disabled(s.analyzing)
        Spacer()
        if s.proposal?.review != nil && !s.analyzing {
          Button("Как собран план") { s.showReport = true }
        }
        if s.proposal?.review == nil { Text("MP4 · 1080p · 30 кадр/с").foregroundStyle(.secondary) }
      }
      Divider()
      HStack(alignment: .top, spacing: 20) {
        sources.frame(width: 334).disabled(s.analyzing)
        Divider()
        Group {
          if s.analyzing {
            PlanningProgress(status: s.stage, agent: s.agent)
          } else if let plan = s.proposal {
            storyboard(plan)
          } else {
            preferences
          }
        }.frame(width: 342)
      }.frame(height: 413, alignment: .top)
      Divider()
      HStack(spacing: 18) {
        Picker("Риф", selection: $s.reel.reefLook) {
          Text("Красочный").tag(Grade.ReefLook?.some(.reefVivid))
          Text("Мягкий").tag(Grade.ReefLook?.some(.reefSoft))
          Text("По плану").tag(Grade.ReefLook?.none)
        }.help("Палитра рифа во всём фильме. «По плану» оставляет локальные акценты агента.")
        StampPicker(s: s)
        Picker("Сжатие", selection: $s.hevc) {
          Text("HEVC · компактно").tag(true)
          Text("H.264 · совместимость").tag(false)
        }
      }.disabled(s.analyzing)
      if !s.analyzing && s.reelError.isEmpty {
        Label(
          s.proposal == nil ? "Можешь оставить всё как есть. Агент подберёт параметры по исходникам." : "Нажми на сцену для просмотра и правки цвета. Готовый план можно сохранить в меню «План».",
          systemImage: "folder"
        )
        .font(.callout).foregroundStyle(.secondary)
      }
      if !s.reelError.isEmpty { Text(s.reelError).foregroundStyle(.orange).lineLimit(2) }
      HStack {
        if s.analyzing {
          Button("Отменить анализ", action: s.stopAgent).disabled(s.stopping)
        } else {
          Button("Готово") { s.editingReel = false }.keyboardShortcut(.cancelAction)
          Button("Сбросить настройки") {
            s.discardPlan()
            s.reel = ReelOptions()
            s.lengthText = "30"
            s.limitAgent = false
            s.stamp = "crop"
            s.hevc = true
          }
          Spacer()
          Button(s.proposal == nil ? "Начать монтаж…" : "Сохранить фильм…") { s.startMontage() }
            .buttonStyle(.borderedProminent)
            .disabled(
              !canAsk)
        }
      }.controlSize(.large)
    }.padding(21).frame(width: 762).background(Color(red: 0.07, green: 0.10, blue: 0.14))
      .tint(aqua).preferredColorScheme(.dark)
      .modifier(StudioAlert(s: s, inMontage: true))
      .sheet(isPresented: $s.showReport) {
        if let plan = s.proposal, let review = plan.review {
          ReportSheet(plan: plan, report: review)
        }
      }
      .sheet(item: $s.preview) { item in
        CutPreview(s: s, index: item.id, cut: item.shot, url: item.url)
      }
  }
}
extension Studio {
  func pickSources(_ message: String? = nil) -> [URL] {
    let panel = NSOpenPanel()
    if let message { panel.message = message }
    panel.title = "Выбрать видео"
    panel.prompt = reelFiles.isEmpty ? "Выбрать" : "Добавить"
    panel.allowedContentTypes = [.movie, .quickTimeMovie, .mpeg4Movie]
    panel.allowsMultipleSelection = true
    return panel.runModal() == .OK ? panel.urls : []
  }
  func addSources() {
    appendSources(pickSources())
  }

  func montageSettings() {
    cancelPendingImport()
    guard !editingColor, !editingReel, !analyzing else { return }
    editingReel = true
    if proposal != nil { _ = checkPlan() }
  }

  func checkPlan() -> Bool {
    guard proposal != nil else { return false }
    guard sourceVersions == reelFiles.map(SourceVersion.init) else {
      discardPlan()
      reelError = "Исходники изменились. Составь новый план."
      return false
    }
    return true
  }
  private func chooseDestination() -> URL? {
    let save = NSSavePanel()
    save.title = "Куда сохранить монтаж"
    save.allowedContentTypes = [.mpeg4Movie]
    save.nameFieldStringValue = "AquaLens-Highlights.mp4"
    let plan = proposal == nil
      ? "\(agent.label). Агент выберет лучшие моменты." : "Сцены и их порядок взяты из готового плана."
    let finish = proposal != nil && !reel.grade ? "Цвет выключен."
      : (launchResolve ? "Для цвета AquaLens подключится к DaVinci Resolve и закроет его после экспорта."
                       : "Для цвета понадобится готовое фоновое подключение к DaVinci Resolve.")
    save.message = "\(plan) \(finish) Рядом с фильмом появится папка с планом и материалами монтажа."
    save.prompt = proposal == nil ? "Начать монтаж" : "Сохранить фильм"
    return save.runModal() == .OK ? save.url : nil
  }
  func discardPlan() {
    showReport = false
    preview = nil
    proposal = nil
    sourceVersions = []
    if var manual = savedReel {
      manual.prompt = reel.prompt
      manual.calm = reel.calm
      savedReel = nil
      reel = manual
    }
    reelError = ""
  }
  func propose() {
    guard editingReel else { return }
    runMontage(preparing: true)
  }
  func quickPlan() {
    guard editingReel else { return }
    runMontage(preparing: true, quick: true)
  }

  func startMontage() {
    guard !editingColor, !analyzing else { return }
    cancelPendingImport()
    if !editingReel && reelFiles.isEmpty {
      appendSources(pickSources("Выбери исходники для одного короткого фильма."))
    }
    guard !reelFiles.isEmpty, validRequest(), let destination = chooseDestination() else { return }
    startMontage(to: destination)
  }

  func startMontage(to destination: URL, automatic: Bool = false) {
    guard !analyzing, !reelFiles.isEmpty, validRequest() else { return }
    guard !reelFiles.contains(where: { sameFile($0, destination) }) else {
      presentError("Выбери другое имя, чтобы сохранить оригинал.")
      return
    }
    outputs = []
    expectedOutputs = 1
    runMontage(preparing: proposal == nil, destination: destination, automatic: automatic)
  }

  func readMontageResult(in directory: URL) {
    let result = directory.appendingPathComponent("result.json")
    colorReport = nil
    lastMasks = nil
    guard let data = try? Data(contentsOf: result),
      let summary = try? JSONDecoder().decode(MontageResult.self, from: data)
    else {
      finishStatus = "Нет данных о способе экспорта"
      return
    }
    finishStatus = summary.status
    if (summary.maskLibrary ?? 0) > 0 { lastMasks = directory.appendingPathComponent("Masks") }
    if summary.fallback == "Accessibility permission unavailable" { needsResolveAccess = true }
    let report = directory.appendingPathComponent("AquaLens-Color.html")
    if summary.report == true, FileManager.default.isReadableFile(atPath: report.path) {
      colorReport = report
    }
  }

  private func validRequest() -> Bool {
    guard reel.prompt.count <= 1000, !limitAgent || validSeconds != nil else {
      presentError(
        "Проверь настройки монтажа. Пожелания могут занимать до 1000 символов, длина фильма — от 5 до 180 секунд."
      )
      return false
    }
    if proposal != nil && !checkPlan() {
      presentError("Исходники изменились. Запусти монтаж заново.")
      return false
    }
    return true
  }

  // Без адреса назначения завершаем работу на плане для предварительного просмотра.
  // Если адрес выбран заранее, передаём результат пяти этапов сразу в экспорт.
  private func runMontage(
    preparing: Bool, quick: Bool = false, destination: URL? = nil, automatic: Bool = false,
    localPreview: Bool = false
  ) {
    guard !analyzing, !reelFiles.isEmpty, validRequest() else { return }
    let files = reelFiles
    let versions = files.map(SourceVersion.init)
    let targetVersion = destination.map(SourceVersion.init)
    let plan = preparing ? nil : proposal
    guard preparing || (plan != nil && destination != nil) else { return }
    retryFinish = nil
    var options = reel
    options.codec = hevc ? "hevc" : "h264"
    options.stamp = stamp
    if preparing {
      options.grade = true
      options.seconds = limitAgent ? (validSeconds ?? 30) : 180
    }
    reelError = ""
    var items = [[String: Any]]()
    for file in files {
      let source = AVURLAsset(url: file)
      guard source.isPlayable, source.duration.seconds.isFinite, source.duration.seconds > 0.3,
        !source.tracks(withMediaType: .video).isEmpty
      else {
        presentError("Не удалось прочитать видео «\(file.lastPathComponent)».")
        return
      }
      items.append([
        "path": file.path, "duration": source.duration.seconds,
        "audio": !source.tracks(withMediaType: .audio).isEmpty,
      ])
    }
    let tmp: URL
    let output: MontageOutput?
    if preparing {
      output = nil
      tmp = FileManager.default.temporaryDirectory.appendingPathComponent(
        "aqualens-\(UUID().uuidString).json")
    } else if let destination, let plan {
      do {
        let target = try MontageOutput(
          destination: destination, automatic: automatic, launchResolve: launchResolve)
        output = target
        tmp = target.movie
        // The editable cut remains available even after an interrupted render.
        // An optional sidecar must never block the movie.
        do {
          let path = target.directory.appendingPathComponent("AquaLens-Plan.json")
          try JSONEncoder().encode(planDocument(plan)).write(to: path, options: .withoutOverwriting)
        } catch {
          AutoEdition.log("Не удалось сохранить копию плана · " + error.localizedDescription)
        }
      } catch {
        presentError("Не удалось создать папку монтажа. " + error.localizedDescription)
        return
      }
    } else {
      return
    }
    let job = agentProcess(preparing && !automatic ? agent : .qwen)
    let pipe = progressPipe(for: job)
    activity = preparing ? "Агент составляет план" : "Собираем фильм"
    stage =
      preparing
      ? (quick ? "Быстрый план…" : "1/5 · Исследователь · Подготовка") : "Подготовка монтажа…"
    analyzing = true
    job.terminationHandler = { [weak self] proc in
      pipe.fileHandleForReading.readabilityHandler = nil
      DispatchQueue.main.async {
        defer {
          if proc.terminationStatus == 0, let output, !localPreview, let url = output.keepVerifiedMovie() {
            self?.presentError("Готовый фильм сохранён в папке проекта. " + url.path)
          } else { try? FileManager.default.removeItem(at: tmp) }
        }
        guard let self, self.finishAgent() else { return }
        guard proc.terminationStatus == 0 else {
          if let output, let destination, self.pausedFinish(in: output.directory, retry: { [weak self] draft in
            guard let self else { return }
            guard files == self.reelFiles, versions == files.map(SourceVersion.init) else {
              self.presentError("Исходники изменились. Обнови план монтажа.")
              return
            }
            guard draft || targetVersion == SourceVersion(destination) else {
              self.presentError("Файл назначения изменился. Выбери место для новой копии.")
              return
            }
            // The first automatic attempt already owns the Resolve folder.
            // A retry uses its own sidecar, keeping the same destination MP4.
            self.runMontage(preparing: false, destination: destination, localPreview: draft)
          }) { return }
          let hint =
            preparing ? self.agent.troubleshooting : "Проверь доступ к файлам и место на диске."
          self.presentError("Ошибка на этапе «\(self.stage)». \(hint)")
          return
        }
        guard files == self.reelFiles, versions == files.map(SourceVersion.init) else {
          self.presentError("Исходники изменились во время работы. Запусти монтаж заново.")
          return
        }
        if preparing {
          guard let data = try? Data(contentsOf: tmp),
            let answer = try? JSONDecoder().decode(ReelProposal.self, from: data),
            !answer.shots.isEmpty,
            answer.shots.allSatisfy({ files.indices.contains($0.source) && $0.frames > 0 })
          else {
            self.presentError("Не удалось прочитать план агента.")
            return
          }
          if self.savedReel == nil { self.savedReel = self.reel }
          self.reel.ending = answer.ending
          self.reel.sound = answer.sound
          self.reel.grade = true
          self.sourceVersions = versions
          self.proposal = answer
          if let destination {
            self.runMontage(preparing: false, destination: destination, automatic: automatic)
          }
        } else if let destination, let output {
          if localPreview {
            self.showLocalPreview(output.directory)
            return
          }
          guard targetVersion == SourceVersion(destination) else {
            self.presentError("Файл назначения изменился во время экспорта.")
            return
          }
          do {
            try commitMovie(tmp, destination)
            self.outputs = [destination]
            self.readMontageResult(in: output.directory)
            if automatic {
              AutoEdition.log("Фильм · " + destination.path)
              if AutoEdition.batch { DispatchQueue.main.async { exit(0) } }
            } else {
              NSWorkspace.shared.open(destination)
            }
          } catch { self.presentError(error.localizedDescription) }
        }
      }
    }
    do {
      var request: [String: Any] = [
        "inputs": items,
        "options": try JSONSerialization.jsonObject(with: JSONEncoder().encode(options)),
      ]
      if let plan {
        request["proposal"] = try JSONSerialization.jsonObject(with: JSONEncoder().encode(plan))
        request["studio"] = try JSONSerialization.jsonObject(
          with: JSONEncoder().encode(finishingOptions(preview: localPreview)))
      }
      request["manualMovie"] = output?.manualName
      let data = try JSONSerialization.data(withJSONObject: request)
      let input = Pipe()
      job.standardInput = input
      let scripts = Bundle.main.resourceURL!
      let trim = Bundle.main.executableURL!.deletingLastPathComponent().appendingPathComponent(
        "Trim"
      ).path
      let director = scripts.appendingPathComponent("director.py").path
      if preparing {
        job.arguments =
          quick
          ? ["-B", director, "prepare", tmp.path]
          : ["-B", scripts.appendingPathComponent("pipeline.py").path, tmp.path, trim]
      } else if let output {
        job.arguments = ["-B", director, output.mode, tmp.path, trim]
      }
      try job.run()
      agentTask = job
      if destination != nil { editingReel = false }
      DispatchQueue.global().async {
        defer { try? input.fileHandleForWriting.close() }
        try? input.fileHandleForWriting.write(contentsOf: data)
      }
    } catch {
      pipe.fileHandleForReading.readabilityHandler = nil
      analyzing = false
      presentError(error.localizedDescription)
    }
  }
}

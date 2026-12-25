import AVFoundation
import SwiftUI
import UniformTypeIdentifiers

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
    let grade: Grade
  }
  let summary, ending: String
  let sound: Bool
  var shots: [Cut]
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
  func outline(_ box: [Double], _ color: Color) -> some View {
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
          .overlay { outline(shot.reef, .orange) }
          .overlay { outline(shot.box, aqua) }
          .clipShape(RoundedRectangle(cornerRadius: 5))
      }
      VStack(alignment: .leading, spacing: 5) {
        Text(shot.title).fontWeight(.medium).lineLimit(1).help(shot.title)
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
          s.proposal == nil ? "Пусть агент решит" : "Предложить другой план",
          systemImage: "sparkles"
        )
        .fontWeight(.semibold).frame(maxWidth: .infinity).padding(.vertical, 3)
      }.controlSize(.large).buttonStyle(.borderedProminent).disabled(!canAsk)
      if s.proposal == nil {
        Toggle("Ограничить план агента до \(s.lengthText) с", isOn: $s.limitAgent).font(.callout)
          .lineLimit(1)
      } else {
        Button("Вернуться к настройкам") { s.discardPlan() }.buttonStyle(.plain).foregroundStyle(
          aqua)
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
        .help("Усилить героя и риф отдельно от воды. Нажми на сцену, чтобы увидеть результат.")
      power("Герой / стая", $s.reel.subjectPower, aqua)
      power("Кораллы", $s.reel.reefPower, .orange)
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

  var manual: some View {
    VStack(alignment: .leading, spacing: 10) {
      Text("Свои настройки").font(.headline)
      Text("Или нажми «Пусть агент решит». Перед экспортом увидишь план с кадрами и разметкой.")
        .font(.callout).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
      Divider()
      HStack {
        Text("Желаемая длина")
        Spacer()
        TextField("30", text: $s.lengthText).frame(width: 54).multilineTextAlignment(.trailing)
        Text("с")
        Stepper(
          "", value: Binding(get: { s.validSeconds ?? 30 }, set: { s.lengthText = String($0) }),
          in: 5...180
        ).labelsHidden()
      }
      HStack {
        ForEach([15, 30, 45, 60], id: \.self) { n in
          Button {
            s.lengthText = String(n)
          } label: {
            Text("\(n) с").frame(maxWidth: .infinity)
          }
        }
      }
      Text(
        s.validSeconds == nil
          ? "Введи целое число от 5 до 180."
          : "От 5 до 180 с. Если материала мало, ролик будет короче."
      ).font(.caption).foregroundStyle(s.validSeconds == nil ? Color.orange : Color.secondary)
        .fixedSize(horizontal: false, vertical: true)
      Divider()
      Picker("Стоп-кадры", selection: $s.reel.mode) {
        Text("Без стоп-кадров").tag("video")
        Text("На выбор агента").tag("mixed")
        Text("Только стоп-кадры").tag("photos")
      }
      if s.reel.mode != "photos" {
        Picker("Темп", selection: $s.reel.clip) {
          Text("Быстрый · 3 с").tag(3)
          Text("Средний · 5 с").tag(5)
          Text("Спокойный · 8 с").tag(8)
        }
      }
      if s.reel.mode != "video" {
        Stepper("Стоп-кадр · \(s.reel.hold) с", value: $s.reel.hold, in: 1...5)
      }
      ending
      Divider()
      HStack {
        Toggle("Базовый цвет", isOn: $s.reel.grade)
        adaptation
      }
      Toggle("Коррекция по зонам", isOn: $s.reel.zones)
        .help("Дополнительно выделить животное и риф по подсказкам агента.")
      Toggle("Исходный звук", isOn: $s.reel.sound).disabled(s.reel.mode == "photos")
    }
  }
  var body: some View {
    VStack(alignment: .leading, spacing: 13) {
      HStack {
        Label("Автомонтаж", systemImage: "film.stack").font(.title2.bold())
        Menu("План") {
          Button("Открыть план…", action: s.readPlan)
          Button("Сохранить план…", action: s.writePlan).disabled(s.proposal == nil)
        }.fixedSize().disabled(s.analyzing)
        Spacer()
        Text("MP4 · 1920 × 1080 · 30 кадр/с").foregroundStyle(.secondary)
      }
      Divider()
      HStack(alignment: .top, spacing: 20) {
        sources.frame(width: 334).disabled(s.analyzing)
        Divider()
        Group {
          if s.analyzing {
            VStack(spacing: 18) {
              ProgressView()
              Text(s.stage).font(.headline).multilineTextAlignment(.center)
              Text("Агент составляет план. Видео пока не экспортируется.").foregroundStyle(
                .secondary
              ).multilineTextAlignment(.center)
            }.frame(maxWidth: .infinity, maxHeight: .infinity)
          } else if let plan = s.proposal {
            storyboard(plan)
          } else {
            manual
          }
        }.frame(width: 342)
      }.frame(height: 413, alignment: .top)
      Divider()
      HStack(spacing: 28) {
        StampPicker(s: s)
        Picker("Сжатие", selection: $s.hevc) {
          Text("HEVC · компактно").tag(true)
          Text("H.264 · совместимость").tag(false)
        }
      }.disabled(s.analyzing)
      if !s.analyzing && s.reelError.isEmpty {
        Label(
          "После нажатия «Начать монтаж» выбери папку. Имя файла уже будет заполнено.",
          systemImage: "folder"
        )
        .font(.callout).foregroundStyle(.secondary)
      }
      if !s.reelError.isEmpty { Text(s.reelError).foregroundStyle(.orange).lineLimit(2) }
      HStack {
        if s.analyzing {
          Button("Отменить анализ", action: s.stopAgent).disabled(s.stopping)
        } else {
          Button("Закрыть") { s.editingReel = false }.keyboardShortcut(.cancelAction)
          Button("Сбросить настройки") {
            s.discardPlan()
            s.reel = ReelOptions()
            s.lengthText = "30"
            s.limitAgent = false
            s.stamp = "crop"
            s.hevc = true
          }
          Spacer()
          Button("Начать монтаж…") { s.startMontage() }.buttonStyle(.borderedProminent)
            .disabled(
              s.reelFiles.isEmpty
                || (s.proposal == nil && s.validSeconds == nil) || s.reel.prompt.count > 1000)
        }
      }.controlSize(.large)
    }.padding(21).frame(width: 762).background(Color(red: 0.07, green: 0.10, blue: 0.14))
      .tint(aqua).preferredColorScheme(.dark)
      .sheet(item: $s.preview) { item in
        CutPreview(s: s, index: item.id, cut: item.shot, url: item.url)
      }
  }
}
extension Studio {
  func pickSources(_ message: String? = nil) -> [URL] {
    let panel = NSOpenPanel()
    if let message { panel.message = message }
    panel.title = "Добавить видео"
    panel.prompt = "Добавить"
    panel.allowedContentTypes = [.movie, .quickTimeMovie, .mpeg4Movie]
    panel.allowsMultipleSelection = true
    return panel.runModal() == .OK ? panel.urls : []
  }
  func addSources() {
    for file in pickSources() where !reelFiles.contains(file) { reelFiles.append(file) }
  }
  func montage() {
    guard !editingReel, !analyzing, progress == nil else { return }
    if proposal != nil {
      if playing { toggle() }
      editingReel = true
      _ = checkPlan()
      return
    }
    prepareMontage(url.map { [$0] } ?? [])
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
  func prepareMontage(_ files: [URL]) {
    guard !editingReel, !analyzing, progress == nil else { return }
    if playing { toggle() }
    discardPlan()
    reelFiles = files
    reelError = ""
    editingReel = true
  }
  private func chooseDestination() -> URL? {
    let save = NSSavePanel()
    save.title = "Куда сохранить монтаж"
    save.allowedContentTypes = [.mpeg4Movie]
    save.nameFieldStringValue = "AquaLens-Highlights.mp4"
    save.message = "Выбери папку для готового ролика. Предложенное имя можно оставить."
    save.prompt = "Начать монтаж"
    return save.runModal() == .OK ? save.url : nil
  }
  func discardPlan() {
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
    runMontage(preparing: true)
  }
  func startMontage() {
    runMontage(preparing: false)
  }

  private func runMontage(preparing: Bool) {
    guard editingReel, !analyzing, progress == nil, !reelFiles.isEmpty, reel.prompt.count <= 1000
    else { return }
    if !preparing, proposal != nil, !checkPlan() { return }
    let files = reelFiles
    let versions = files.map(SourceVersion.init)
    let plan = preparing ? nil : proposal
    var options = reel
    options.codec = hevc ? "hevc" : "h264"
    options.stamp = stamp
    if preparing {
      guard !limitAgent || validSeconds != nil else { return }
      options.seconds = limitAgent ? (validSeconds ?? 30) : 180
    } else if plan == nil {
      guard let seconds = validSeconds else { return }
      options.seconds = seconds
    }
    reelError = ""
    var items = [[String: Any]]()
    for file in files {
      let source = AVURLAsset(url: file)
      guard source.isPlayable, source.duration.seconds.isFinite, source.duration.seconds > 0.3,
        !source.tracks(withMediaType: .video).isEmpty
      else {
        reelError = "Не удалось прочитать видео " + file.lastPathComponent
        return
      }
      items.append([
        "path": file.path, "duration": source.duration.seconds,
        "audio": !source.tracks(withMediaType: .audio).isEmpty,
      ])
    }
    let target: URL
    let tmp: URL
    if preparing {
      target = FileManager.default.temporaryDirectory.appendingPathComponent(
        "aqualens-\(UUID().uuidString).json")
      tmp = target
    } else {
      guard let dest = chooseDestination() else { return }
      target = dest
      tmp = temporaryMovie(target)
      let destURL = target.resolvingSymlinksInPath().standardizedFileURL
      let id = try? destURL.resourceValues(forKeys: [.fileResourceIdentifierKey])
        .fileResourceIdentifier
      for source in files + [url].compactMap({ $0 }) {
        let other = try? source.resourceValues(forKeys: [.fileResourceIdentifierKey])
          .fileResourceIdentifier
        guard destURL != source.resolvingSymlinksInPath().standardizedFileURL,
          id?.isEqual(other) != true
        else {
          reelError = "Выбери другое имя, чтобы сохранить оригинал."
          return
        }
      }
    }
    let job = agentProcess()
    let pipe = Pipe()
    job.standardOutput = pipe
    job.standardError = FileHandle.nullDevice
    stage = preparing ? "Подготовка кадров…" : "Подготовка монтажа…"
    analyzing = true
    if !preparing { result = nil }
    pipe.fileHandleForReading.readabilityHandler = { [weak self] handle in
      let bytes = handle.availableData
      if bytes.isEmpty {
        handle.readabilityHandler = nil
        return
      }
      if let text = String(data: bytes, encoding: .utf8)?.split(separator: "\n").last {
        DispatchQueue.main.async {
          if self?.stopping == false && self?.agentTask === job { self?.stage = String(text) }
        }
      }
    }
    job.terminationHandler = { [weak self] proc in
      pipe.fileHandleForReading.readabilityHandler = nil
      DispatchQueue.main.async {
        defer { try? FileManager.default.removeItem(at: tmp) }
        guard let self, self.finishAgent() else { return }
        guard proc.terminationStatus == 0 else {
          if preparing {
            self.reelError =
              "Не удалось получить план. Проверь установку агента и доступ к видео. Можно попробовать ещё раз."
          } else {
            self.error =
              "Монтаж прерван на этапе «" + self.stage
              + "». Проверь доступ к файлам, установку агента и место на диске."
          }
          return
        }
        if preparing {
          guard let data = try? Data(contentsOf: tmp),
            let answer = try? JSONDecoder().decode(ReelProposal.self, from: data),
            !answer.shots.isEmpty,
            answer.shots.allSatisfy({ files.indices.contains($0.source) && $0.frames > 0 }),
            files == self.reelFiles, versions == files.map(SourceVersion.init)
          else {
            self.reelError = "Не удалось прочитать план агента."
            return
          }
          if self.savedReel == nil { self.savedReel = self.reel }
          self.reel.ending = answer.ending
          self.reel.sound = answer.sound
          self.reel.grade = true
          self.sourceVersions = versions
          self.proposal = answer
        } else {
          do {
            try commitMovie(tmp, target)
            self.result = target
            NSWorkspace.shared.open(target)
          } catch { self.error = error.localizedDescription }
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
      }
      let data = try JSONSerialization.data(withJSONObject: request)
      let input = Pipe()
      job.standardInput = input
      let scripts = Bundle.main.resourceURL!
      let trim = Bundle.main.executableURL!.deletingLastPathComponent().appendingPathComponent(
        "Trim"
      ).path
      let director = scripts.appendingPathComponent("director.py").path
      if preparing {
        job.arguments = ["-B", director, "prepare", tmp.path]
      } else if plan != nil {
        job.arguments = ["-B", director, "export", tmp.path, trim]
      } else {
        job.arguments = ["-B", scripts.appendingPathComponent("reel.py").path, tmp.path, trim]
      }
      try job.run()
      agentTask = job
      if !preparing { editingReel = false }
      DispatchQueue.global().async {
        defer { try? input.fileHandleForWriting.close() }
        try? input.fileHandleForWriting.write(contentsOf: data)
      }
    } catch {
      pipe.fileHandleForReading.readabilityHandler = nil
      analyzing = false
      reelError = error.localizedDescription
    }
  }
}

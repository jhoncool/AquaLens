import AVFoundation
import SwiftUI
import UniformTypeIdentifiers

struct ReelOptions: Codable {
  var seconds = 30
  var clip = 5
  var mode = "video"
  var hold = 2
  var ending = "fade"
  var sound = true
  var grade = true
  var prompt = ""
}

struct MontageSheet: View {
  @ObservedObject var s: Studio
  var body: some View {
    VStack(alignment: .leading, spacing: 16) {
      HStack {
        Label("Автомонтаж", systemImage: "film.stack").font(.title2.bold())
        Spacer()
        Text("MP4   ·   1920 × 1080   ·   30 кадр/с").foregroundStyle(.secondary)
      }
      Divider()
      HStack(alignment: .top, spacing: 22) {
        VStack(alignment: .leading, spacing: 12) {
          HStack {
            Text("Исходники (\(s.reelFiles.count))").font(.headline)
            Spacer()
            Button("Добавить…") { s.addSources() }
          }
          ScrollView {
            VStack(spacing: 5) {
              ForEach(s.reelFiles, id: \.self) { file in
                HStack {
                  Image(systemName: "film").foregroundStyle(aqua)
                  Text(file.lastPathComponent).lineLimit(1).truncationMode(.middle).help(file.path)
                  Spacer()
                  Button {
                    s.reelFiles.removeAll { $0 == file }
                  } label: {
                    Image(systemName: "xmark.circle")
                  }
                  .buttonStyle(.plain).help("Убрать из монтажа")
                }.padding(8).background(.white.opacity(0.05), in: RoundedRectangle(cornerRadius: 6))
              }
            }
          }.frame(height: 116)
          Text("Пожелания для агента").font(.headline)
          TextEditor(text: $s.reel.prompt).font(.body).scrollContentBackground(.hidden)
            .padding(7).frame(height: 112)
            .background(.black.opacity(0.26), in: RoundedRectangle(cornerRadius: 8))
            .overlay(RoundedRectangle(cornerRadius: 8).stroke(.white.opacity(0.16)))
          Text(
            "Например, начни с общего плана рифа, выдели черепаху и закончи её плавным уходом вдаль."
          )
          .font(.callout).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
          HStack {
            Text("Необязательно").foregroundStyle(.secondary)
            Spacer()
            Text("\(s.reel.prompt.count) / 1000").foregroundStyle(
              s.reel.prompt.count > 1000 ? Color.red : Color.secondary)
          }.font(.caption)
        }.frame(width: 315)
        Divider()
        VStack(alignment: .leading, spacing: 13) {
          HStack {
            Text("Желаемая длина").font(.headline)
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
          Picker("Финал", selection: $s.reel.ending) {
            Text("Плавное затемнение").tag("fade")
            Text("Долгое затемнение").tag("slow")
            Text("Без затемнения").tag("cut")
          }
          Divider()
          Toggle("Автокоррекция цвета", isOn: $s.reel.grade)
          Toggle("Исходный звук", isOn: $s.reel.sound).disabled(s.reel.mode == "photos")
        }.frame(width: 308)
      }.frame(height: 400, alignment: .top)
      Divider()
      HStack {
        Button("Сохранить как…") { s.chooseDestination() }
        Text(s.destination?.path ?? "Выбери файл для готового ролика").lineLimit(1).truncationMode(
          .middle
        ).foregroundStyle(.secondary)
      }
      if !s.reelError.isEmpty { Text(s.reelError).foregroundStyle(.orange).lineLimit(2) }
      HStack {
        Button("Отмена") { s.editingReel = false }.keyboardShortcut(.cancelAction)
        Button("Сбросить настройки") {
          s.reel = ReelOptions()
          s.lengthText = "30"
        }
        Spacer()
        Button("Начать монтаж") { s.startMontage() }.buttonStyle(.borderedProminent)
          .disabled(
            s.destination == nil || s.reelFiles.isEmpty || s.validSeconds == nil
              || s.reel.prompt.count > 1000)
      }.controlSize(.large)
    }.padding(22).frame(width: 720).background(Color(red: 0.07, green: 0.10, blue: 0.14)).tint(aqua)
      .preferredColorScheme(.dark)
  }
}

extension Studio {
  func pickSources() -> [URL] {
    let panel = NSOpenPanel()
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
    prepareMontage(url.map { [$0] } ?? [])
  }
  func prepareMontage(_ files: [URL]) {
    guard !editingReel, !analyzing, progress == nil else { return }
    if playing { toggle() }
    reelFiles = files
    destination = nil
    reelError = ""
    editingReel = true
  }
  func chooseDestination() {
    let save = NSSavePanel()
    save.title = "Куда сохранить монтаж"
    save.allowedContentTypes = [.mpeg4Movie]
    save.nameFieldStringValue = "AquaLens-Highlights.mp4"
    save.prompt = "Выбрать"
    if save.runModal() == .OK {
      destination = save.url
      reelError = ""
    }
  }
  func startMontage() {
    guard editingReel, !analyzing, progress == nil, !reelFiles.isEmpty, let target = destination,
      let seconds = validSeconds, reel.prompt.count <= 1000
    else { return }
    reel.seconds = seconds
    let files = reelFiles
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
    let dest = target.resolvingSymlinksInPath().standardizedFileURL
    let id = try? dest.resourceValues(forKeys: [.fileResourceIdentifierKey]).fileResourceIdentifier
    for source in files + [url].compactMap({ $0 }) {
      let other = try? source.resourceValues(forKeys: [.fileResourceIdentifierKey])
        .fileResourceIdentifier
      guard dest != source.resolvingSymlinksInPath().standardizedFileURL, id?.isEqual(other) != true
      else {
        reelError = "Выбери другое имя, чтобы сохранить оригинал."
        return
      }
    }
    let tmp = temporaryMovie(target)
    let job = agentProcess()
    let pipe = Pipe()
    job.standardOutput = pipe
    job.standardError = FileHandle.nullDevice
    stage = "Подготовка монтажа…"
    analyzing = true
    result = nil
    pipe.fileHandleForReading.readabilityHandler = { [weak self] handle in
      let bytes = handle.availableData
      if bytes.isEmpty {
        handle.readabilityHandler = nil
        return
      }
      if let text = String(data: bytes, encoding: .utf8)?.split(separator: "\n").last {
        DispatchQueue.main.async { if self?.stopping == false { self?.stage = String(text) } }
      }
    }
    job.terminationHandler = { [weak self] proc in
      pipe.fileHandleForReading.readabilityHandler = nil
      DispatchQueue.main.async {
        defer { try? FileManager.default.removeItem(at: tmp) }
        guard let self else { return }
        guard self.finishAgent() else { return }
        guard proc.terminationStatus == 0 else {
          self.error =
            "Монтаж прерван на этапе «" + self.stage
            + "». Проверь доступ к файлам, установку агента и место на диске."
          return
        }
        do {
          try commitMovie(tmp, target)
          self.result = target
          NSWorkspace.shared.open(target)
        } catch { self.error = error.localizedDescription }
      }
    }
    do {
      let options = try JSONSerialization.jsonObject(with: JSONEncoder().encode(reel))
      let data = try JSONSerialization.data(
        withJSONObject: ["inputs": items, "options": options] as [String: Any])
      let input = Pipe()
      job.standardInput = input
      job.arguments = [
        "-B", Bundle.main.resourceURL!.appendingPathComponent("reel.py").path, tmp.path,
        Bundle.main.executableURL!.deletingLastPathComponent().appendingPathComponent("Trim").path,
      ]
      try job.run()
      agentTask = job
      editingReel = false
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

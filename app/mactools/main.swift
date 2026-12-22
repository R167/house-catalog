// Transcribes on this Mac with the app's own Transcriber, for a session whose transcript is missing or poor.
//   transcribe AUDIO_FILE > transcript.jsonl     (uses the session.json beside it to put the times on the session clock)
import AVFoundation
import Speech

let url = URL(fileURLWithPath: CommandLine.arguments[1])
let file = try AVAudioFile(forReading: url, commonFormat: .pcmFormatInt16, interleaved: true)
let info = try? JSONDecoder().decode(SessionInfo.self, from: Data(contentsOf: url.deletingLastPathComponent().appendingPathComponent("session.json")))
let length = Double(file.length) / file.processingFormat.sampleRate
let segments = info?.audio?.segments ?? [.init(at_s: 0, t: 0, duration_s: length)]
let locale = Locale(identifier: "en-US")
guard await SpeechTranscriber.installedLocales.contains(where: { $0.identifier(.bcp47) == "en-US" }) else {
    FileHandle.standardError.write(Data("the English speech model is not installed on this Mac\n".utf8)); exit(1)
}
try await Transcriber.prepare(locale)
let converter = AVAudioConverter(from: file.processingFormat, to: Transcriber.pcm)!
let t = try await Transcriber(locale: locale)
try await t.start { p in print(String(decoding: try! SessionWriter.encoder().encode(p), as: UTF8.self)) }
for s in segments {
    file.framePosition = AVAudioFramePosition(s.at_s * file.processingFormat.sampleRate)
    var left = min(Int(s.duration_s * file.processingFormat.sampleRate), Int(file.length - file.framePosition)), sent = 0
    while left > 0, let buf = AVAudioPCMBuffer(pcmFormat: file.processingFormat, frameCapacity: 4800) {
        try file.read(into: buf, frameCount: AVAudioFrameCount(min(4800, left)))
        guard buf.frameLength > 0, let out = buf.converted(by: converter) else { break }
        left -= Int(buf.frameLength)
        let n = Int(out.frameLength)
        t.feed(Array(UnsafeBufferPointer(start: out.int16ChannelData![0], count: n)), t: s.t + Double(sent) / Double(SessionWriter.audioRate))
        sent += n
    }
}
try await t.finish()

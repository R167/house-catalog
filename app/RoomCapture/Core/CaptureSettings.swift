// Every number of a recording and of its upload that somebody may want to turn, in one place. The rest of the app reads them from here and repeats none.
// Not here: what the file format fixes, the layout of the screens, and what the tests need. A capture says in session.json with which values it was made.
import AVFoundation

enum CaptureSettings {
    enum Photo {
        /// 0 to 1. Fine print begins to look softer at 0.5; 0.7 keeps clear of that at less than half the bytes of the JPEG, 0.86 saved a quarter.
        static let heicQuality = 0.7
        /// A small copy inside each HEIC, by which a reader shows many photos fast. iOS makes it 320 pixels long and takes no other size. 10 KB a photo.
        static let embedsThumbnail = true
        /// 0 to 1. Only where HEIC cannot be made, so it is on the safe side: about 4 MB a photo.
        static let jpegQuality = 0.9
        /// The long side of preview.jpg, by which a capture is recognised. Larger makes the list and the upload slower.
        static let previewPixels = 1600
        /// For ARKit to hand over a large photo. After that the picture of the video is saved instead.
        static let largePhotoSeconds = 3.0
        /// A single photo is taken when the phone is still: this long at most, turning less than this. Lower is sharper, and waits more often.
        static let holdStillSeconds = 3.0, stillRadiansPerSecond: Float = 0.4
        /// Frames held while large photos wait. ARKit has few, and stops the camera when they run out.
        static let mostFramesHeld = 3
    }

    /// What shows for a moment after Capture, when it is on in Settings.
    enum CloseUp {
        /// Longer covers the camera's picture while the person looks for the next thing.
        static let seconds = 2.0
        /// Of the width of the photo, as the screen shows it, and the width to the height. A third is nearly three times as large as on the camera screen, and each pixel of
        /// the photo is still about one of the screen: more shows no more. From a foot away it is a label 4 inches wide.
        static let share = 1.0 / 3, shape = 12.0 / 7
    }

    enum Video {
        /// The phone encodes it in hardware. Another one costs heat, and the reader takes only HEVC and H.264.
        static let codec = AVVideoCodecType.hevc
        /// For a still of any moment between the photos. More finds a sharp one more often, and takes more space and heat.
        static let picturesPerSecond = 15
        /// A reader begins at a key picture. Longer is a little smaller, and slower to take a picture out of.
        static let keyPictureSeconds = 1
        /// What a kill of the app can cost. Shorter writes more often.
        static let mostLostSeconds = 2
        /// Pictures that may wait for the encoder, video and depth together. More hold on to ARKit's few frames, fewer leave out more.
        static let mostWaiting = 3
        /// Copies for the encoder, 2.3 MB each, 4.1 MB with large video.
        static let mostBuffers = 8
        /// The encoder belongs to the system, which takes it away at times: so many failures in a row, this far apart, and the walk goes on without video.
        static let mostFailures = 3, retrySeconds = 1.0
        /// For the last file to close.
        static let closeSeconds = 10
    }

    enum Depth {
        /// 1.5 MB a minute for each. In the first real walk 5 a second showed 3 to 13 % less of the walls than 10. With video each map goes with a picture,
        /// so more than `Video.picturesPerSecond` has no effect.
        static let mapsPerSecond = 10.0
        /// When the phone is hot or nearly full: enough for the large surfaces.
        static let fewerMapsPerSecond = 3.0
        /// Nearer than this the LiDAR says nothing of use.
        static let nearestMeters: Float = 0.05
        /// The surface under the crosshair: points this near its middle depth count, the larger of the two, the second as a share of the distance.
        static let surfaceMeters: Float = 0.03, surfaceShare: Float = 0.04
        /// The share of points that must agree. Depth on glass is scattered: lower gives places on glass that are wrong.
        static let agreeingShare: Float = 0.4
    }

    enum Mesh {
        /// The mesh, the planes and the corrected places of photos. What a kill of the app can cost; more often takes time from the photos.
        static let saveEverySeconds = 10.0
        /// A single photo keeps the mesh this far around it, and not all seen since the app was opened.
        static let photoReachMeters: Float = 7
        /// How far away the thing under the crosshair may be.
        static let aimReachMeters: Float = 8
    }

    enum Path {
        /// Places of the camera in poses.jsonl. Every frame has its own in frames.jsonl.
        static let placesPerSecond = 10.0
        /// A camera cannot move or turn farther than this plus the speed times the time: ARKit has corrected its map. Lower takes a quick hand for a correction.
        static let jumpMeters: Float = 0.10, jumpMetersPerSecond: Float = 3, jumpRadians: Float = 0.15, jumpRadiansPerSecond: Float = 8
        /// Two frames farther apart than this are not compared. As a walk starts, no frame comes for 0.25 to 0.35 s, so it has to be longer than that.
        static let jumpGapSeconds = 1.0
        /// After an interruption, for ARKit to find the old place again. Then a new world begins, whose places cannot be compared with the old ones.
        static let findAgainSeconds = 20.0
    }

    enum Compass {
        /// Lines in heading.jsonl, 0.1 MB in ten minutes. The compass itself is slow; more tell little that is new.
        static let readingsPerSecond = 4.0
    }

    enum Sound {
        /// What the microphone gives; the speech recognition gets the same.
        static let samplesPerSecond = 48_000
        /// AAC, mono: 0.7 MB a minute. Speech stays clear, also for a second transcription.
        static let bitsPerSecond = 96_000
        /// A longer gap starts a new piece, so that the times stay right.
        static let gapSeconds = 0.1
        /// After Stop, for the last words to be recognised.
        static let lastWordsSeconds = 20.0
    }

    /// The words of a single photo.
    enum Words {
        /// The button is held this long before the microphone is switched on. A tap takes about 0.1 s, a slow one under 0.25. The microphone needs a moment
        /// more, and nothing is recorded if the button is let go before that; the phone taps once when it is on.
        static let holdSeconds = 0.3
        /// Then the sound ends by itself, in case something lies on the button.
        static let mostSeconds = 60.0
        /// Of a typed note. The reader takes 2000.
        static let mostCharacters = 1000
    }

    /// Photos that a walk takes by itself: one at the start while there is video, by distance without.
    enum AutomaticPhotos {
        static let leastSeconds = 2.0, mostSeconds = 12.0           // between two; after the longer one a small move is enough
        static let meters: Float = 0.8, radians: Float = 35 * .pi / 180         // since the last one. Less gives more photos that show the same
        static let steadyRadiansPerSecond: Float = 0.5              // above this a photo would smear
        static let mostBlurPixels: Float = 1.6, patienceSeconds = 5.0     // for the one beside the video, and how long to wait for such a moment
    }

    /// Places that a walk marks without a photo. ARKit corrects its map later, by up to 12 cm in one walk, and only marks tell by how much.
    enum Pins {
        static let leastSeconds = 2.0, mostSeconds = 10.0           // between two
        static let meters: Float = 0.8, radians: Float = 35 * .pi / 180
    }

    /// What a walk shows while it records: dots on what was scanned, hints, and after Stop a map. It changes nothing that is recorded.
    enum Feedback {
        /// Looks at the depth. More turns dots bright sooner and costs as much more; `readings` counts these.
        static let looksPerSecond = 5.0
        /// Every so many-th point of the depth map, each way: 64 x 48 of them. Fewer miss dots far away.
        static let everyPoint = 4
        /// Between dots, and the side of the cells of the floor. Closer hides the picture.
        static let dotMeters: Float = 0.2
        /// A bright dot was read this often, from this near, with this confidence at least (0 to 2), while the phone turned less than this.
        static let readings = 5, reachMeters: Float = 4, leastConfidence: UInt8 = 1, mostRadiansPerSecond: Float = .pi / 2
        /// From this near that is enough. Without it a walk through large rooms went on for half a minute at a time with no bright dot in sight. Farther
        /// brings in what is only seen through a door.
        static let closeMeters: Float = 2
        /// From farther away the phone also passed this near to this share of the floor in sight around the dot. In seven walks that told rooms walked through from those seen from the door.
        static let passedMeters: Float = 0.8, aroundMeters: Float = 2, passedShare: Float = 0.8
        /// A dot shows after so many readings. One alone may be a mistake of the sensor.
        static let faintReadings = 2
        /// How far a point may be off the plane through its neighbours, and more with the distance: beyond it is an edge, glass or a mirror, and has no dot.
        static let flatMeters: Float = 0.03, flatShare: Float = 0.015
        /// Dots are drawn this far around the phone, and so many at most; so many are remembered, about 1,600 m2 of surface. Then the farthest are forgotten.
        static let drawnMeters: Float = 6, mostDrawn = 6000, mostDots = 40_000
        /// Of a dot, in metres and between these sizes on the screen.
        static let dotWidth: Float = 0.022, leastPoints: Float = 3, mostPoints: Float = 9
        /// How much a faint dot covers of the picture, 0 to 1, and its dark rim, which makes it show on a white wall. Less was taken for no dots at all.
        static let faintWhite: Float = 0.65, faintRim: Float = 0.4
        /// How far behind the surface that the depth map shows a dot may lie before it is hidden, and more with the distance.
        static let hiddenMeters: Float = 0.08, hiddenShare: Float = 0.03
        /// The side of the piece of a level that is remembered around the phone, and how many levels. 2.3 MB each.
        static let levelMeters: Float = 64, mostLevels = 4

        /// Turning faster than `mostRadiansPerSecond` for so long says "Slow down".
        static let fastSeconds = 0.5
        /// ARKit's estimate of the light, where 1000 is a well lit room, for so long. A first guess, a tenth of that: session.json has what walks get.
        static let darkLumens = 100.0, darkSeconds = 2.0
        /// Without a dot near for so long: point at something near. Longer than the first looks need to find the walls and the floor.
        static let bareSeconds = 7.0
        /// How long a hint stays, and how long there is none after it.
        static let hintSeconds = 4.0, pauseSeconds = 20.0

        /// After Stop a map of a walk that was at least this long, with each level that was walked for so many metres.
        static let leastWalkSeconds = 30.0, leastPathMeters: Float = 1.5
        /// On the map: floor this near to the path is full, and what was only seen is faint. A wall is what is taller than this, and lines at least so long.
        static let doneMeters: Float = 1, wallMeters: Float = 1.6, lineMeters: Float = 0.4
        /// Without an answer the walk finishes by itself. And how long Stop waits for the map before it does without.
        static let answerSeconds = 120.0, findSeconds = 2.0
        /// Once the map has closed, the buttons that were under its own take no tap for so long: the second of a double tap would start a walk or capture something.
        static let restSeconds = 0.5
        /// Free space at which the dots go, before anything that is recorded does. Heat takes them as soon as iOS says that it is serious.
        static let leastFreeBytes: Int64 = 3_500_000_000
    }

    /// What a hot phone still records. iOS says how hot it is, and then halves the camera's 60 frames a second itself.
    enum Heat {
        /// Pictures of video, each with a depth map: when iOS says serious, and critical. More tells more and costs more, fewer leave gaps on a quick turn.
        /// A first guess: no phone has recorded with these yet. Event `heat` says whether it stays at serious.
        static let hotPerSecond = 5.0, veryHotPerSecond = 2.0
        /// Of the screen while the camera runs, at any heat. The camera's picture and the dots are drawn anew each time; 60 looks smoother.
        static let screenPerSecond = 30
    }

    /// When a walk gives something up, to go on at all. Photos are the last to go.
    enum Limits {
        /// Free space: a warning and less depth, no video, photos only, and no recording. An hour takes about 3 GB.
        static let lowBytes: Int64 = 3_000_000_000, noVideoBytes: Int64 = 2_200_000_000, photosOnlyBytes: Int64 = 1_500_000_000, stopBytes: Int64 = 400_000_000
        /// The size of the capture: less depth, no video, photos only. The catalog takes 4 GiB.
        static let largeBytes: Int64 = 2_800_000_000, noVideoAboveBytes: Int64 = 3_200_000_000, photosOnlyAboveBytes: Int64 = 3_500_000_000
        /// Of calm before anything comes back. Shorter switches back and forth.
        static let patienceSeconds = 60.0
        /// How often space and heat are looked at.
        static let checkEverySeconds = 5.0
        /// After Stop, for photos that are still on their way.
        static let lastPhotosSeconds = 10.0
    }

    enum Upload {
        /// The catalog takes parts of 16 MiB, and 256 of them. A smaller file goes in one request.
        static let partBytes = 16 << 20, mostParts = 256
        /// Left free while the zip is made, so that a walk can be started at any moment.
        static let spareBytes: Int64 = 1_000_000_000
        /// Without an answer: for a request, for the catalog to put the parts together, and for the sign-in.
        static let requestSeconds = 60.0, joinSeconds = 600.0, signInSeconds = 30.0
        /// The pauses before each new try after a connection that hiccups, and for a catalog that is down, where the last one repeats.
        static let retrySeconds: [Double] = [1, 2, 4], downSeconds: [Double] = [5, 10, 20, 40, 80, 160, 300]
        /// For the catalog to say that it can read a capture before it is deleted here.
        static let confirmSeconds = 5.0
        /// How long the way back is shown after deleting, and any other message.
        static let undoSeconds = 6.0, messageSeconds = 10.0
        /// For the language model to name a walk.
        static let titleSeconds = 30.0
    }
}

/// How large photos are saved. The person chooses. The camera gives 4032 x 3024, and a smaller photo stays as it is.
enum PhotoSize: String, Choice {
    /// 8 MP and 12 MP. In 14 walks nothing that a person could read at 12 MP was lost at 8, and a measure moved by 1.3 mm at most. In 66 photos a program read 3 % more letters at 12.
    case standard, large
    static let key = "photoSize", atFirst = standard

    /// The long side.
    var longestPixels: Int { switch self { case .standard: 3264; case .large: 4032 } }
    /// The mean of 131 real photos of rooms, at `heicQuality`.
    var megabytesPerPhoto: Double { switch self { case .standard: 1; case .large: 1.8 } }
}

/// How large the video of a walk is. The person chooses. The camera gives 1920 x 1440.
enum VideoSize: String, Choice {
    /// 960 x 720, 1440 x 1080 and 1920 x 1440. Photos scaled down to these sizes had 12, 47 and 67 % of the letters that a program reads at 8 MP, so small print needs a photo.
    case small, standard, large
    static let key = "videoSize", atFirst = standard

    /// The height a picture is scaled down to; a smaller one stays as it is.
    var tallestPixels: Int { switch self { case .small: 720; case .standard: 1080; case .large: 1440 } }
    /// Fewer smear lettering. In a real walk these three came out equally close to the camera's picture.
    var bitsPerPicture: Int { switch self { case .small: 165_000; case .standard: 300_000; case .large: 460_000 } }
    /// They rise and fall with the rate, so each picture stays as good.
    var bitsPerSecond: Int { bitsPerPicture * CaptureSettings.Video.picturesPerSecond }
    /// The encoder keeps to its bits: real walks at 300,000 a picture took what this says.
    var megabytesPerMinute: Double { Double(bitsPerSecond) * 60 / 8 / 1e6 }
}

/// What session.json says of them: the ones that shape the files. The names say the unit. A recording takes the size of its photos and all of its
/// video from here, so what the file says is what was used, and a choice made during a walk counts from the next one.
struct RecordedSettings: Codable, Equatable {
    struct Photo: Codable, Equatable {
        var format = "heic", longest_px = PhotoSize.atFirst.longestPixels, quality = CaptureSettings.Photo.heicQuality, jpeg_quality = CaptureSettings.Photo.jpegQuality
        var thumbnail = CaptureSettings.Photo.embedsThumbnail
        var close_up: Bool? = Setting.closeUp.isOnAtFirst       // shown after each photo; nil before format 1.7
    }
    struct Video: Codable, Equatable {
        var codec = CaptureSettings.Video.codec.rawValue, pictures_per_s = CaptureSettings.Video.picturesPerSecond, bits_per_s = VideoSize.atFirst.bitsPerSecond
        var tallest_px = VideoSize.atFirst.tallestPixels, key_picture_s = CaptureSettings.Video.keyPictureSeconds
    }
    struct Depth: Codable, Equatable { var maps_per_s = CaptureSettings.Depth.mapsPerSecond, fewer_maps_per_s = CaptureSettings.Depth.fewerMapsPerSecond }
    struct Mesh: Codable, Equatable { var save_every_s = CaptureSettings.Mesh.saveEverySeconds, photo_reach_m = CaptureSettings.Mesh.photoReachMeters }
    struct Path: Codable, Equatable { var places_per_s = CaptureSettings.Path.placesPerSecond }
    struct Compass: Codable, Equatable { var readings_per_s = CaptureSettings.Compass.readingsPerSecond }
    struct Sound: Codable, Equatable { var samples_per_s = CaptureSettings.Sound.samplesPerSecond, bits_per_s = CaptureSettings.Sound.bitsPerSecond }
    struct Automatic: Codable, Equatable {
        var least_s = CaptureSettings.AutomaticPhotos.leastSeconds, most_s = CaptureSettings.AutomaticPhotos.mostSeconds
        var moved_m = CaptureSettings.AutomaticPhotos.meters, turned_rad = CaptureSettings.AutomaticPhotos.radians
    }
    struct Pins: Codable, Equatable {
        var least_s = CaptureSettings.Pins.leastSeconds, most_s = CaptureSettings.Pins.mostSeconds, moved_m = CaptureSettings.Pins.meters, turned_rad = CaptureSettings.Pins.radians
    }
    var photo = Photo(), video = Video(), depth = Depth(), mesh = Mesh(), path = Path(), compass: Compass? = Compass(), sound = Sound(), automatic_photos = Automatic(), pins = Pins()

    init(photo size: PhotoSize = .atFirst, video film: VideoSize = .atFirst, closeUp: Bool = Setting.closeUp.isOnAtFirst) {
        (photo.longest_px, photo.close_up) = (size.longestPixels, closeUp)
        (video.tallest_px, video.bits_per_s) = (film.tallestPixels, film.bitsPerSecond)
    }
    static func chosen(in defaults: UserDefaults = .standard) -> Self { .init(photo: .chosen(in: defaults), video: .chosen(in: defaults), closeUp: Setting.closeUp.isOn(in: defaults)) }
}

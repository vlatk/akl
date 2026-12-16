# Any Karaoke Locally (AKL)

AKL is a desktop karaoke controller for Windows and macOS. Queue the next song and adjust guide vocals from the operator console while the audience sees the video and synchronized lyrics on a separate screen. AKL separates the audio on your computer. Prepare song packs in advance to use them at a venue without internet access.

![AKL operator console](docs/operator.png)

## Install AKL

### Windows x64

1. Download **AKL-Setup.exe** from the [latest Windows release](https://github.com/vlatk/akl/releases/tag/v0.2.1) and run it. The launcher downloads and verifies **AKL-Portable-CPU.zip**, which includes a private Python runtime.
2. Choose the recommended GPU accelerator if your system supports one. The CPU engine works on its own, and you can install the accelerator later in Settings.
3. For an offline installation, download the setup executable and the matching CPU ZIP into the same folder before starting the launcher.

### macOS 13 or later

1. Download **AKL-macOS-universal.zip** from the [macOS 0.2.2 release](https://github.com/vlatk/akl/releases/tag/v0.2.2-macos), extract it, and open **Any Karaoke Locally.app**.
2. On first launch, click **Download components**. AKL downloads its own Python, PyTorch, Demucs, FFmpeg, FFprobe, yt-dlp, Deno, and model files. This step requires internet access. You can use previously prepared songs offline afterward.
3. On Apple Silicon, **Auto** tries Metal (MPS). Version 0.2.2 handles PyTorch's convolution size limit by running the affected operation on the CPU and returning its output to Metal. Other Metal failures can still trigger a full CPU retry in **Auto**. Intel Macs can use the CPU engine.

The macOS bundle contains executables for both Apple Silicon and Intel. The component installer and CPU separation passed on an Apple Silicon GitHub Actions runner. Metal and Intel separation still need hardware verification. The Mac build has an ad hoc signature and has not been notarized by Apple.

## Run a show

1. Open a local song or find a recording on YouTube. Start separation, choose a video, and check the lyrics in the preview.
2. Connect an external display in extended desktop mode and open the stage view on that display.
3. Drag songs from the catalog into the queue. The operator console also keeps play history and favorites.

- **Mixer.** Adjust the original recording, instrumental, vocals, video audio, and master level independently. Raise the vocal fader to give the singer a guide over the instrumental.
- **Lyrics.** Automatic search starts with Unison and also checks lrcmux, LyricsPlus, LRCLIB, and lrc.red. You can choose a match manually, search AMLL, import LRC, SRT, or TTML files, and save a timing offset for each song.
- **Stage.** Lyrics can highlight by line or word, depending on the source timing. A countdown appears before the next entry after a long pause. The song card appears in the final five seconds and fades with the clip as the player returns to the background.
- **Appearance.** Choose the light metallic, dark graphite, or system theme. Customize cover art, the intro caption, background images, a background video playlist, and a translucent logo. Videos keep their original aspect ratio.
- **Catalog.** Use the pencil button to move a song to another pack in the local catalog or remove it from the catalog.

![Song card at the end of playback](docs/outro.png)

## Song packs

![Song pack builder](docs/packs.png)

Add individual songs or a public Spotify or YouTube playlist, choose alternate video versions if needed, and start preparation. The exported ZIP contains the prepared audio tracks and available song assets. Import it on another computer running AKL. Catalog edits only affect the local copy of a pack, so export it again to share those edits.

## Uninstall

- **Windows.** Close AKL and run `Uninstall-AKL.ps1`. For an extracted portable copy, run the script from that copy's root folder or specify its path with `-PortableFolder`.
- **macOS.** Close AKL and run `Uninstall-Mac.command` beside the application, or pass the path to the application as the script's first argument.

Both scripts list the affected folders and ask you to type `DELETE AKL`. Removal includes the local song catalog, downloaded components, packs, and settings.

## Build from source

The audio engine and catalog are written in Python. The operator console and stage use HTML, CSS, and JavaScript. The Windows host uses C# and WebView2, and the macOS host uses Swift and WKWebView.

### Windows development

1. Use Windows x64 with Python 3.11 and .NET Framework 4.8, then run `Setup-Working-Folder.cmd`.
2. From the Microsoft WebView2 SDK, put the .NET Framework builds of `Microsoft.Web.WebView2.Core.dll` and `Microsoft.Web.WebView2.WinForms.dll`, plus the native x64 `WebView2Loader.dll`, in `desktop/`. Run `Start-Desktop.cmd`.
3. Run `runtime\python -m tools.verify` to test the application. Before packaging, generate the offline demo with `runtime\python -m tools.build_offline`. For a fully offline package, place the x64 standalone WebView2 installer in `prerequisites/`.
4. Build the Windows ZIP with `runtime\python -m tools.build_portable --from-workspace`, then build the launcher with `desktop/Build-Launcher.ps1` using the matching ZIP.

### macOS development

Run `bash desktop/macos/build.sh` on a Mac with the Xcode Command Line Tools installed. The universal application, ZIP, and uninstaller go to `dist/macos/`. The GitHub Actions macOS workflow builds the bundle, verifies both architectures, and runs an audio separation smoke test.

The optional Satoshi font can be downloaded directly from Fontshare and placed at `karaoke/web/Satoshi-Bold.otf`. AKL uses a system fallback when the font is absent.

## Notes

- Search, new media downloads, and a first-time online setup depend on external services. Prepare the required audio, lyrics, and clips in advance for an offline show.
- A video edit can begin at a different point than the studio recording. Check synchronization before a performance. Word highlighting depends on the available timestamps. Automatic pack preparation uses LRC, and you can save a TTML match to a song beforehand through the player.
- Separation may take longer than the song's duration on older CPUs. GPU acceleration depends on the driver, hardware, and available memory. Select a signed-in browser in Settings if the source video requires authentication.
- Use media you have the right to perform publicly or share in a pack.

## Design and license

**Evolution Pro 2** inspired the metal panels, hardware-style faders, and stage preview above the queue. AKL is an independent project. The source code is licensed under [Apache-2.0](LICENSE). Third-party software, fonts, and media retain their respective licenses.

# KielPlay

KielPlay now launches its PySide6 desktop app from `launcher.vbs`, `run.bat`,
`run_qt.bat`, or directly with `python app.py`. The click launchers use the
windowless Python launcher so no separate console window appears. Install the
packages in `requirements.txt` before first use. The former CustomTkinter interface and
its launchers have been removed. The former `downloader.py` command-line
entry point now opens the same PySide6 app.

`app.py` is now a PySide6 launcher; shared feed, source, and media helpers live
in `kielplay_services.py`.

The PySide6 app includes the Home page, video player, Downloader, Downloaded
library, local Video and Music Libraries, Recent Activity, Play Queue,
Playlists, and Settings.
The online Home feed is temporarily paused, and Home is hidden from the
sidebar. Its “Under construction” page and feed source code remain in the
project for later connection to the KielPlay video site. Search and category
controls are hidden while the feed is paused. KielPlay opens to Video Library
by default; the Home entry can return when the video site is ready.

On launch, KielPlay opens maximized with the Windows taskbar visible and shows
the round app icon centered over the main window, with “Your media, all in one
place” beneath it, for about 2.5 seconds before Video Library. It does not open a
separate startup window.
The navigation sidebar can be hidden or restored with the toolbar button or
`Ctrl+B`; `Ctrl+1` through `Ctrl+7` jump to visible sidebar pages. Recent Activity
remains available with `Ctrl+9`.

Settings supports appearance mode, accent color, and a persistent default
download folder, and manages the local media-library folders. Changes are saved
automatically. Both libraries
scan configured folders and subfolders; the Music Library reads track tags in
the background and supports searching, sorting, playback, queueing, and adding
tracks to playlists. The player uses embedded or nearby album art and can
optionally search the iTunes catalog for missing artwork; online lookup is
off by default. Settings can remember the last local music track and its queue;
KielPlay restores it ready to resume without autoplaying. Supported online
streams and local media use VLC, and YouTube uses the embedded WebView player.
Playback controls remain in a bottom bar while browsing; the player supports
shuffle, repeat, previous/next, fullscreen, speed controls, seek shortcuts,
video rotation, zoom-to-fill, and picture adjustments. The existing Home feed's
Music category continues to filter online results when the feed is re-enabled.
Recent Activity keeps up to 200
playback and download events when “Remember recent media” is enabled.
When the Home feed is re-enabled, right-click its items to add them to the
queue or save them to playlists. Use Queue on a downloaded video to add it to
the queue, and Save on downloaded media to add it to playlists.
Queue items can be selected and removed in batches, played or removed
individually, cleared, and advance automatically when playback finishes.
Playlists load the existing
`playlists.json` library into an artwork-card grid with sorting and direct
playlist navigation in the scrollable sidebar. Covers resize with the layout
and show up to four distinct album artworks, with a music-note placeholder when
artwork is unavailable. Playlist details use the Music Library's track
columns, support multi-select actions, and let users drag tracks to reorder
them; order changes are saved automatically.
Save downloaded media to a playlist, or add local audio files from its detail
page.
Downloaded media is shown in a scrollable list without a large empty-state
panel. The list includes supported video and audio files, with per-item
playback, queue, and Add to playlist actions.
Downloader sections separate link-based downloads, the save destination,
queue, and live progress. Home-feed download actions will be available again
when the feed is re-enabled. The Play Queue highlights the current item and
provides quick ways to browse Video Library or Downloads when empty.
The Downloader's “Paste & inspect” action reads a link from the clipboard and
extracts selectable formats from sites supported by `yt-dlp`, direct media
links, and non-DRM HLS/DASH streams. YouTube downloads are disabled; use the
embedded player for YouTube playback. Support varies by source; no downloader
works with every site. KielPlay does not bypass DRM, paywalls, sign-in
requirements, or access-denied responses. Download only media you own, are
licensed to use, or whose creator or platform permits downloading. Choose a
format and select “Download” to start immediately or queue it behind an active
download. It warns before adding estimated downloads over 100 MB and reports
progress. When the Home feed is re-enabled, its items can be queued for download
when KielPlay verifies an open download license.
Internet Archive items are checked against their metadata, and PeerTube items are
checked against their license before using a direct file or `yt-dlp`. Other
feed providers remain
unavailable in this source-aware flow when download permission or a supported
download path cannot be verified. The Downloaded page scans the active save
folder and the existing KielPlay download folders for supported video and
audio files.
The Video Library presents searchable thumbnail cards with All videos and
Video folders tabs, folder management, play-all, and sorting controls. The
Music Library has Songs, Albums, and Artists views, sortable metadata rows, and
a genre filter. Track rows reveal selection checkboxes on hover and include an
inline play button; selected tracks can be played, queued, or added to a playlist.
Playlist details use the same checkbox and inline-play controls, with batch
play, queue, copy-to-playlist, reorder, and removal. The Music Library's file
index and tags are cached by file path, size, and modification time, so later
scans read metadata only for new or changed tracks. Speed and
picture-adjustment failures are reported when a media stream does not support
them.

When the Home feed is re-enabled, its KinoCheck requests will use the
Cloudflare Worker. To enable the KinoCheck API key without putting it in the
app or source control, run this from the project root and enter the key only at
Wrangler's prompt:

```powershell
cd youtube_backend\cloudflare
npx wrangler secret put KINOCHECK_API_KEY
```

The Worker adds the secret to upstream KinoCheck requests and keeps using its
24-hour shared cache. The desktop app does not need the key.

## Licensing and Microsoft Store packaging

KielPlay source code is licensed under GNU GPL version 2 or (at your option)
any later version; see [LICENSE](./LICENSE). Copyright is attributed to
KielTech, the publisher name supplied for this project. Bundled third-party
components have additional notices in
[packaging/THIRD_PARTY_NOTICES.txt](./packaging/THIRD_PARTY_NOTICES.txt).
In KielPlay, open **Settings > About > Open Source Licenses** to view the
third-party notices included with the installed app.
A draft source-offer template is in
[packaging/SOURCE-OFFER-DRAFT.txt](./packaging/SOURCE-OFFER-DRAFT.txt). It is
not ready to distribute until its URL identifies the exact published source
and the corresponding source for bundled components is available.
The [KielPlay privacy policy](./docs/privacy-policy.md) is deployed to GitHub
Pages by the `Publish privacy policy` workflow after Pages is enabled. Its
intended public URL is
https://kieltech9-coder.github.io/KielPlay/privacy-policy/. The first
deployment requires GitHub Pages to be enabled with **GitHub Actions** as the
deployment source in the repository settings.

To build the x64 MSIX, use Windows with Python 3.12, the .NET 8 SDK, and the
Windows SDK's `MakeAppx.exe`. Supply a complete VLC runtime directory, a
matching FFmpeg `bin` directory and license, the source-derived FFmpeg and VLC
notice-candidate directories, and the Node.js v24.13.1 executable:

```powershell
.\packaging\build_msix.ps1 `
  -VlcRuntimeDirectory "C:\Program Files\VideoLAN\VLC" `
  -FfmpegBinDirectory "C:\path\to\ffmpeg\bin" `
  -FfmpegSourceNoticesDirectory "C:\path\to\ffmpeg-notice-candidates" `
  -VlcSourceNoticesDirectory "C:\path\to\vlc-source-notices" `
  -NodeExecutablePath "C:\Program Files\nodejs\node.exe"
```

The script creates an isolated `.venv-msix` environment and writes the
unsigned package to `artifacts\msix`. It deliberately stages only the app,
its helper, and the supplied media runtimes; it does not package the website
folders or `cookies.txt`. The package identity is the Partner Center identity
for KielPlay, not the display name alone. The pinned Node runtime is bundled
with yt-dlp's default dependencies, including its EJS scripts, so YouTube
extraction does not depend on users installing a JavaScript runtime or fetching
challenge scripts separately.
The source-build workflows collect notice candidates from the FFmpeg and VLC
source trees and retained dependency archives. The VLC collector also scans
loose build inputs for recognized notice filenames and known license-text
markers, and reports inputs without such markers for review. The MSIX build
requires both directories and includes them under
`licenses\FFmpeg-Source-Candidates` and `licenses\VLC-Source-Candidates`.
These overinclusive sets support review; marker scans, presence, and hashes do
not by themselves prove which notices apply or that every applicable notice
has been identified.

This is packaging groundwork, not a completed Store submission. The embedded
player uses the installed Microsoft Edge WebView2 Evergreen Runtime; it is not
bundled. Before submitting, test installation on clean Windows 10 and 11
systems, verify the runtime and audio/download behavior, publish KielPlay's
source and the corresponding GPL-covered component sources/build materials,
and complete the Store privacy, listing, and policy declarations. The build
script copies license notices but does not publish those source materials.

The manual `Build validation MSIX from source runs` workflow downloads the
successful FFmpeg and VLC source-build artifacts on GitHub-hosted runners,
validates their build manifests, builds an unsigned validation MSIX on Windows,
includes both components' collected notice candidates, and verifies the
packaged FFmpeg/VLC runtimes and notice-file hashes against those exact inputs.
The FFmpeg and VLC notice candidates are intentionally overinclusive and are
not an approved final notice set. The workflow uploads a validation-only
artifact; it does not publish a Store package or complete the still-pending
corresponding-source offer and notice review.

The manual `Build corresponding-source candidate` workflow can then assemble a
versioned source-bundle candidate on a GitHub-hosted runner from those exact
source-build artifacts and the validation MSIX evidence. It verifies the
recorded run IDs, source build manifests, and MSIX hash, and retains the
FFmpeg/VLC source inputs and build records. The result is a temporary workflow
artifact only; the workflow does not create a public release or a completed
source offer. Applicable third-party notices and source closure still require
review before any public distribution.

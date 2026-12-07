<p align="center">
  <img src="docs/branding/readme/hero.png" alt="Yamori 夜守, a Rylaix tool: the posts and pins you saved, kept offline. Sandboxed. No account needed. Lunari keeps watch. Lunari sits on a rooftop under a violet night sky, looking out over the city." width="100%">
</p>

<p align="center">
  <img alt="python: 3.12+" src="https://img.shields.io/badge/python-3.12%2B-a97cff?style=for-the-badge&labelColor=0d0b1c&logo=python&logoColor=f4f1ff">
  <img alt="qt: PySide6" src="https://img.shields.io/badge/qt-PySide6-8b5cf6?style=for-the-badge&labelColor=0d0b1c&logo=qt&logoColor=f4f1ff">
  <img alt="runs on: Linux" src="https://img.shields.io/badge/runs%20on-Linux-ff5fa8?style=for-the-badge&labelColor=0d0b1c&logo=linux&logoColor=f4f1ff">
  <img alt="sandbox: bubblewrap" src="https://img.shields.io/badge/sandbox-bubblewrap-67e8f9?style=for-the-badge&labelColor=0d0b1c">
  <img alt="account: none needed" src="https://img.shields.io/badge/account-none%20needed-67e6a2?style=for-the-badge&labelColor=0d0b1c">
  <br>
  <a href="LICENSE"><img alt="code: GPL-3.0-only" src="https://img.shields.io/badge/code-GPL--3.0--only-a97cff?style=for-the-badge&labelColor=0d0b1c"></a>
  <a href="https://scorecard.dev/viewer/?uri=github.com/rylaix/yamori"><img alt="OpenSSF Scorecard" src="https://api.scorecard.dev/projects/github.com/rylaix/yamori/badge?style=for-the-badge"></a>
  <a href="BRAND-LICENSE.md"><img alt="brand and art: all rights reserved" src="https://img.shields.io/badge/brand%20%26%20art-all%20rights%20reserved-ff5fa8?style=for-the-badge&labelColor=0d0b1c"></a>
</p>

<p align="center">
  <b>Yamori 夜守</b> · <i>ya·mo·ri</i>, "the night watch" · a tool from the <a href="https://rylaix.com">Rylaix universe</a> (夜桜の宇宙)
</p>

<br>

Yamori started with my own Telegram *Saved Messages*, where I'd been dropping X links "for later"
for years. When I went back, some of the posts had vanished: deleted, suspended, or quietly
age-gated. Yamori takes every link you saved, downloads the full post (text, every photo, video
and GIF at full quality, author, quoted posts) and keeps it on your disk, where nobody can take
it back.

You don't need an account anywhere. Paste the links, or give Yamori the `.json` file Telegram
Desktop exports for you; it reads the links and nothing else. It archives X posts and Pinterest
pins, and you can browse Pinterest inside Yamori, where every pin gets a save button and a
followed board stays in sync with a folder of its own.

<p align="center">
  <img src="docs/branding/readme/lunari.png" alt="Lunari at her desk, chin on her hand, smiling at a glowing monitor. Her speech bubble: Hi! I live in the corner of rylaix.com, and here I watch over your archive. Paste me links, hand me Telegram's .json, or save pins straight from Pinterest. I never need your password. I keep every post. No take-backs." width="100%">
</p>

<br>

<img src="docs/branding/readme/h-what.png" alt="01 · What it does" width="100%">

<p align="center">
  <img src="docs/branding/readme/features.png" alt="Six features: Links in, nothing else (paste X and Pinterest links, or give it the .json Telegram makes; no account needed). The whole post (photos, video and GIFs at full quality, text, author and quotes). Rescues the vanished (FxTwitter, then the Wayback Machine; removed pins stay yours). A library to browse (grid, search, favourites, folders, lightbox, player). Sandboxed, no account needed (no passwords, no keys). Feels alive (spring physics, inertial scrolling, the Yozakura theme)." width="100%">
</p>

<details>
<summary><b>Everything it does, in detail</b></summary>
<br>

- Paste links (Ctrl+V), drop text on the window, or import Telegram Desktop's *Export chat
  history* file. Every X and Pinterest link found is queued.
- Each post is archived whole: photos, videos, GIFs (saved as animated WebP), text, links,
  author, avatar, banner, bio and quoted posts. A post's folder stays readable without Yamori.
- If X won't serve a post anonymously, Yamori asks FxTwitter. If the post is gone, it checks
  whether the Wayback Machine kept a copy.
- Pins keep their title, description, pinner, board, the website they were saved from, and
  the original picture, every picture of a multi-picture pin, or the video.
- The Pinterest window shows Pinterest's own site with a *Save to Yamori* button on every pin.
  *Save all here* collects a whole feed or board, and *Follow board* keeps a board in a folder
  of the same name, checked when Yamori starts and every three hours. Pins removed from the
  board on Pinterest stay in your library.
- The X window does the same for X: X's own site, signed in or not, with a *Save to Yamori*
  button on every post and *Save all here* for a timeline, profile, list or your bookmarks.
- The library has a media-first grid, full-text search, photo, video and text filters,
  favourites, folders, batch actions, a lightbox and a video player.
- The grid reflows from one column to six, the folders panel tucks away, and on narrow windows
  a post opens over the grid.
- Animations run on spring physics, and scrolling is inertial with rubber-band edges. One
  switch in Settings turns all of it off.
- Once a day Yamori asks GitHub whether a new release is out, and Lunari tells you when one
  is. Nothing is downloaded or installed for you, and Settings can turn the check off.
- The Yozakura theme shares rylaix.com's palette, DM Sans and JetBrains Mono, and the orb mark.
  Lunari keeps you company in empty views.

</details>

<br>

<img src="docs/branding/readme/h-look.png" alt="02 · A look inside" width="100%">

<p align="center">
  <img src="docs/branding/readme/screens.png" alt="The library: a grid of saved posts with the selected post open on the right, and the same library on a narrow window with a post open over the grid" width="100%">
</p>

<p align="center">
  <img src="docs/branding/readme/gallery.png" alt="Four screenshots. Nothing selected: Lunari in the empty post pane says Pick a post, I'll hold the rest. The queue, with archived, pending, failed and unavailable links. A post open beside the grid with its author card and full-size picture. Settings for sources, downloads and motion." width="100%">
</p>

<br>

<img src="docs/branding/readme/h-start.png" alt="03 · Quick start" width="100%">

Each [release](https://github.com/rylaix/yamori/releases/latest) has two AppImages. Pick one:

| File | Size | What's in it |
|---|---|---|
| `Yamori-<version>-x86_64.AppImage` | about 60 MB | Everything except the Pinterest and X windows. Pin and post links still work. |
| `Yamori-<version>-x86_64-pinterest.AppImage` | about 155 MB | The same, plus the Pinterest and X windows (QtWebEngine) for browsing, signing in and board sync. |

Each one updates only to its own kind, so you can switch by downloading the other.

```bash
chmod +x Yamori-*.AppImage
./Yamori-*.AppImage               # starts inside the bubblewrap sandbox when bwrap is installed
```

Python, Qt and every library Yamori needs are inside the file. Your library lives in a
`yamori-data` folder next to the AppImage, so moving the two together moves everything. For
the sandbox you need `bwrap` (package `bubblewrap`), and `ffmpeg` turns GIFs into animated
WebP. If the AppImage won't start because FUSE is missing, add `--appimage-extract-and-run`.

Each release is built by GitHub Actions from a signed tag. To check that your download is
exactly what was built:

```bash
sha256sum -c --ignore-missing SHA256SUMS                 # the file arrived intact
gh attestation verify Yamori-*.AppImage -R rylaix/yamori \
    --signer-workflow rylaix/yamori/.github/workflows/build.yml   # built by this repo's release workflow
```

To run from a source folder instead (a clone, or the release's `yamori-<version>.tar.gz`):

```bash
./run-sandboxed.sh    # recommended: runs inside a bubblewrap sandbox
./run.sh              # the same, without the sandbox
```

The first start creates a virtualenv inside the project folder and installs pinned,
hash-checked dependencies. You need Python ≥ 3.12, `ffmpeg` (to turn GIFs into animated WebP) and,
for the sandbox, `bwrap` (package `bubblewrap`).

<br>

<img src="docs/branding/readme/h-telegram.png" alt="04 · Getting your links in" width="100%">

<p align="center">
  <img src="docs/branding/readme/ways-in.png" alt="Three ways in. Way 01, paste links: copy X or Pinterest links from anywhere and press Ctrl+V, or drop text on the window. Way 02, one .json file: Telegram Desktop exports your Saved Messages to a file you keep, and Yamori takes the post links and ignores the rest. Way 03, browse Pinterest: Pinterest opens inside Yamori with a save button on every pin, and a followed board stays in sync. Never asked for: phone number, password, login code, Telegram session, X account, cookies. Lunari: Just links. Keep your secrets." width="100%">
</p>

The quickest way in is to paste. Copy X or Pinterest links from anywhere (`pin.it` short links
too), press Ctrl+V in Yamori or drop the text on its window, and every post and pin link in it
joins the queue.

If your links live in Telegram, export them once:

1. In Telegram Desktop open **Saved Messages** → **⋮** → **Export chat history**.
2. Untick all media types (only text is needed) and set **Format: Machine-readable JSON**.
3. Save the export into this project's `inbox/` folder. (Flatpak Telegram may only be able to
   write to `~/Downloads`; copy the `ChatExport_…` folder into `inbox/` afterwards.)
4. In Yamori, choose **Import Telegram export** (Ctrl+I) and pick `result.json`.

A full account export (Settings → Advanced → Export Telegram data) works too; Yamori reads only
the Saved Messages chat in it. HTML exports (`messages.html`) work as well.

What happens to that file:

- You make it yourself, in Telegram Desktop, and it stays on your disk. Yamori never connects
  to Telegram, so it never sees your phone number, password, login code or session.
- Yamori pulls the X post links out of the file and stores only those: the post ID and the
  account name. Your other messages are ignored and nothing from them is copied.
- Once the import finishes you can delete the export; Yamori doesn't need it again.
- Nothing from the export is sent anywhere. The only network requests fetch the posts
  themselves, from the sources listed below.

Yamori reads an export because Telegram's local database is encrypted with your account keys,
and opening it would mean holding your session. The export works the same for the native
package, Flatpak, AppImage and Snap.

### Saving a whole profile

Open any saved post from X and press **Download posts** next to the author's name. The window
that opens lets you choose what to keep: posts with photos, videos or GIFs, text-only posts,
reposts and replies, a date range, and how many of the newest matching posts to take. **Find
posts** goes through the profile, newest first, and shows how many posts match and how many
are already in your library. **Download** puts the rest in the queue, where they are saved like
any other link.

X shows profile timelines only to signed-in visitors, so the list of posts comes from FxTwitter.
It sees which profile you look up. If FxTwitter is turned off in Settings, the window asks
before using it for that one list.

### Moving your library

Settings → **Library** has three buttons. **Export** saves every post with its media,
favorites, folders and followed boards into one `.yamori` file (a zip). **Import** adds the
posts of such a file, or of another copy of Yamori (pick its `data/library.sqlite3`), to
yours; posts you already have stay as they are, and favorites, folders and boards are combined.
**Replace** swaps your library for another one. Before it does, your current library is moved
to `data/replaced-<date>/`, so you can import it back from there or delete it later.

The export window can narrow that down: all posts, favorites or one folder, X and Pinterest
posts, a range of dates saved or posted, with or without photos and videos, the queue and
followed boards. It can also split the export into parts of 500 MB to 4 GB; each part is a
complete `.yamori` file and imports on its own.

An imported library is read like any other outside data: the index is parsed in a parser
process, and a media file is copied only if a post refers to it and its content matches its
name. Settings are not part of an export.

### Browsing Pinterest

The **Pinterest** button on the left opens Pinterest's own site in a window of its own.
Hover a pin and press **Save to Yamori**, or use **Save all here** on a feed or board and
**Follow board** to keep a board in sync. Followed boards are listed under **Pinterest boards**
on the Queue page, with a **Check now** button.

Public pins work without signing in. Pinterest hides many pins from logged-out visitors,
though, including secret boards, so the window lets you sign in to Pinterest if you want to:

- You sign in on Pinterest's own page. Your password and session stay between that window
  and Pinterest; Yamori never reads them, and they are never sent anywhere else.
- The window runs in a separate process with Chromium's sandbox on, and can only reach
  Pinterest, its picture hosts and the Google, Apple and Facebook sign-in pages. Pinterest's
  tracking hosts are blocked, and the request counter lists every site it talked to.
- Yamori only accepts a few kinds of message from the window, each checked before use: pin
  IDs, a pin's page, the pins on a board, a board to follow, a link to open, and "signed out".
- **Sign out and wipe** deletes the window's cookies, cache and site data.

Once you have used the window, pins are fetched through it, so hidden pins can be archived
too. The window needs QtWebEngine: it is in the `-pinterest` AppImage and in source installs.
In the smaller AppImage, pin links still work, but the Pinterest button is disabled.

### Browsing X

The **X** button opens X's own site the same way. Hover a post and press **Save to Yamori**,
or open your timeline, a profile, a list or your bookmarks and press **Save all here**: the
window scrolls through the page and queues every post it passes.

Signing in is optional and works like the Pinterest window. Your password and session stay
between the window and X, the window can only reach X, its picture and video hosts, X's
sign-in check and the Google and Apple sign-in pages, and X's tracking requests are blocked.
The only thing Yamori takes from it is the IDs of the posts you save. Those posts are then
archived the usual way, without your account, so posts from protected accounts can't be
archived even when the window shows them. The X window is part of the `-pinterest` AppImage
and source installs, like the Pinterest window.

Videos don't play in the X window yet. The QtWebEngine Yamori ships has no H.264 decoder, and
H.264 is the only format X serves. Saved posts still keep their videos, and Yamori's own
player plays them.

<br>

<img src="docs/branding/readme/h-sources.png" alt="05 · Where posts come from" width="100%">

| | Source | When |
|:-:|---|---|
| 1 | X's embed endpoint (`cdn.syndication.twimg.com`) | First-party and anonymous. Always tried first. |
| 2 | FxTwitter (`api.fxtwitter.com`) | A third party, used by default only when X refuses a post. Settings → *Use FxTwitter*: never, as fallback, or preferred. Also lists a profile's posts for **Download posts**. |
| 3 | Wayback Machine (`web.archive.org`) | The last resort for deleted, suspended or restricted posts. If archive.org saved the post's page while it was public, Yamori recovers its text, author and photos. Videos, quotes and engagement counts can't be recovered. |
| 4 | Pinterest pin pages (`www.pinterest.com`, `pin.it`) | Every pin. Fetched anonymously, or through the Pinterest window with your Pinterest session once you have used it. Board sync also goes through the window. |

Media comes from X's own CDN (`pbs.twimg.com`, `video.twimg.com`), Pinterest's (`i.pinimg.com`,
`v1.pinimg.com`), or from archive.org's copy for recovered posts. Third parties see which post
IDs and, for **Download posts**, which profiles you look up; nothing else is sent.

<br>

<img src="docs/branding/readme/h-inside.png" alt="06 · Inside Yamori" width="100%">

## Security model

| Concern | Measure |
|---|---|
| Executing content | Nothing from a post, export or API is ever executed or auto-opened. Text is HTML-escaped, and names, bios and errors are always rendered as plain text. Links in rendered text point at an opaque side table, so Qt can't follow them by itself. |
| Opening links | Every link goes through a safety check and a confirmation dialog. Non-web schemes (`javascript:`, `file:`, …), credentials in URLs and invisible or bidi characters are refused. Look-alike Unicode domains (shown as punycode), raw IPs, plain HTTP, odd ports and link shorteners need an extra "I understand" tick. |
| Network | HTTPS only, to an allowlist of hosts, checked on every redirect hop. Downloads are size-capped while streaming. `~/.netrc` and proxy environment variables are ignored. Yamori itself keeps no cookies, accounts or API keys; the optional Pinterest and X windows each keep their own session in their own folder. The update check reads one small JSON file from `api.github.com` and only ever links to this repository's releases page. |
| Parsing | Everything that comes from the network or an export file is read in separate parser processes: post data from X, FxTwitter, the Wayback Machine and Pinterest, Telegram exports, imported libraries, the update check, and every image. Before it reads anything, a parser process loses access to all files, sockets and other programs (Landlock and seccomp, where the kernel has them). The app checks each reply before using it: posts against the strict domain models, images as raw pixels whose size must match. Video playback is the exception: Qt Multimedia decodes videos inside the app. |
| Downloaded files | Content is verified by magic bytes. File names and extensions are always generated by Yamori. Posts are built in a staging folder and swapped in atomically. Image decoding is memory-capped against decompression bombs. |
| Portability | All state (`.venv`, caches, `data/`, Qt, fontconfig and Mesa caches via redirected XDG dirs, TMPDIR) lives in this folder. Nothing is written to `$HOME` or system paths. |
| Supply chain | Three direct runtime dependencies (PySide6, httpx, pydantic), pinned in `requirements.lock` with SHA-256 hashes and installed with `--require-hashes --only-binary=:all:`, so no build scripts run. |
| Releases | Built by GitHub Actions from a signed tag, with every action pinned to a commit hash. Every build tool the build downloads is checked against a SHA-256, and nothing downloaded is executed while building. The build runs in an isolated reusable workflow and signs its provenance (SLSA Build Level 3, `gh attestation verify`). Publishing waits for the maintainer's approval, release tags can't be moved or deleted, and published releases are immutable. |
| Pinterest and X windows | Each is a separate QtWebEngine process with Chromium's own sandbox left on, also inside bubblewrap. Requests outside its site and the sign-in pages are blocked before they leave the computer. Downloads, permissions, clipboard access and full screen are refused, and links to other sites go through Yamori's usual check and confirmation. The windows' buttons live in a script world the site's scripts can't see. |
| Sandbox | `run-sandboxed.sh` and the AppImages: bubblewrap with every namespace unshared except network, `/usr` read-only, a minimal `/etc`, no `/home`, no D-Bus, private `/proc` and `/tmp`, all capabilities dropped. Only the project folder is writable. Inside the sandbox, confirmed links are copied to the clipboard instead of starting a browser. |

## Is Yamori the right tool?

| If you want… | Use |
|---|---|
| Your saved X posts and Pinterest pins archived without an account, sandboxed, with a library to browse | Yamori |
| Bulk downloads from X and hundreds of other sites, from a command line, with your account cookies | [gallery-dl](https://github.com/mikf/gallery-dl) |
| Videos from almost anywhere | [yt-dlp](https://github.com/yt-dlp/yt-dlp) |
| A heavy-duty, tag-everything personal media archive | [Hydrus Network](https://github.com/hydrusnetwork/hydrus) |

<details>
<summary><b>Layout on disk</b></summary>
<br>

```
data/
  library.sqlite3            index of links and posts
  settings.json
  logs/yamori.log
  posts/<post id>/            (a pin: posts/p<pin id>/)
    post.json                normalized post + the provider's raw response
    avatar.jpg  banner.jpg
    media_01.jpg  media_02.mp4  media_02_preview.jpg  media_03.webp (GIF)
    q_avatar.jpg  q_media_01.jpg   (quoted post)
inbox/                       drop Telegram exports here
.runtime/pinterest/          the Pinterest window's cookies and cache ("Sign out and wipe" clears it)
.runtime/x/                  the same for the X window
```

</details>

<details>
<summary><b>Architecture</b></summary>
<br>

```
src/yamori/
  bootstrap.py, paths.py     environment confinement, project-local layout, logging
  config.py                  validated settings (pydantic)
  domain/                    immutable models, X and Pinterest link parsing (no I/O, no Qt)
  sources/telegram_export.py Telegram Desktop JSON/HTML export reader
  net/http.py                allowlisted, size-capped HTTPS client
  providers/                 X embed, FxTwitter and Wayback strategies, fallback chain; Pinterest
  browser/                   the Pinterest and X windows: own process, request policy, message bridge
  isolation/                 confined parser processes for every untrusted input
  storage/                   SQLite repository, media store (staging, sniffing)
  services/                  archiver, GIF conversion, link safety, composition root
  ui/                        PySide6 pages, grid tiles, motion and scroll physics, theme
packaging/                   the shared bubblewrap sandbox, the AppImage builds
.github/workflows/           CI checks, Scorecard, and releases built from signed tags
```

Layers depend inward only: `ui → services → providers/storage/net → domain`. Code that
reads untrusted input runs in a parser process (`isolation/`); the rest of the app gets
only the checked results.

</details>

## License

Yamori's source code is free software under the GNU General Public License, version 3 only
(GPL-3.0-only). The full text is in [LICENSE](LICENSE), and [NOTICE](NOTICE) has the summary.

The GPL covers the code and nothing else. The names Yamori, 夜守, Rylaix and Lunari, the orb
mark, the Lunari character and every picture in this repository (the app's portraits, the
README art and the screenshots) belong to Rylaix, all rights reserved. You may pass them on
only inside an unmodified copy of Yamori. A fork must take a new name and remove all of them,
and none of it may be redrawn, reused elsewhere, or used to train or prompt an AI model.
[BRAND-LICENSE.md](BRAND-LICENSE.md) has the full terms.

DM Sans and JetBrains Mono are third-party fonts, bundled under the SIL Open Font License 1.1
(`src/yamori/ui/fonts/`).

Yamori is a personal archiving tool. It is not affiliated with or endorsed by X Corp.,
Pinterest, Telegram, FxTwitter or the Internet Archive. Archive what you're allowed to keep,
respect the people who made it, and don't redistribute other people's work.

<br>

<p align="center">
  <img src="docs/branding/readme/outro.png" alt="Saved. Kept. Yours. Lunari leans on a glowing vending machine in a night alley, can in hand: Want one? ...Mine." width="100%">
</p>

<p align="center"><sub>Lunari character art © Rylaix · made under the night sakura · <a href="https://rylaix.com">rylaix.com</a></sub></p>

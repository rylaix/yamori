# Roadmap

What's next for Yamori, roughly in order.

## Sources

0. **Pinterest.** Pins and boards, archived like X posts: full-size images, video, title,
   description and pinner, with no account. The name and branding already fit any source.
   The code doesn't yet: link parsing (`domain/`) and the providers (`providers/`) are
   X-specific and need splitting per source first.

## Memory and performance

A real 193-post library (headless, 2026-11-28) uses about 165 MB right after start, about
235 MB in steady use, and about 307 MB at a short peak after opening many posts.

1. **A memory target, measured on a real desktop.** Something like under 150 MB idle and
   under 300 MB at peak with 1,000 posts. A desktop with Wayland and the NVIDIA driver
   hasn't been measured yet; GPU drivers often add 50 MB or more.
2. **A memory regression test** that opens a fixture library, scrolls and opens posts, and
   fails above the target.
3. **Small savings** of about 20-40 MB: a setting for the thumbnail cache size (default
   32 MB), loading QtMultimedia only when the first video plays, and freeing transition
   snapshots when each animation ends.

## Security

4. **Untrusted data in a separate process.** Images from the network would be decoded, and
   HTML and JSON parsed, in a worker with no network and no write access, which hands back
   only checked results. Browsers and OpenSSH work this way. ffmpeg already runs in its own
   process.

## Distribution

5. **More packages.** The AppImage is done (`packaging/appimage/`, built by the release
   workflow). Still open: a Flatpak on the KDE runtime, which shares Qt with other KDE apps,
   and `pip-audit` in CI.
# Roadmap

What's next for Yamori, roughly in order.

## Sources

0. **The Pinterest window in the AppImage.** Pin links work everywhere, but the window needs
   QtWebEngine, about 195 MB more, which the AppImage leaves out for now. Options: ship it in
   the AppImage, or offer it as a separate, verified download.
1. **Already-saved pins marked in the Pinterest window**, so a pin isn't saved twice, and
   "removed from board" shown on a pin's page in the library.

## Memory and performance

A real 193-post library (headless, 2026-11-28) uses about 165 MB right after start, about
235 MB in steady use, and about 307 MB at a short peak after opening many posts.

2. **A memory target, measured on a real desktop.** Something like under 150 MB idle and
   under 300 MB at peak with 1,000 posts. A desktop with Wayland and the NVIDIA driver
   hasn't been measured yet; GPU drivers often add 50 MB or more.
3. **A memory regression test** that opens a fixture library, scrolls and opens posts, and
   fails above the target.
4. **Small savings** of about 20-40 MB: a setting for the thumbnail cache size (default
   32 MB), loading QtMultimedia only when the first video plays, and freeing transition
   snapshots when each animation ends.

## Distribution

5. **More packages.** The AppImage is done (`packaging/appimage/`, built by the release
   workflow). Still open: a Flatpak on the KDE runtime, which shares Qt with other KDE apps,
   and `pip-audit` in CI.
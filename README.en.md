# Transfer Plus — Bilingual PDF Reading for Zotero

[简体中文](README.md) | **English**

With a single click of "Translate" in Zotero, Transfer Plus produces a complete bilingual companion PDF that preserves the original layout and mathematical formulas: your paper is **never uploaded to any cloud parsing service** — BabelDOC 0.7.1 performs layout and typesetting locally, and only the text to be translated is sent to the LLM API you configure.

## Current release 0.4.6

Figure artwork, including axis labels, legends and internal annotations, stays in its original language. Captions and separately typeset subcaptions are translated. Reference lists stay in the original language. Appendices and acknowledgements following the list remain eligible for translation. The service checks the rendered artwork and caption anchors in the finished PDF. Each new full translation also checks for lost rotated text. Where source glyphs, position, orientation and rendered pixels agree, the original searchable figure labels are restored to the translated PDF. Conflicting or uncertain labels are reported by page. Nested PDF objects now preserve paint order during parsing, so a header inside a form no longer interrupts buffered body text. Standalone imports and method names can be kept verbatim when their usage in the source confirms their identity. [Acceptance results and scope](docs/ACCEPTANCE.md)

Install the 0.4.6 Windows runtime and matching Zotero XPI. Existing translations can be opened offline. To apply the new checks to an earlier translation, right-click the original attachment and choose **Update translation**. [Download 0.4.6](https://github.com/let778750-cpu/transfer-plus/releases/tag/v0.4.6) · [Version history](docs/CHANGELOG.md)

## Demo

![Transfer Plus demo: original English paper and Chinese translation side by side in Zotero](assets/demo.png)

The original and translated PDFs open side by side for synchronized reading and annotation. The original provides a reference for formula line breaks, footnote markers and bibliography boundaries.

## Features

- **One-click translation**: a single "Translate" button performs the local archive check, gap detection, translation, full-PDF typesetting and in-place attachment update; once a translation exists the button toggles the bilingual pair, while re-audits and re-translations are triggered explicitly via "Update translation" in the context menu, reusing existing output and only filling gaps.
- **In-place bilingual reading**: when a translation finishes, the same reading view automatically becomes an original/translation side-by-side pair, restored automatically after restarting Zotero; one click closes it back to the plain original and another reopens it instantly from the local archive, with the translation and annotations kept throughout.
- **Papers never leave your machine**: BabelDOC 0.7.1 + onnxruntime parse and typeset locally — no queueing, no cloud OCR; only the text to translate is sent to the API you configure.
- **Formula and numeric checks** validate placeholders, common measured quantities and decimal suffixes adjacent to protected glyphs. If retries drop markup from a long paragraph, recovery protects complete math objects or keeps definition and citation styles locally while translating their text. The reader lists paragraphs that still need review.
- **In-place attachment update**: translations are written into the same Chinese attachment — atomic replacement that keeps the attachment ID and annotations; a backup is taken before every update.
- **Resumable jobs & caching**: jobs can be cancelled and resumed; re-running with unchanged rules makes zero model requests. Measured locally on a 15-page paper: ~2.4 minutes cold start for full delivery, 0.14-second cache hit on the second click.
- **Quota & rate-limit protection**: field-proven rate limiting, quota circuit breaker, `{{N}}` placeholder validation and cancellation semantics; the plugin pauses when quota is exhausted and never silently switches to paid plans.
- **Vendor-neutral translation backend**: standard OpenAI-compatible protocol — any model that follows instructions reliably works (GPT, Claude, Kimi, GLM, DeepSeek, Qwen, etc.); the base URL and model are fully configurable, including third-party or self-hosted endpoints.
- **Credential safety**: API keys are stored encrypted with Windows DPAPI, bound to the current Windows account; the source code, packages and logs contain no credentials.

## Requirements

| Dependency | Requirement |
|---|---|
| OS | Windows 10/11 (64-bit; the runtime ships an isolated Python and does not touch your system environment) |
| Zotero | 10.x |
| Translation API | An API key for any OpenAI-compatible LLM API (GPT, Claude, Kimi, GLM, DeepSeek, Qwen, etc. — the exact model is your choice; API base URL and model are freely configurable) |

## Installation (3 steps)

When upgrading, let ongoing translations finish and exit Zotero first. Install into your existing runtime location to keep using your API settings and translation archives.

1. **Install the local service**: download the `research-max-bilingual-runtime-<version>-win64.zip` specified in the [release notes](../../releases), extract it to any temporary folder and run inside it:

   ```powershell
   powershell -ExecutionPolicy Bypass -File install-runtime.ps1
   ```

   The script verifies the SHA256 of every file before installing (default location `D:\ZoteroTools\research-max-bilingual`, or `%LOCALAPPDATA%` if there is no D: drive; customize with `-RuntimeRoot <path>`).

2. **Install the plugin**: download the `research-max-bilingual-<version>.xpi` from the same release notes, then in Zotero choose **Tools → Plugins → gear icon (top right) → Install Plugin From File** and select the file.

3. **Configure the translation API**: open **Tools → 中文对照设置 (Bilingual Settings)**, choose "Custom (any OpenAI-compatible service)" and fill in the **API base URL** and **model** fields, or use a built-in preset as a shortcut, then paste your API key and click **Save**; use "Test connection" to verify. Any mainstream family works — GPT, Claude, Kimi, GLM, DeepSeek, Qwen, etc. — and the exact model is up to you, as long as it follows instructions reliably (strictly preserving the `{{N}}` math placeholders); a text-only model is sufficient.

> Since 0.4.0, **no OCR cloud token is required** and paper files are never uploaded.

## Everyday use

- Open an item's PDF and click **Translate** in the toolbar. The button shows its working state; you can click **Cancel** mid-run — cancelling keeps the progress, and clicking again resumes.
- When the translation finishes, the same reading view becomes a **side-by-side pair** (original left, translation right) and is restored automatically after restarting Zotero. The button then reads **Close pair** — clicking it returns to the plain original (translation and annotations kept); clicking **Open pair** reopens it instantly from the local archive.
- Translations are stored as a "中文对照" (bilingual) child attachment under the item (independently annotatable, synced with your library); when you re-translate after changing settings, superseded old pairs are moved to the trash automatically — annotated ones are kept and reported.
- Translations are written directly into the Chinese PDF, which reads **side by side** with the original — synchronized or independent scrolling; the toolbar shows the written-text ratio.
- The **Needs review** menu lists unfinished or preserved regions and locates them on click — nothing is silently hidden.
- Bibliographies stay in the original language, including article titles, authors, journal names, dates, DOIs and URLs. Sentences containing in-text citations are translated with their citation markers intact.
- Uninstalling the plugin stops the local service; all imported translations, annotations and local archives are kept.

## Privacy

- PDFs are parsed and typeset on this machine only; the only outbound traffic is the text segments to be translated, sent to the translation API you configured.
- API keys are encrypted with Windows DPAPI and bound to the current Windows account.
- Local caches (layout inventories, paragraph translations, final PDFs, quality reports) live under `data/` in the runtime directory and can be deleted manually at any time; logs contain no credentials or paper content.

## Open-source projects used

This project derives from and combines the following open-source projects (all upstreams are AGPL-3.0, which is why this repository as a whole is published under AGPL-3.0-or-later):

| Project | Pinned version | Role | License |
|---|---|---|---|
| [BabelDOC](https://github.com/funstory-ai/BabelDOC) | 0.7.1 | Local PDF parsing & layout engine (the 0.4.0 kernel), with the [engine-patches](engine-patches/README.md) adaptation | AGPL-3.0 |
| [Z-Transplit](https://github.com/Liozhang/z-transplit) | 1.20.0 | Reader split-pane and synchronized reading (adapted for annotations) | AGPL-3.0 |
| [Zotero PDF2zh](https://github.com/guaguastandup/zotero-pdf2zh) | 4.1.8 | Task management framework | AGPL-3.0 |
| [PDFMathTranslate Next](https://github.com/PDFMathTranslate-next/PDFMathTranslate-next) | 2.10.2 | Legacy dependency (removed since 0.3; license notice retained) | AGPL-3.0 |
| [Source Han Serif](https://github.com/adobe-fonts/source-han-serif) | — | CJK font | SIL OFL 1.1 |
| [Noto Serif](https://github.com/notofonts/noto-fonts) | — | Latin fallback font | SIL OFL 1.1 |

The runtime package additionally bundles PyMuPDF, Flask, the OpenAI client, Requests, Pillow, FileLock and other dependencies; the full inventory (versions and licenses) ships as `dependency-inventory.json` inside the runtime package along with each `dist-info`. License texts are collected in [licenses/](licenses/README.md).

## Known limitations

- Scanned PDFs (no text layer) **fail fast with a clear message** — no unreliable guess translation.
- Math protection is based on item-by-item verification (glyphs, fonts, positions, sizes, object aspect ratios); it only catches the errors it explicitly covers and cannot prove every PDF correct; unsafe regions fall back to the original text.
- The coverage ratio is the share of translated text written into the PDF — not translation accuracy or recognition recall.
- The runtime package currently supports 64-bit Windows only.

## License

[AGPL-3.0-or-later](LICENSE). This repository contains modifications and adaptations of several AGPL-3.0 upstream projects and is therefore distributed as a whole under AGPL-3.0 as their licenses require; reused files retain their original authors' notices.

## Development

```powershell
npm ci          # install build dependencies (Node.js)
npm test        # plugin tests (Node)
npm run build   # build the XPI into dist/
python -m unittest discover -s tests -p 'test_*.py'   # local service tests (Python 3.12)
```

- `scripts/build_runtime.py`: builds the isolated runtime from Python 3.12, fonts, locked dependencies and the shared engine patch. See the [native build instructions](engine-patches/README.md) for toolchain and wheel options.
- `scripts/package_release.py --runtime <runtime dir>`: produces the XPI-matching runtime package, source archive, dependency inventory and SHA256 checksums; it refuses to package data, keys or papers.
- See [engine-patches/README.md](engine-patches/README.md) for engine adaptation notes and [docs/CHANGELOG.md](docs/CHANGELOG.md) for the version history.

Each [GitHub release](https://github.com/let778750-cpu/transfer-plus/releases) is tagged at its source commit. The notes describe user-visible changes, validation scope, required upgrade files and the changes since the preceding version. Installable releases include the XPI, matching Windows runtime, source archive and SHA-256 checksums. Historical source-only releases are labeled in their titles.

v0.4.0 is the first public release.

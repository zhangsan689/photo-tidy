# photo-tidy

[简体中文](README.md) | English

![Before and after](docs/demo.png)

Sort photos into `year/month` folders by the date they were taken.

Camera cards, phone exports and chat-app saves usually end up in one flat folder. This reads the EXIF date and puts each file somewhere like `2023/08/`. If there's no EXIF, it looks at the filename, then the parent directories, and only then falls back to the file's modification time.

## Install

Not on PyPI yet, install from the repo:

```bash
pip install "photo-tidy[exif] @ git+https://github.com/zhangsan689/photo-tidy.git"
```

`[exif]` pulls in Pillow and pillow-heif, for reading EXIF in JPEG and HEIC files. It runs without them too, but then only filenames and modification times are available for dating files.

Or grab the wheel from [Releases](https://github.com/zhangsan689/photo-tidy/releases), or install from source:

```bash
git clone https://github.com/zhangsan689/photo-tidy.git
cd photo-tidy
pip install -e ".[exif]"
```

## Usage

Preview first, without touching anything:

```bash
phototidy ~/Downloads/photos ~/Album --dry-run
```

```
  源文件                         拍摄时间              来源        目标文件夹
  ------------------------------------------------------------------------
  IMG_20220704_091500.jpg      2022-07-04 00:00:00  filename  2022/07
  度假.jpg                      2023-08-15 14:03:22  exif      2023/08
  截图无信息.jpg                  2024-03-08 17:22:10  mtime     2024/03
```

The CLI output is in Chinese. `来源` is where the date came from.

Drop `--dry-run` once the table looks right:

```bash
phototidy ~/Downloads/photos ~/Album
```

```
相册/
├── 2022/07/IMG_20220704_091500.jpg
├── 2023/08/度假.jpg
└── 2024/03/截图无信息.jpg
```

Name collisions get a suffix (`photo_1.jpg`); existing files are never overwritten.

Inspect a single file:

```bash
phototidy --info IMG_20230815_140322.jpg
```

Keep the originals and include videos:

```bash
phototidy ~/CameraCard ~/Album --copy --include-videos
```

## Options

| Option | What it does |
|---|---|
| `--dry-run` | Print the plan, change nothing |
| `--copy` | Copy instead of move, keep originals |
| `--include-videos` | Include mp4 / mov files |
| `--no-recursive` | Top level only |
| `--strict-date` | Put undated files in `未识别日期` instead of guessing |
| `--date-fmt "%Y-%m"` | Use `2023-08` style folder names |
| `--info some.jpg` | Show one file's detected date only |

## Config

```bash
phototidy --init-config
```

Writes `phototidy.toml`:

```toml
[phototidy]
date_fmt = "%Y/%m"
recursive = true
include_videos = false
copy = false
strict_date = false
ignore_dirs = [".git", "__pycache__", ".phototidy"]
```

Lookup order: `--config` → `~/.phototidy.toml` → `phototidy.toml` in the current directory.

## How the date is picked

First match wins:

1. **`exif`** — `DateTimeOriginal` / `CreateDate`, present in camera and phone originals
2. **`filename`** — a date in the name, like `IMG_20230815_140322.jpg`
3. **`filepath`** — a parent path shaped like `2023/08/`
4. **`mtime`** — modification time. Chat apps reset this to the day you received the file, so it's unreliable
5. **`unknown`** — goes into `未识别日期`

With `--strict-date`, modification time isn't used for guessing.

## Batch repair

`repair` puts every format behind one fallback chain: it starts with the
format-specific strategy, moves to the next one when that fails, and ends
with magic-number carving as a last resort.

```bash
mendkit repair bad.mp3 cut.mp4 half.zip         # dry-run by default
mendkit repair bad.mp3 --yes                    # actually write results
mendkit repair files/* --yes --outdir fixed
mendkit repair cut.mp4 --yes --reference healthy-from-same-camera.mp4
mendkit repair files/* --on-failure quarantine --yes
mendkit formats                                # list recognized formats
```

**46 formats** across 7 categories: images, audio, video, archives,
documents and more. Container and codec are tracked separately; the
extension is only a hint. Audio uses MPEG frame chains, WAV chunk chains,
Ogg page isolation, FLAC metadata blocks and AAC ADTS; video uses moov
detection and remuxing for MP4/MOV/3GP, MKV Cues, AVI chunk chains, TS
packets and FLV tags; archives use multipart joining, ZIP per-entry
recovery, directory rebuild and block-level gzip/bzip2/xz tolerance;
images use JPEG segments and PNG chunk CRC.

**The original is read-only throughout**; strategies can only write new
files. Any exception is caught by the pipeline and turned into the next
strategy, with every fallback recorded in `attempts`. If everything fails,
you get a `.failed.json` report instead of a traceback, and the original
is neither deleted nor modified. `--on-failure quarantine` also leaves a
copy plus `restore.json`. Statuses are `intact`, `repaired`, `inferred`,
`partial`, `skipped` and `failed`: rewriting a VBR header is only
`inferred` (looks fine, sound quality unchanged), a missing index is only
`partial`, and neither is passed off as `repaired`.

Missing ffmpeg is not an error, just one fewer strategy. Without an
explicit reference video, a healthy file with the same brand is looked up
in the same directory; if there is none the chain keeps going.

## Other commands

Installing also gives you `mendkit`, one entry point for a set of independent
small tools:

```bash
mendkit                       # list all commands
mendkit scan ~/photos         # ten checkers in one pass, read-only by default
mendkit index ~/photos --save index.json
mendkit index . --load index.json --ext .jpg --since 2024-01-01
mendkit rename ~/photos       # rename by capture time, dry-run unless --yes
mendkit privacy photo.jpg --gps-only
mendkit salvage broken.zip -o recovered
mendkit restore .mendkit-quarantine/<stamp>/restore.json
mendkit semantic ~/photos --query 'warm dark'   # search by content labels
mendkit semantic ~/photos --like that.jpg       # similarity search
mendkit faces ~/photos --group                  # face boxes and person clusters
mendkit transcribe recording.mp3               # local speech to text
```

The rest: `photos` (organize by date), `zipfix` (ZIP directory repair),
`lyrics` (lyrics format repair), `tags` (rewrite MP3 tag/cover encoding),
`media` (real audio/video transcoding).

Each command is one py file under `mods/`. Adding a feature means a new file
plus one line in the `mendkit.py` registry; old modules stay untouched.
Core commands are standard library only. The three recognition commands keep
their third-party backends optional, with no hard import at module top level;
without them the report says which part was skipped instead of inventing
results. `pip install '.[recognize]'` brings Pillow, opencv-python and
onnxruntime.

### Semantic search, faces, speech

- `semantic` derives explainable content labels (warm tone, low light, white
  document, greenery) from locally computed image features and supports label
  queries and similarity search. `basis` is `heuristic`, **not model-level
  semantic understanding**. Vector search needs an explicit local `.onnx`
  image tower via `--backend onnx --model`; nothing is downloaded, and without
  a text tower natural-language vector search is not claimed.
- `faces` uses the Haar cascade shipped with opencv-python, then groups crops
  into person clusters. Unlabelled clusters get numbers only, status
  `inferred`: **no names, no identity claims**. `--export-crops` writes crops
  only when a directory is given explicitly.
- `transcribe` extracts 16k mono audio with ffmpeg and hands it to a local
  whisper / whisper-cpp / vosk backend. With no ffmpeg or no backend, each
  item is `skipped` with a reason: **no cloud API, no upload, no invented
  transcript**.

All three are read-only on originals. A bad file is skipped, never the whole
batch. `--save`/`--json` writes a separate report, `--load` reads one back.

The checkers are read-only by default. `scan --clean` moves files to a
quarantine and leaves a `restore.json`, and `restore` puts them back.
`privacy` writes a new `.clean` file instead of overwriting the original.
`rename` prints a plan until `--yes`. `salvage` decodes each entry on its
own, skips the bad one and reports a status per entry in
`salvage-report.json`; entries whose compressed data is gone are marked
`no-data` rather than filled in.

## FAQ

**Q: Pillow is installed but EXIF still isn't read?**
Run `phototidy --info your.jpg`. If `来源` says `mtime`, the EXIF was stripped. WeChat, QQ and similar apps compress images that way, leaving only the filename or modification time.

**Q: Does HEIC (iPhone originals) work?**
With `[exif]` installed, yes, EXIF is read normally. Without the plugin, HEIC falls back to the filename or modification time instead of failing the batch.

**Q: What happens if it fails halfway?**
Files already processed are in place, the rest are untouched. Use `--copy` the first time.

## A few repair tools

There's also a launcher script `mendkit` for unrelated small jobs:

```bash
python3 mendkit            # list commands
python3 mendkit photos ... # the photo sorter above
```

| Command | What it does |
|---|---|
| `zipfix` | Rebuild the directory of a ZIP whose tail or central directory is broken but data is fine |
| `lyrics` | Rewrite broken timestamps and encoding while keeping the lyric text |
| `tags` | Detect the real encoding of MP3 lyrics and cover descriptions, then rewrite both the flag and the text |
| `media` | Real transcoding, not renaming; the WAV path is built in, others need a local ffmpeg |

The repair commands use only the standard library; recognition commands use optional backends and say so when missing. To add a feature, drop one new py
under `mods/` and add a line to the registry in `mendkit.py`; existing modules
stay untouched. `media` checks for ffmpeg first and says so when it's missing,
rather than quietly changing the extension.

## License

[MIT](./LICENSE) © zhangsan689

If it works for you, leave a star.

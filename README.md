# photo-tidy

[English](README.en.md) | 简体中文

![整理前后对比](docs/demo.png)

按拍摄时间把照片归进 `年/月` 文件夹。

相机卡、手机导出、微信保存的照片，最后总是堆在一个文件夹里。这个工具读 EXIF 里的拍摄时间，把它们归进 `2023/08/` 这样的目录。读不到 EXIF 的，依次看文件名、所在目录名，最后才用修改时间。

## 安装

还没传到 PyPI，从仓库装：

```bash
pip install "photo-tidy[exif] @ git+https://github.com/zhangsan689/photo-tidy.git"
```

`[exif]` 带 Pillow 和 pillow-heif，读 JPEG 和 HEIC 的 EXIF 要用。不装也能跑，只是判断日期时只能靠文件名和修改时间。

也可以从 [Releases](https://github.com/zhangsan689/photo-tidy/releases) 下载 wheel 直接装，或者从源码跑：

```bash
git clone https://github.com/zhangsan689/photo-tidy.git
cd photo-tidy
pip install -e ".[exif]"
```

## 用法

先预演，不动文件：

```bash
phototidy ~/Downloads/照片 ~/相册 --dry-run
```

```
  源文件                         拍摄时间              来源        目标文件夹
  ------------------------------------------------------------------------
  IMG_20220704_091500.jpg      2022-07-04 00:00:00  filename  2022/07
  度假.jpg                      2023-08-15 14:03:22  exif      2023/08
  截图无信息.jpg                  2024-03-08 17:22:10  mtime     2024/03
```

确认没问题就去掉 `--dry-run`：

```bash
phototidy ~/Downloads/照片 ~/相册
```

```
相册/
├── 2022/07/IMG_20220704_091500.jpg
├── 2023/08/度假.jpg
└── 2024/03/截图无信息.jpg
```

重名会自动加后缀（`photo_1.jpg`），不会覆盖已有文件。

查看单张照片的信息：

```bash
phototidy --info IMG_20230815_140322.jpg
```

保留原件、连视频一起整理：

```bash
phototidy ~/相机卡 ~/相册 --copy --include-videos
```

## 选项

| 选项 | 作用 |
|---|---|
| `--dry-run` | 预演，只打印不改动 |
| `--copy` | 复制模式，保留源文件 |
| `--include-videos` | 连同 mp4 / mov 一起整理 |
| `--no-recursive` | 只处理顶层，不进子目录 |
| `--strict-date` | 猜不出日期的丢进「未识别日期」 |
| `--date-fmt "%Y-%m"` | 改成 `2023-08` 这样的文件夹名 |
| `--info 某张.jpg` | 只看这张图的拍摄时间，不整理 |

## 配置

```bash
phototidy --init-config
```

生成 `phototidy.toml`：

```toml
[phototidy]
date_fmt = "%Y/%m"
recursive = true
include_videos = false
copy = false
strict_date = false
ignore_dirs = [".git", "__pycache__", ".phototidy"]
```

查找顺序：命令行 `--config` → `~/.phototidy.toml` → 当前目录 `phototidy.toml`。

## 时间是怎么判断的

按优先级往下试，命中就停：

1. **`exif`** — EXIF 的 `DateTimeOriginal`／`CreateDate`，相机和手机原图都有
2. **`filename`** — 文件名里的日期，如 `IMG_20230815_140322.jpg`
3. **`filepath`** — 父目录形如 `2023/08/` 时取用
4. **`mtime`** — 文件修改时间。微信、QQ 传过的图这个时间会是传输当天，不准
5. **`unknown`** — 放进「未识别日期」

不想用修改时间猜的话加 `--strict-date`，判断不出的统一放进 `未识别日期/`。

## 其他命令

装好之后会多一个 `mendkit`，一个命令管一组独立的小工具：

```bash
mendkit                       # 列出全部命令
mendkit scan ~/照片            # 一次跑十种扫描，默认只读
mendkit index ~/照片 --save 索引.json
mendkit index . --load 索引.json --ext .jpg --since 2024-01-01
mendkit rename ~/照片          # 按拍摄时间重命名，默认预演，--yes 才改
mendkit privacy 待发.jpg --gps-only
mendkit salvage 坏包.zip -o 救回来的
mendkit restore .mendkit-quarantine/<时间>/restore.json
```

其余命令：`photos`（整理时间）、`zipfix`（ZIP 目录修复）、`lyrics`（歌词格式修复）、
`tags`（MP3 标签与封面编码重写）、`media`（音视频真转码）。

每个命令单独一个 py 放在 `mods/`，加新功能不用改旧模块，只在 `mendkit.py`
的注册表里加一行。全部只用标准库；`scan` 的相似图判定和 `privacy` 之外
的图片格式识别在装了 Pillow 时更准，没装会明说哪部分没算，不会编结果。

扫描类默认只读。`scan --clean` 才动文件，而且只移到隔离区并留
`restore.json`，`restore` 能原样放回；`privacy` 默认写 `.clean` 新文件，
不覆盖原图；`rename` 默认只打印。`salvage` 把每个条目单独解，坏的那条
跳过、剩下的照常拿出来，状态写进 `salvage-report.json`，压缩数据本身
被覆盖的条目救不回来就标 `no-data`，不编内容。

## 常见问题

**Q：装了还是读不出 EXIF？**
先跑 `phototidy --info 你的图.jpg`。显示来源是 `mtime`，说明 EXIF 被抹掉了，微信、QQ、部分社交平台压缩过的图都会这样，只能靠文件名或修改时间。

**Q：HEIC（iPhone 原图）支持吗？**
装了 `[exif]` 就能读 HEIC 的 EXIF。没装插件时 HEIC 只能靠文件名或修改时间归类，不会报错中断。

**Q：中途出错会丢文件吗？**
已完成的部分到位，未完成的部分还在原地。第一次用建议加 `--copy`。

## 几个修补小工具

仓库里另有一个启动脚本 `mendkit`，管几个各不相干的小功能：

```bash
python3 mendkit            # 列出命令
python3 mendkit photos ... # 就是上面的照片整理
```

| 命令 | 干什么 |
|---|---|
| `zipfix` | ZIP 的目录或尾部信息坏了、数据还好，重建目录 |
| `lyrics` | 歌词文本还在、时间戳和编码坏了，重写格式 |
| `tags` | 看 MP3 标签里歌词和封面的实际编码，把标志和文本一起重写成 UTF-8 |
| `media` | 音视频真转码，不是改后缀；WAV 路径内置，其它格式要本机 ffmpeg |

这些命令只依赖 Python 标准库。加新功能时在 `mods/` 下单独建一个 py，
再往 `mendkit.py` 的注册表里加一行就行，不用往旧模块里塞。
`media` 用到 ffmpeg 时会先探测，没有就明说做不了，不会悄悄改个扩展名交差。

## 许可

[MIT](./LICENSE) © zhangsan689

如果好用就给个星吧。

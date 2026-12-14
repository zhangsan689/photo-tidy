<div align="center">

# 📷 photo-tidy

![整理前后对比](docs/demo.png)

**按拍摄时间，把一堆乱糟糟的照片自动整理进 `年/月` 文件夹。**

一个开箱即用的中文命令行工具 · 零配置 · 绝不覆盖文件

</div>

---

## 为什么写这个

相机卡、手机导出、微信保存、别人发来的照片，最后总是堆在一个文件夹里，几千个文件按名字排得乱七八糟。

`photo-tidy` 读每张照片 **EXIF 里的拍摄时间**，把它们归进 `2023/08/` 这样的文件夹。整理完，你的相册就是一条时间线。

## ✨ 特点

- **真的按拍摄时间**，不是按文件名，也不是按修改时间（修改时间会在拷贝、微信传输后被改掉）
- **绝不覆盖任何文件**，重名自动变成 `photo_1.jpg`、`photo_2.jpg`
- **先预演再执行**，`--dry-run` 让你看清楚会发生什么
- **默认移动，可改复制**，怕丢原件就加 `--copy`
- **多种时间来源兜底**：EXIF → 文件名日期 → 路径日期 → 修改时间
- **零依赖也能跑**，纯标准库；装了 Pillow 才能读 EXIF（强烈建议装）

## 📦 安装

```bash
pip install photo-tidy
```

或者直接从源码跑：

```bash
git clone https://github.com/zhangsan689/photo-tidy.git
cd photo-tidy
pip install Pillow
```

## 🚀 用法

**第一步，永远先预演**（不改动任何文件）：

```bash
phototidy ~/Downloads/照片 ~/相册 --dry-run
```

会打印一张表：

```
  源文件                         拍摄时间              来源        目标文件夹
  ------------------------------------------------------------------------
  IMG_20220704_091500.jpg      2022-07-04 00:00:00  filename  2022/07
  度假.jpg                      2023-08-15 14:03:22  exif      2023/08
  截图无信息.jpg                  2026-12-14 12:37:01  mtime     2026/12
```

**第二步，确认无误后执行**：

```bash
phototidy ~/Downloads/照片 ~/相册
```

整理完长这样：

```
相册/
├── 2021/
│   └── 01/
│       └── 老照片.jpg
├── 2022/
│   └── 07/
│       └── IMG_20220704_091500.jpg
└── 2023/
    └── 08/
        └── 度假.jpg
```

## 🛠 常用选项

| 选项 | 作用 |
|---|---|
| `--dry-run` | 预演，只打印不改动 |
| `--copy` | 复制模式，保留源文件 |
| `--include-videos` | 连同 mp4 / mov 一起整理 |
| `--no-recursive` | 只处理顶层，不进子目录 |
| `--strict-date` | 严格模式，猜不出日期的丢进「未识别日期」 |
| `--date-fmt "%Y-%m"` | 改成 `2023-08` 这样的文件夹名 |
| `--info 某张.jpg` | 只看这张图的拍摄时间，不整理 |

**查看单张照片的信息**：

```bash
phototidy --info IMG_20230815_140322.jpg
```

**保留原件，连视频一起整理**：

```bash
phototidy ~/相机卡 ~/相册 --copy --include-videos
```

## ⚙️ 配置文件

```bash
phototidy --init-config
```

在当前目录生成 `phototidy.toml`，之后就不用每次敲参数了：

```toml
[phototidy]
date_fmt = "%Y/%m"
recursive = true
include_videos = false
copy = false          # 改成 true 就永远保留原件
strict_date = false
ignore_dirs = [".git", "__pycache__", ".phototidy"]
```

配置文件查找顺序：命令行 `--config` → `~/.phototidy.toml` → 当前目录 `phototidy.toml`。

## 🔍 时间是怎么判断的

按优先级往下试，命中就停：

1. **`exif`** — EXIF 的 `DateTimeOriginal`／`CreateDate`。最准，相机和手机原图都有
2. **`filename`** — 文件名里的日期，如 `IMG_20230815_140322.jpg`、`2023-08-15 出游.jpg`
3. **`filepath`** — 父目录形如 `2023/08/` 时取用
4. **`mtime`** — 文件修改时间兜底。**注意**：微信、QQ 传过的图这个时间会是传输当天，不准
5. **`unknown`** — 实在没辙，放进「未识别日期」

如果你**不希望**用修改时间猜，加 `--strict-date`，判断不出的会统一放进 `未识别日期/`，宁可不分也不错分。

## 🛡 安全保证

- **永不覆盖**：目标存在就自动加后缀
- **永不删除**：移动模式下也只用 `shutil.move`，不碰你的原件内容
- **预演先行**：`--dry-run` 下不会创建任何目录、不会改任何文件
- 失败的文件会在最后汇总列出，**不会因为一张图出错就中断整批**

## ❓ 常见问题

**Q：装了还是读不出 EXIF？**
先跑 `phototidy --info 你的图.jpg`。如果显示来源是 `mtime`，说明这张图的 EXIF 被抹掉了——微信、QQ、部分社交平台压缩过的图都会这样，这类图只能靠文件名或修改时间。

**Q：HEIC（iPhone 原图）支持吗？**
扩展名是认的，但能否读出 EXIF 取决于你装的 Pillow 有没有 HEIF 插件。`pip install pillow-heif` 即可。

**Q：会不会把文件搞丢？**
默认移动模式下，如果中途出错，已完成的部分已经到位、未完成的部分还在原地。强烈建议第一次用 `--copy`。

## 📄 许可

[MIT](./LICENSE) © zhangsan689

---

<div align="center">

如果省了你的时间，给个 ⭐ 就是最好的支持

</div>

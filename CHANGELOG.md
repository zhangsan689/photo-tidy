# 更新记录

## 0.6.0

补上成熟相册最招人的三项：语义识别、人脸、语音转写。都是本机功能，
不联网、不拉模型、不上传文件，原图全程只读。

- `semantic`：Pillow 算可见特征，出可解释内容标签（暖色调 / 暗光 /
  白底文档 / 绿植风景等），支持标签查询与以图搜图。默认 `basis=heuristic`，
  明说不是模型语义理解；要向量检索得显式给本地 `.onnx` 图像塔，没有
  文本塔就不冒充自然语言向量检索
- `faces`：opencv-python 自带级联检测人脸，再按归一化直方图粗聚成人物
  组簇。无标注只给组号、状态 `inferred`，不认人不编姓名；`--export-crops`
  显式给目录才写裁剪图
- `transcribe`：ffmpeg 抽 16k 单声道，交给本机 whisper / whisper-cpp /
  vosk。缺 ffmpeg 或缺后端就标 `skipped` 写清原因，不编一段假文字

框架上守住的：三个新模块顶层无第三方硬导入，可选依赖都放在函数内且
缺了明说哪部分没算；坏文件单条跳过不中断整批；`--save` 只写清单，
`--load` 读清单不重扫。旧断言里把命令数和版本号写死的两处改成动态
绑定，B4 从全文搜字面改成 AST 只看顶层硬依赖，不再误伤可选后端。
新增 `scripts/verify_recognize.py` 60 项，CI 加一步跑它。

## 0.5.1

这轮只修 bug、补框架缺陷，没加新功能。「原件全程只读」从口头约定改成
框架保证：Context 记原件指纹和快照，管线收尾核对，被策略改过就还原并
在结果里写明；失败报告里的 SHA256 固定取原件，不取分卷拼合的替代数据。

复现出来并修掉的：

- MPEG 帧扫描算 ID3v2 syncsafe 长度时第 3 字节写成 `& 7`，高位全丢，
  带大标签的 MP3 起点算错；与 `formats` 里正确写法对齐成 `& 0x7F`
- `_candidate_ext` 只查两张表，wav/avi/jpg/mp3/aac/ts/tar 等大半格式
  没有候选扩展名，**正确文件名被误报成「与真实格式不符」**；补完整表
- `Context.dest` 对自带扩展名的后缀又拼一次原后缀，`broken.zip` 产出
  `broken.fixed.zip.zip`
- 分卷拼合返回 `partial` 被当成成功停链，注释说「交给条目级策略继续」，
  实际后面的 zip-entries / zip-rebuild 永远轮不到；改成写进替代数据并
  返回 failed 让链继续
- 全链 skipped 时终态是 `skipped` 却带着「都没成」的理由、也不写报告；
  统一收敛成 failed 并保证报告落盘
- 早期策略用单数 `note` 塞提示，`format_outcome` 读的是 `notes`，信息静默
  丢失；两处都兼容并合并
- ISO-BMFF 的 atom `size=0`（延伸到文件尾，合法写法）被判成坏块
- `_mpeg_sync` 和 `_aac_adts` 的循环上界没留够读取余量，两三个字节的短
  文件在 Context 构造阶段就抛 IndexError —— 这个异常在管线启动**之前**，
  用户会直接看到 traceback
- 策略若在抛异常前直接写原件，接住异常也拦不住文件被改；补了上述快照
  恢复，并覆盖了「抛异常 + 改原件 + 后续成功」这种复合场景
- `restore_original` 里 `os.utime` 在受限环境抛 OSError，字节已经还原却
  返回 False；时间戳拨不回去只算元数据差异，不再误报
- 结果字段不一致：`mpeg_frames` 判 intact 时不填 frames/start，同一策略
  有的结果有字段有的没有

按修复点复验 → 类似问题（八种后缀、极大 syncsafe、override 污染、
终态产出自洽）→ 修复代码自检 → 复合挖掘 → 每策略喂十种畸形输入的
全局扫描，走完之后才推。

新增 `verify_regression.py` 15 项、`verify_regression2.py` 29 项、
`verify_fuzz.py` 12 项。全套共 386 项。

## 0.5.0

框架改造。之前只打算补 MP3/MP4 两种格式、失败就甩 Python 异常，等于把
处理对象弄死。这轮加了一层统一管线，并把格式面铺开：

- `pipeline.py`：策略注册、异常边界、自动回退、可逆落盘。`run()` 永不抛
  异常，策略炸了记进 `attempts` 换下一条，全挂给 `.failed.json` 报告，
  原件全程只读
- `formats.py`：46 种格式的魔数表，容器、编码、类别分开看，扩展名只作参考
- `repair`：批量入口，一个文件失败不影响下一个；`formats` 列出覆盖面
- 五组策略模块共 25 条策略：音频、视频、压缩包、图片、通用兜底
- 主导入套 `safe_call`，老命令异常也不甩 traceback

修的问题：

- `struct.pack_into` 写在不可变 `bytes` 上的 VBR 头纠错必然 TypeError，
  改成 `bytearray` 并补了越界检查；专项验证确认 Xing 帧数真被重写、
  只改 VBR 头标 `inferred` 不冒充 `repaired`
- `_markers` 遇到 SOS 把剩余字节整段收掉，EOI 不单列，导致所有 JPEG 都被
  误判"补上 EOI"；改成直接看文件尾
- `iso_bmff` 没产出任何结果却返回 `partial`，被当成成功停链，后面的雕刻
  策略永远轮不到；无产出改 `failed`，让回退链继续
- 隔离副本用 `copy2` 搬权限时间戳，受限环境下报 Operation not permitted，
  副本写成了收据却没落盘；改 `copyfile` + 单独 `copystat` 并吞异常
- `scan.run` 没命中的检查器不返回空键，调用方直接下标会 KeyError；补齐
- `_distance` 用了 3.10 才有的 `int.bit_count()`，3.9 会挂；改 `bin().count`
- `zip_rebuild` 按错的签名调 `zipfix.rebuild`，漏传条目表
- `formats.category_of` 只查一张表，大半格式被归到 other

88 项框架验证 + 77 项工具箱 + 原有 28 单测 / 35 矩阵 / 23 边界 /
24 HEIC / 45 旧模块 / 10 闭环，共 330 项。

## 0.4.0

功能面补齐。对照成熟工具做得多的那一批，新增六个独立模块，主导入只改
注册表一行，旧模块一个字没动：

- `scan`：一个命令跑十种扫描（重复、相似图、空文件、空目录、大文件、
  扩展名与真实格式不符、损坏文件、无效符号链接、临时文件、带 GPS 的照片），
  默认只读；`--clean` 移进隔离区并留 `restore.json`
- `index`：建离线 JSON 索引，按路径、扩展名、真实格式、日期范围、大小、
  是否含定位、日期来源多维查询
- `rename`：按拍摄时间批量重命名，默认预演，`--fix-mtime` 拨回修改时间
- `privacy`：真删 JPEG/PNG 里的 EXIF/GPS 字节；`--gps-only` 只摘 GPS 指针
- `restore`：把 `scan --clean` 移走的文件原样放回
- `salvage`：坏包逐条目隔离恢复，CRC/截断/加密单独标注，附 SHA256 报告；
  目录全毁时退到魔数雕刻

这轮挖出来并修掉的：

- 相似图签名只比明暗，纯红和纯蓝都算出全零，两张毫不相干的纯色图被判
  成相似；补了 3x3 颜色网格，同图重压缩仍判相似
- `privacy --gps-only` 重拼 APP1 段时丢掉 TIFF 的 IFD0 偏移字段，生成结构
  损坏的 EXIF；改为保留 `tiff[:ifd0]`
- `_has_gps` 按大端字节找 GPS 指针，小端 EXIF 认不出来；补了小端写法
- `scan --clean` 读 JSON 报告时路径是字符串，直接调用时是 Path，前者会
  抛 AttributeError；统一转成 Path
- 同一个文件同时出现在重复组和相似组时，`--clean` 会移第二次并报
  FileNotFoundError；加了已处理集合
- 压缩数据被截断时旧写法不标 `truncated`；补了独立的截断样本验证

28 个单元测试 + 35 项矩阵 + 23 项边界 + 24 项 HEIC + 45 项旧模块 +
10 项闭环 + 75 项新工具箱，共 240 项。

## 0.3.0

加了个启动脚本 `mendkit` 和 `mods/` 下的独立模块：zipfix、lyrics、tags、media。
新增功能单独建 py，主导入只改注册表一行，旧模块一个字没动。这批模块全部只用标准库，
不在运行时装依赖、不下载 wheel，换芯片也能跑。`media` 的 WAV 重编码是内置的；
其它格式要真编码器，本机有 ffmpeg 才做，并用 ffprobe 核对输出编码。

这轮挖出来并修掉的：

- ZIP 目录只坏一部分时，漏掉那些靠正文才找得到的条目
- MP3 标签声明 latin-1、实际是 GBK 中文，旧写法会把乱码按 UTF-8 写回去
- 歌词时间戳秒越界或纯文本没有时间点时，重建出非法时间戳、文本对不上
- `--bom` 参数没往下传

45 项主验证 + 21 项类似问题与复合挖掘。

## 0.2.0

HEIC 能读 EXIF 了（装 `[exif]` 时自动带上 pillow-heif，没插件就安静走文件名/修改时间兜底，不会中断整批）。

这轮修的：

- CI 在 ubuntu-latest 上装不到 Python 3.9，五次 Actions 全挂
- 干净环境里测试缺 Pillow / toml，pytest 收集阶段就报错
- README 原来写 `pip install photo-tidy`，但包还没上 PyPI
- 发行页是空的，补了 0.1.0 Release 和构建产物

28 个测试，另加 HEIC 交叉垂直验证 24 项。

## 0.1.0

按 EXIF 拍摄时间把照片归进 `年/月` 文件夹。支持预演、复制、严格日期、视频，
重名不覆盖。21 个测试，GitHub Actions 上跑 3 个 Python 版本。

修掉的几个坑：

- 重复整理会不停冒出 `a_1.jpg`、`a_1_1.jpg`
- `--copy` 反复运行会越复制越多
- `2023/08备份` 被当成月份目录

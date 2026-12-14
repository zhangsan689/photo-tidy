# 更新记录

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

谢谢第一个把重复整理问题指出来的朋友。

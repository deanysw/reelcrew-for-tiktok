---
name: clipmind-ingest
description: ClipMind 入库。扫描素材文件夹里的新原片，按内容去重、认回被挪动的文件，按画面变化切成镜头，每个镜头导出成独立文件放进「镜头库/_待打标」，等待打标。用户说「拆条/切镜头/处理新素材/入库」时使用。
---
# ClipMind 入库（扫描 + 拆镜头）

脚本：`<skills 文件夹>/clipmind/scripts/clipmind.py`（先按 clipmind Skill 完成 init）。

## 最省事的用法
`python3 clipmind.py auto`：找新原片 → 拆镜头 → 导出镜头文件并归类，一条命令做完，适合定时跑。结果里 `pending_tag` 不为 0 就接着用 clipmind-tag 打标。

## 分步用法
1. `python3 clipmind.py scan`：列出新视频；被改名或挪到别的子文件夹的视频会按内容自动认回（标签和用量都保留）；内容完全相同的副本跳过。
2. `python3 clipmind.py split --all-new`（或 `split 子目录/文件.mp4` 只拆指定文件）。一次最多 20 个文件，`remaining` 不为 0 就再跑一次。
3. 告诉用户：拆了几个文件、各切出几个镜头、跳过了哪些重复的、哪些出错（原因）。然后交给 clipmind-tag 打标。

## 说明
- 去重看内容（SHA-256），不看文件名。确实要重拆一个重复文件时加 `--force`。
- 单个原片默认不超过 3600 秒（一小时）、最多 400 个镜头，可在 `.clipmind/config.json` 调整。
- 镜头太碎：`--threshold 0.45`；切得太少：`--threshold 0.2`。
- 手机一镜到底的长镜头：超过 `split_max_shot_seconds`（默认 10 秒）的会再切，优先切在画面变化最大的地方，实在没有变化才平均切。设为 0 不限制。
- 超过 4 秒的镜头，预览图是 6 帧（两行，按时间从左到右、从上到下），短镜头 3 帧。
- 拍摄设备和拍摄时间从视频文件自带的信息里读（相机没写就没有）。
- 已打过标的镜头重拆时不会被覆盖。某个文件出错只影响它自己。
- 以点开头的文件夹（如 `.clipmind`）和 ClipMind 自己的「镜头库」文件夹不扫描。
- 不想导出镜头文件（省硬盘）：`.clipmind/config.json` 里 `export_clips` 设为 false，镜头只记在索引里。

---
name: crew-handover
description: 把这套视频流程交给同事，或换一台电脑、换一个 AI 助手继续。用户说“交接、换人、换电脑、历史用量、查这个镜头用过几次”时使用。
---
# 交接和历史用量

## 换人或换电脑
1. 新电脑下载本仓库，运行 `start.py install`。
2. 单独把 `profile/` 文件夹交给对方，放到项目目录里（替换安装时生成的示例），再运行 `start.py check` 体检，通过后 `start.py try` 试跑。它含内部信息，不要走公开渠道。
3. 对方用自己的账号登录飞书、TakeFlow 和素材盘。不要复制登录信息。
4. 列出没做完的：脚本编号、做到哪一步、成片在哪、有没有已经定时但还没公开的。已经定时的不要再排。
5. 对方自己从写稿到公开完整做一条，再正式接手。同一时间只由一个人提交发布。

## 历史用量（可选）
素材以前在别的工具里剪过，可以把旧的使用记录做成一个文件，出片时会自动提醒哪些镜头用得太多。只提醒，不拦。

- 位置：素材盘上 `usage_history_dir/日期/`，里面放 `material_usage.sqlite3` 和 `verification.json`（内容是 `{"file_sha256": "文件的 SHA-256"}`）。
- 表 `uses` 要有四列：`content_sha256`（原片 SHA-256）、`source_start`、`source_end`（秒）、`status`（committed 已用、reserved 预留、released 释放）。
- 查某个镜头，只读：`python3 crew-handover/scripts/history.py --history 文件 --library 素材库 --shot 镜头ID --cap 3`

## 复盘
`scripts/review.py --help`：把同一个时间段的曝光、点击、订单填进去，算点击率等。没有的数据留空，不要估。

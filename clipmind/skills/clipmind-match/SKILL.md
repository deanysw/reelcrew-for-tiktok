---
name: clipmind-match
description: ClipMind 按脚本配镜头。读一段脚本、分镜或口播，逐句从素材库挑候选镜头，标出缺口并生成补拍清单，可直接打包选中的镜头。用户说「给脚本配镜头/按脚本找素材/看看还缺什么镜头」时使用。
---
# ClipMind 按脚本配镜头

脚本：`<skills 文件夹>/clipmind/scripts/clipmind.py`。只分析给定脚本，不改稿。

## 步骤
1. 把脚本拆成句，保留原顺序。每句写出「需要看到的画面」（`need`）：产品、动作、场景、要看到的结果，用标签的语言写（标签是中文就写中文，脚本是英文也一样）。
2. 写成 `lines.json`：`[{"text": "原句", "need": "画面要素", "product": "可选", "usage": "可选 hook/pain/demo/proof/scene/cta"}]`。没时间拆也可以直接给 .txt（一行一句），但效果差一些。
3. `python3 clipmind.py match lines.json --out match.json`。每句给最多 3 个候选，一条视频里同一个镜头不会出现两次。
4. 打开每句第一个候选的 `sheet` 预览图确认。对不上的换下一个候选，或改 `need` 重跑。
5. 交付表格「句序｜原句｜画面要求｜镜头 ID 和原片区间｜是否已目视确认｜缺口」，再附 `shoot_list`（缺什么画面、哪几句要用），作为补拍清单。
6. 用户要素材时：`python3 clipmind.py pack --from-match match.json --out 选材.zip`。

## 原则
- 状态：「有候选」= 标签覆盖了画面要求的大部分；「弱匹配」= 只沾边，必须看图再决定；「缺镜头」= 没有任何候选。
- 宁可列缺口，也不要用不相关的镜头凑。产品特写和功能证明只能实拍补；纯场景、氛围可以考虑 AI 生成。
- 候选不占用次数。真正用进成片后才用 `clipmind.py use` 记账。

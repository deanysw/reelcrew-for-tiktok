# 安装（每台电脑一次，大约 20 分钟）

大部分不用照这页手动做：`python3 start.py setup` 自动装 Node.js 和 lark-cli，`python3 start.py connect takeflow` 带着连 TakeFlow，步骤见 docs/connect.md。这页留给自动装不成时用。
下面的 `publish.py` 指 `python3 <本 Skill 文件夹>/scripts/publish.py`，Windows 把 `python3` 换成 `py`。

1. **Python 3.9+、Node.js 18+**：Mac 先检查 python3 --version；Node.js 到 nodejs.org 下载 LTS 版。
2. **飞书命令行**：`npm install -g @larksuite/cli`，本人按同级 crew-daily/references/feishu.md 完成命名授权和 bind。
3. **TakeFlow 本地连接器**：向 TakeFlow 客服要安装包（文件夹叫 `TakeFlow-MCP`），放到用户主目录，Windows 放 `D:\TakeFlow-MCP`。
   双击里面的「一键安装」，输入你的 TakeFlow 手机号和密码。放在别处就运行 `publish.py config --takeflow <文件夹>`。
   登录每 30 天可能要重来一次：提示 401 或登录失效时，再跑一遍一键安装。
4. **素材盘**（NAS、移动硬盘或本地文件夹）：位置和 `profile/config.json` 的 share_prefix 一样就不用设置。不一样时：
   `publish.py config --share-root "Z:\"`（换成实际位置，指到 share_prefix 对应的那一层）
5. **写上名字**：`publish.py config --name 你的名字`。飞书里会记是谁提交的。
6. `publish.py doctor`，都打勾就能用了。


## 使用时记住
- 固定一个人提交。提交到一半断了，用同一台电脑重跑同一条命令，会接着做，不会重复建任务。结果不明的先到 TakeFlow 后台查，不要重发。
- 提示「存在在途操作或上次异常退出」：确认没有别的窗口在运行，再删掉用户主目录 `.reelcrew-for-tiktok` 里的空文件夹 `video-operation.lock`。同目录其他文件不要删。

# 连接账号：一步一步来

只有选了下面这些工具才要做，没选就跳过。先看自己选了什么：`python3 start.py choose`。

**通用规矩**
- 都在你自己的终端里做，一次连一个：`python3 start.py connect 工具名`。Mac 也可以双击「connect-accounts.command」。
- 密码、密钥、验证码只填在终端或官方网页里，**不要发给 AI**。发错了就去后台作废，重新建一个。
- 报错或看不懂，截图发给 AI（先确认图里没有密钥）。

|工具|要准备什么|大约多久|要花钱吗|
|---|---|---|---|
|飞书|飞书账号（个人免费版也行），对表格有「可编辑」权限，自己建的表就有|10 分钟，用公司飞书可能要等审批|不用|
|Notion|Notion 账号，而且是工作区所有者|5 分钟|不用|
|ElevenLabs|ElevenLabs 账号|5 分钟|商用要付费套餐，免费版不能商用|
|TakeFlow|TakeFlow 账号和坐席|10 分钟|按 TakeFlow 的收费|

## Notion
运行 `python3 start.py connect notion`，照着提示做：
1. 打开 [Notion 的连接页面](https://app.notion.com/developers/connections)，点 **New connection**，起个名字，Authentication method 选 **API token**，点 **Create connection**。
2. 在 **Configuration** 里确认读取、更新、插入内容都勾上，复制 **API token**，粘贴到终端。粘贴时不会显示，正常。
3. 在 Notion 新建一个空数据库：新页面里输入 `/database`，选 Database - Full page。已经有表也可以直接用。
4. 打开这个数据库，右上角 **•••** → **Connections** → **Add connection**，选刚才建的那个。**这一步最容易漏**，漏了会提示找不到数据库。
5. 把数据库页面的网址粘贴到终端。看到「✓ 数据库能读」就成了。

回到 AI 那里说「Notion 连好了」。它会检查列够不够，缺的列你同意后自动建。

## 飞书
运行 `python3 start.py connect feishu`。lark-cli（飞书官方的命令行）没装会先自动装。
1. 第一次会给一个网址，在浏览器里打开，照着建一个只给自己用的应用。用公司飞书的，可能要等审批；不想等，可以换自己的飞书号，或先用本机记录表。
2. 登录并点同意。问要不要能写表：只看任务输入 `n`；要登记和排期，输入 `y`（表格是别人的，要先得到对方同意）。
3. 核对显示的姓名。是你本人就输入 `y`，再按回车；输错了会让你重输。

回到 AI 那里说「飞书连好了」，把多维表格的网址发给它。更多报错见 [crew-daily/references/feishu.md](../crew-daily/references/feishu.md)。

## ElevenLabs
没有特别要求，先用免费的 Kokoro 就行，以后随时能换。
1. 到 [elevenlabs.io](https://elevenlabs.io) 注册登录。发带货视频是商用，要用付费套餐。
2. 打开 [API Keys 页面](https://elevenlabs.io/app/settings/api-keys)，新建一个。权限打开 Text to Speech、Voices（读取）、User（读取，用来查余额）。建议设一个额度上限。
3. key 只显示一次，复制好，运行 `python3 start.py connect elevenlabs` 粘贴进去。

回到 AI 那里说「ElevenLabs 连好了」，让它列声音给你挑。每次配音前它会先说要花多少字数。

## TakeFlow
没有 TakeFlow 账号就选「自己手动发」，不影响别的步骤。
1. 向 TakeFlow 客服要「本地连接器」安装包，解压后的文件夹叫 `TakeFlow-MCP`。这个网上下载不到，AI 也不能替你要。
2. 放到你的用户文件夹，Windows 放 `D:\TakeFlow-MCP`。
3. 双击里面的「一键安装」，输入 TakeFlow 手机号和密码。大约 30 天要重来一次。
4. 运行 `python3 start.py connect takeflow`，看到「✓ 连上了」就成了。

回到 AI 那里说「TakeFlow 连好了」，它会对一遍坐席和账号。

# 飞书｜本人授权

最省事的办法：本人在终端运行 `python3 start.py connect feishu`，它会把下面 1 到 3 步连着做完。想自己一步步来，或者报错了，再看下面。

每个人用自己的飞书号登录，不要复制别人电脑上的登录，也不要借别人的密钥。

用自己的飞书号，自己建一个应用就行（公司已经有批准好的应用，就用现成的）。配置名叫 reelcrew-for-tiktok：

    lark-cli config init --new --name reelcrew-for-tiktok

自己新建的表格，自己就有编辑权限。用别人的表格，要对方给你的飞书号加「可编辑」。公司飞书要审批、又不想等的，先用本机记录表：`python3 start.py choose table=local`。不要把密码、密钥、验证码发给 AI。配置名想换，改 `profile/config.json` 的 lark_profile。

1. 在本人终端申请读取权限，核对企业和授权页。

    lark-cli --profile reelcrew-for-tiktok auth login --scope "base:field:read base:table:read base:record:read"

2. 在 crew-publish/scripts 目录运行以下命令，核对本人姓名与企业。只在配置中记录本机身份摘要和署名，飞书凭据由 CLI 管理。共享电脑请用不同系统用户。

    python3 publish.py bind
    python3 publish.py doctor

3. 要登记和排期，再加写入权限：

    lark-cli --profile reelcrew-for-tiktok auth login --scope "base:record:create base:record:update"

   表是空白的、缺列或叫法不同，先看 `python3 start.py table` 的预览。要让它建列，再加建列权限，然后运行 `python3 start.py table --write`：

    lark-cli --profile reelcrew-for-tiktok auth login --scope "base:field:create"

4. 登录失效时重走本人授权，换人重新绑定。飞书发布状态改为已发布可能触发群卡片。写入超时先查原行，不重建。

## 报错怎么看
|看到|怎么办|
|---|---|
|专用飞书身份未配置|还没建好 reelcrew-for-tiktok 配置，或本人没登录。运行 `python3 start.py connect feishu`|
|未绑定或飞书身份已变更|本人在终端重跑 `python3 publish.py bind`|
|应用待审批、不可用|公司飞书要等审批。不想等：换自己的飞书号，或先用本机记录表|
|缺少 scope，并点名 `base:…`|读权限重跑第 1 步，写权限重跑第 3 步|
|飞书还不满足|运行 `python3 start.py table` 看差什么。这次什么都没写|
|登录正常但读不到表|表格是别人的，要对方加「可编辑」。加不了就自己新建一张空表，把网址发给 AI|
|总表正在被频繁增删|过几分钟再运行|
|登录过期|约 7 天没用会过期，重跑第 1、3 步|

读表时会临时写一份到系统临时目录，读完即删。排期文件、本机回执和客户端输出仍可能含内部信息，不要外传。

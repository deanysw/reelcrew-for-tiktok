# 最简单的配置：一个账号、一个产品

适合没有飞书、没有 TakeFlow，记录表放在本机、到点自己手动发的人。只要知道三样：TikTok 账号、产品名、卖点和不能说的。

不用自己改文件：把这三样告诉 AI，让它照下面填。

下面以账号 `@my_lamp_shop`、产品「白色折叠台灯」为例。把 `profile/config.json` 里这几项整段换成这样，别的不动：

```json
"seats": {
  "1": {"handle": "my_lamp_shop", "products": ["lamp"]}
},
"never_seats": {},
"products": {
  "lamp": {"name": "白色折叠台灯", "tags": "#DeskLamp", "ad_tag": "#DeskLamp"}
},
"product_rules": [
  {"name": "白色折叠台灯", "product": "lamp"}
]
```

再把 `season` 和 `ads` 两项，连同上面的 `_season`、`_ads` 说明一起删掉，用到时再加。

- `1` 是账号的编号。自己手动发时没有别的意思，有第二个账号就写 `2`。
- `never_seats` 是绝对不发的账号，没有就留空。
- `lamp` 是产品代号，自己起，用英文小写。登记成片时写 `--product lamp`。
- `tags` 会接在发布文案后面。

`profile/products.md` 里的示例产品也换成自己的，写清卖点、必须拍到的画面和不能说的。填好后运行 `python3 -I -B start.py check`。

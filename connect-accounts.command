#!/bin/bash
cd "$(dirname "$0")" || exit 1
echo "要连接哪个？输入 feishu、notion、elevenlabs 或 takeflow："
read -r name
python3 -I -B start.py connect "$name"
echo; read -r -p "按回车关闭窗口"

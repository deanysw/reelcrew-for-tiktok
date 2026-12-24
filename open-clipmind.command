#!/bin/bash
cd "$(dirname "$0")" || exit 1
python3 -I -B clipmind_web.py

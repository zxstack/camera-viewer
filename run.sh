#!/usr/bin/env bash
# تشغيل التطبيق بخطوة واحدة: يُنشئ البيئة الافتراضية ويثبّت الحزم عند أول تشغيل
set -e
cd "$(dirname "$0")"

if [ ! -d .venv ]; then
    echo "جارٍ إنشاء البيئة الافتراضية وتثبيت الحزم (مرة واحدة فقط)..."
    python3 -m venv .venv
    .venv/bin/pip install --upgrade pip
    .venv/bin/pip install -r requirements.txt
fi

exec .venv/bin/python main.py

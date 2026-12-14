#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
اختبارات بسيطة لمنطق منطقة العرض (Viewport): تحريك، تقريب/إبعاد، قص.
تشغيل: python3 test_viewport.py (لا تحتاج كاميرا ولا شاشة)
"""
import sys
import numpy as np

from main import Viewport


def almost(a, b, tol=1e-6):
    return abs(a - b) < tol


def test_pan_clamps_to_frame():
    """التحريك لا يجب أن يخرج منطقة القص عن حدود الإطار."""
    vp = Viewport()
    for _ in range(100):
        vp.pan(0.05, 0.05)   # محاولة الإزاحة للخارج كثيرًا
    assert vp.x <= 1.0 - vp.w + 1e-9, "خرج القص عن الحافة اليمنى"
    assert vp.y <= 1.0 - vp.h + 1e-9, "خرج القص عن الحافة السفلية"
    for _ in range(200):
        vp.pan(-0.05, -0.05)
    assert vp.x >= -1e-9 and vp.y >= -1e-9, "خرج القص عن الحافة اليسرى/العليا"
    print("✓ الاختبار 1: التحريك محصور داخل الإطار")


def test_zoom_limits():
    """التقريب/الإبعاد محصور بين أدنى وأقصى مستوى."""
    vp = Viewport()
    for _ in range(500):
        vp.zoom(Viewport.ZOOM_FACTOR)
    assert almost(vp.w, Viewport.MIN_ZOOM) and almost(vp.h, Viewport.MIN_ZOOM)
    for _ in range(1000):
        vp.zoom(1 / Viewport.ZOOM_FACTOR)
    assert almost(vp.w, 1.0) and almost(vp.h, 1.0)
    print("✓ الاختبار 2: التقريب محصور بين 5% و100%")


def test_crop_shape():
    """القص يعيد منطقة بنفس النسب، ويعمل حتى عند أقصى تقريب."""
    frame = np.zeros((720, 1280, 3), dtype=np.uint8)  # إطار 16:9 افتراضي
    vp = Viewport()
    out = vp.crop(frame)
    assert out.shape == frame.shape, "القص الكامل يجب أن يعيد الإطار كما هو"

    vp.zoom(Viewport.ZOOM_FACTOR)   # قرّب مرة واحدة
    vp.pan(0.01, 0.01)
    out = vp.crop(frame)
    fh, fw = frame.shape[:2]
    expected_w = round(vp.w * fw)
    expected_h = round(vp.h * fh)
    assert out.shape[1] == expected_w and out.shape[0] == expected_h, "أبعاد القص غير صحيحة"
    print("✓ الاختبار 3: القص يعمل مع التقريب والتحريك")


def test_zoom_keeps_center():
    """التقريب يتم حول المركز: بعد التقريب يبقى مركز المشهد في منتصف منطقة العرض."""
    vp = Viewport()
    cx0, cy0 = vp.x + vp.w / 2, vp.y + vp.h / 2
    vp.zoom(2.0)   # قرّب بمقدار الضعف
    cx1, cy1 = vp.x + vp.w / 2, vp.y + vp.h / 2
    assert almost(cx0, cx1) and almost(cy0, cy1), "تغيّر المركز أثناء التقريب"
    print("✓ الاختبار 4: التقريب حول المركز")


if __name__ == "__main__":
    test_pan_clamps_to_frame()
    test_zoom_limits()
    test_crop_shape()
    test_zoom_keeps_center()
    print("\nكل الاختبارات نجحت ✅")
    sys.exit(0)

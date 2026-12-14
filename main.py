#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
تطبيق عرض كاميرا المراقبة — كاميرا شبكة عبر بث RTSP.

نمط التشغيل:
    python main.py

التحكم:
    الأسهم ← ↑ → ↓      : تحريك المشهد (مع Shift: تحريك أسرع)
    + / -               : تقريب / إبعاد
    مسافة               : إعادة ضبط العرض
    سحب بالزر الأيسر    : تحريك المشهد بالماوس (مثل الخريطة)
    عجلة الماوس          : تقريب / إبعاد حول موضع الماوس
    الزر الأيمن          : إعادة ضبط العرض

المتطلبات: opencv-python-headless وnumpy وpillow (انظر requirements.txt)
"""

import json
import os
import queue
import sys
import threading
import time
import tkinter as tk
from tkinter import messagebox

import cv2
import numpy as np
from PIL import Image, ImageTk
from arabic_reshaper import reshape
from bidi.algorithm import get_display


def ar(text):
    """يصلح عرض النص العربي في Tkinter: Tkinter لا يطبّق تشكيل الحروف ولا ترتيب RTL،
    فتظهر الحروف منفصلة ومقلوبة. هذه الدالة تعيد الحروف متصلة ومرتبة يمينًا لليسار.
    لا تُستخدم على حقل إدخال العنوان (rtsp://...) لأن نصه لاتيني."""
    try:
        return get_display(reshape(text))
    except Exception:
        return text

# --- مسار مجلد التطبيق وملف الإعدادات ---
APP_DIR = os.path.dirname(os.path.abspath(__file__))
CONFIG_FILE = os.path.join(APP_DIR, "config.json")

# تفضيل نقل RTSP عبر TCP: أكثر استقرارًا مع كاميرات المراقبة عبر الشبكة
# (يتجنب ما يسببه UDP من تقطع الإطارات على الشبكة المحلية)
# ملاحظة: "timeout" = مدة الصمت القصوى قبل رفض الاتصال (بالمايكروثانية = 20 ثانية).
# بعض كاميرات المراقبة تحتاج وقتًا أطول من المعتاد قبل أول إطار حقيقي،
# لذا جعلنا المهلة طويلة حتى لا يظن التطبيق أن الكاميرا غير موجودة.
os.environ.setdefault(
    "OPENCV_FFMPEG_CAPTURE_OPTIONS",
    "rtsp_transport;tcp|timeout;20000000",
)

# ---------------------------------------------------------------------------
# قراءة الإعدادات وحفظها (عنوان الكاميرا)
# ---------------------------------------------------------------------------

def load_config():
    """يقرأ عنوان الكاميرا المستخدم آخر مرة من ملف الإعدادات (إن وُجد)."""
    try:
        with open(CONFIG_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    except (OSError, json.JSONDecodeError):
        return {}


def save_config(data):
    """يحفظ الإعدادات. انتبه: هذا الملف قد يحوي كلمة مرور الكاميرا، فلا تشاركه."""
    try:
        with open(CONFIG_FILE, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
    except OSError:
        pass  # فشل الحفظ غير حرج؛ نتجاهله


# ---------------------------------------------------------------------------
# منطق العرض: قصّ الصورة (pan) والتقريب (zoom)
# ---------------------------------------------------------------------------

class Viewport:
    """
    يدير منطقة العرض داخل الإطار: الإزاحة والتقريب بنِسَب مئوية (0..1)
    حتى لا تتأثر الحسابات بتغير دقة الكاميرا أو حجم النافذة.
    """

    MIN_ZOOM = 0.05    # أقل مستوى تقريب (أقل منطقة عرض = 5% من الإطار)
    MAX_ZOOM = 1.0     # أكثر مستوى تقريب (كامل الإطار)
    PAN_STEP = 0.02    # خطوة التحريك بالأسهم (2% من عرض الإطار)
    PAN_STEP_FAST = 0.06  # خطوة التحريك مع Shift
    ZOOM_FACTOR = 1.1   # معامل التقريب لكل ضغطة + أو -

    def __init__(self):
        self.reset()

    def reset(self):
        """إعادة الضبط: منطقة العرض = كامل الإطار."""
        self.x = 0.0  # حافة القص اليسرى
        self.y = 0.0  # حافة القص العليا
        self.w = 1.0  # عرض منطقة القص
        self.h = 1.0  # ارتفاع منطقة القص

    def pan(self, dx, dy):
        """تحريك المشهدdx/dy بنِسَب، مع ضمان بقاء منطقة القص داخل الإطار."""
        self.x = min(max(self.x + dx, 0.0), 1.0 - self.w)
        self.y = min(max(self.y + dy, 0.0), 1.0 - self.h)

    def zoom(self, factor):
        """تقريب (factor>1) أو إبعاد (factor<1) حول مركز منطقة العرض."""
        cx = self.x + self.w / 2.0  # مركز أفقي
        cy = self.y + self.h / 2.0  # مركز رأسي
        # تصغير/تكبير منطقة القص مع حصرها بين أدنى وأقصى مستوى تقريب
        new_w = min(max(self.w / factor, self.MIN_ZOOM), self.MAX_ZOOM)
        new_h = min(max(self.h / factor, self.MIN_ZOOM), self.MAX_ZOOM)
        self.w, self.h = new_w, new_h
        # إعادة التمركز حول نفس المركز مع الحصر داخل حدود الإطار
        self.x = min(max(cx - self.w / 2.0, 0.0), 1.0 - self.w)
        self.y = min(max(cy - self.h / 2.0, 0.0), 1.0 - self.h)

    def zoom_at(self, factor, fx, fy):
        """
        تقريب/إبعاد حول نقطة محددة بالنِسَب (fx, fy) من كامل إطار الكاميرا.
        تُستخدم مع الماوس: عند تحريك العجلة يبقى ما تحت مؤشر الماوس ثابتًا
        بينما يتغير بقية المشهد — وهذا أسهل بكثير على المستخدم من التقريب حول المركز.
        """
        new_w = min(max(self.w / factor, self.MIN_ZOOM), self.MAX_ZOOM)
        new_h = min(max(self.h / factor, self.MIN_ZOOM), self.MAX_ZOOM)
        # نحافظ على موضع النقطة تحت الماوس: المسافة بين النقطتين تتغير بنفس نسبة التقريب
        self.x = min(max(fx - (fx - self.x) * (new_w / self.w), 0.0), 1.0 - new_w)
        self.y = min(max(fy - (fy - self.y) * (new_h / self.h), 0.0), 1.0 - new_h)
        self.w, self.h = new_w, new_h

    def crop(self, frame):
        """يقصّ منطقة العرض الحالية من إطار معيّن ويعيدها كمصفوفة NumPy."""
        fh, fw = frame.shape[:2]
        x0 = int(round(self.x * fw))
        y0 = int(round(self.y * fh))
        x1 = min(fw, x0 + max(1, int(round(self.w * fw))))
        y1 = min(fh, y0 + max(1, int(round(self.h * fh))))
        return frame[y0:y1, x0:x1]


# ---------------------------------------------------------------------------
# خيط الاتصال بالكاميرا (خلفية)
# ---------------------------------------------------------------------------

class StreamThread(threading.Thread):
    """
    خيط خلفي يفتح بث RTSP ويقرأ الإطارات باستمرار.
    لماذا خيط منفصل؟ لأن قراءة RTSP عملية "حاجبة" (توقف التنفيذ حتى تصل البيانات)،
    ولو جرت على الخيط الرئيسي لتجمّدت النافذة كاملة.
   إضافةً لذلك، يخزن آخر إطار فقط حتى لا تتراكم الإطارات ويحدث تأخير.
    """

    OPEN_TIMEOUT_MS = 4000   # مهلة فتح الاتصال: 4 ثوانٍ (تمنع التجمد إذا كان العنوان خاطئًا)
    READ_TIMEOUT_MS = 4000   # مهلة قراءة الإطار: 4 ثوانٍ

    def __init__(self, url):
        super().__init__(daemon=True)
        self.url = url
        self.latest_frame = None         # آخر إطار صالح (محمي بقفل)
        self.lock = threading.Lock()
        self.running = True
        self.messages = queue.Queue()    # رسائل/أخطاء تُرسل إلى واجهة المستخدم

    def stop(self):
        """إيقاف الخيط عند إغلاق التطبيق."""
        self.running = False

    def run(self):
        fails = 0
        while self.running:
            cap = None
            try:
                cap = cv2.VideoCapture(self.url, cv2.CAP_FFMPEG)
                cap.set(cv2.CAP_PROP_OPEN_TIMEOUT_MSEC, self.OPEN_TIMEOUT_MS)
                cap.set(cv2.CAP_PROP_READ_TIMEOUT_MSEC, self.READ_TIMEOUT_MS)
                if not cap.isOpened():
                    raise ConnectionError("تعذر فتح البث")
                fails = 0
                self.messages.put(("info", "✓ تم الاتصال — البث يعمل"))
                while self.running:
                    ok, frame = cap.read()
                    if not ok or frame is None:
                        raise ConnectionError("انقطع البث")
                    with self.lock:
                        self.latest_frame = frame.copy()
                    time.sleep(0.005)  # راحة صغيرة حتى لا يستهلك الخيط المعالج بلا فائدة
            except Exception:
                fails += 1
                # أول فشل فقط يُظهر رسالة للمستخدم؛ الأخطاء المتكررة تُطبع في الشريط فقط
                if fails == 1:
                    self.messages.put((
                        "error",
                        "تعذر الاتصال بالكاميرا.\n\n"
                        "تأكد من:\n"
                        "• صحة عنوان البث (rtsp://...)\n"
                        "• صحة اسم المستخدم وكلمة المرور\n"
                        "• أن الكاميرا تعمل وأنك على نفس الشبكة المحلية\n\n"
                        "سيعيد التطبيق المحاولة تلقائيًا كل ثوانٍ."
                    ))
                else:
                    self.messages.put(("info", "… ما زال يحاول الاتصال بالكاميرا…"))
                # انتظار قبل إعادة المحاولة: أطول كلما تكررت الفشل (تخفيف الـ backoff)
                time.sleep(min(2 * fails, 10))
            finally:
                if cap is not None:
                    try:
                        cap.release()
                    except Exception:
                        pass

    def get_frame(self):
        """إعادة آخر إطار تم استقباله (أو None إن لم يصل شيء بعد)."""
        with self.lock:
            return None if self.latest_frame is None else self.latest_frame.copy()


# ---------------------------------------------------------------------------
# واجهة المستخدم
# ---------------------------------------------------------------------------

class App(tk.Tk):
    """النافذة الرئيسية: شريط عنوان + منطقة الفيديو + شريط مساعدة."""

    BG_DARK = "#1e1e1e"    # خلفية النافذة (داكنة لرياحة العين)
    BG_VIDEO = "#000000"   # خلفية منطقة الفيديو

    def __init__(self):
        super().__init__()
        self.title(ar("عارض كاميرا المراقبة"))
        self.configure(bg=self.BG_DARK)
        self.geometry("960x640")
        self.minsize(480, 320)

        self.viewport = Viewport()
        self.thread = None
        self.photo = None            # مرجع صورة PIL (يجب إبقاءه حيًا وإلا اختفت الصورة)
        self._last_msg_shown = 0.0   # توقيت آخر رسالة خطأ معروضة (لتكرار الرسائل)

        self._build_ui()
        self._bind_keys()

        # محاولة اتصال تلقائي بعنوان الحفظ السابق (إن وُجد)
        saved = load_config().get("url", "")
        if saved:
            self.url_var.set(saved)
            self.after(300, self.connect)

        self.protocol("WM_DELETE_WINDOW", self.on_close)
        self.after(30, self._poll)   # بدء حلقة التحديث

    # ---- بناء عناصر الواجهة ----
    def _build_ui(self):
        # شريط علوي: حقل العنوان + زر الاتصال + حالة
        bar = tk.Frame(self, bg=self.BG_DARK, padx=8, pady=6)
        bar.pack(side=tk.TOP, fill=tk.X)

        tk.Label(bar, text=ar("عنوان البث (rtsp://):"), bg=self.BG_DARK, fg="white").pack(side=tk.RIGHT)
        self.url_var = tk.StringVar()
        self.url_entry = tk.Entry(bar, textvariable=self.url_var, font=("DejaVu Sans Mono", 11))  # خط لينكس (Consolas غير متوفر)
        self.url_entry.pack(side=tk.RIGHT, fill=tk.X, expand=True, padx=6)
        self.url_entry.bind("<Return>", lambda e: self.connect())

        self.connect_btn = tk.Button(bar, text=ar("اتصال"), command=self.connect,
                                     bg="#2d7d46", fg="white", padx=14)
        self.connect_btn.pack(side=tk.RIGHT, padx=4)

        # شريط الحالة أسفل النافذة
        self.status_var = tk.StringVar(value=ar("— بانتظار الاتصال —"))
        tk.Label(self, textvariable=self.status_var, bg=self.BG_DARK,
                 fg="#9cdcfe", anchor="e", padx=10, pady=4).pack(side=tk.BOTTOM, fill=tk.X)

        # شريط المساعدة (اختصارات لوحة المفاتيح والماوس)
        tk.Label(self, text=ar("سحب: تحريك | عجلة الماوس: تقريب | زر أيمن: إعادة ضبط | الأسهم: تحريك | Esc: إغلاق"),
                 bg=self.BG_DARK, fg="#888888", pady=4).pack(side=tk.BOTTOM, fill=tk.X)

        # منطقة الفيديو (تملأ المساحة المتبقية، وقابلة للتمديد)
        # خط مناسب للينكس (Segoe UI خط ويندوز غير متوفر على لينكس)
        self.video = tk.Label(self, bg=self.BG_VIDEO, text=ar("لم يتم الاتصال بعد"),
                              fg="#666666", font=("DejaVu Sans", 14))
        self.video.pack(side=tk.TOP, fill=tk.BOTH, expand=True)
        self.video.bind("<Configure>", lambda e: self._redraw())  # إعادة الرسم عند تغيير الحجم
        self._bind_mouse()

    def _bind_mouse(self):
        """ربط أحداث الماوس: سحب للتحريك، عجلة للتقريب، زر أيمن لإعادة الضبط."""
        self.video.bind("<MouseWheel>", self._on_wheel)          # عجلة الماوس (التقريب)
        self.video.bind("<ButtonPress-1>", self._on_mouse_down)  # بدء السحب
        self.video.bind("<B1-Motion>", self._on_mouse_move)      # أثناء السحب
        self.video.bind("<ButtonRelease-1>", self._on_mouse_release)  # انتهاء السحب
        self.video.bind("<ButtonPress-3>", self._on_right_click)  # الزر الأيمن = إعادة ضبط

    def _bind_keys(self):
        """ربط مفاتيح لوحة المفاتيح بأوامر العرض."""
        self.bind("<Left>", lambda e: self._pan_keys(-1, 0, e))
        self.bind("<Right>", lambda e: self._pan_keys(1, 0, e))
        self.bind("<Up>", lambda e: self._pan_keys(0, -1, e))
        self.bind("<Down>", lambda e: self._pan_keys(0, 1, e))
        self.bind("<plus>", lambda e: self._zoom_keys(1))
        self.bind("<minus>", lambda e: self._zoom_keys(-1))
        self.bind("<space>", lambda e: self._reset_view())
        self.bind("<Escape>", lambda e: self.on_close())

    # ---- أوامر لوحة المفاتيح ----
    def _pan_keys(self, dx, dy, event):
        # لا نريد تحريك المشهد أثناء كتابة العنوان في حقل النص
        if self.focus_get() is self.url_entry:
            return
        fast = (event.state & 1) != 0   # زر Shift مضغوط؟
        step = Viewport.PAN_STEP_FAST if fast else Viewport.PAN_STEP
        self.viewport.pan(dx * step, dy * step)

    def _zoom_keys(self, direction):
        self.viewport.zoom(Viewport.ZOOM_FACTOR if direction > 0 else 1 / Viewport.ZOOM_FACTOR)

    def _reset_view(self):
        self.viewport.reset()

    # ---- أوامر الماوس ----
    WHEEL_ZOOM_FACTOR = 1.2  # معامل التقريب لكل خطوة عجلة الماوس

    def _frame_metrics(self):
        """
        يُرجع (scale, offx, offy, cw, ch): أبعاد المعروض على الشاشة
        — نفس الحساب في _draw_frame، لكن هنا نحتاجه لتحويل إحداثيات الماوس
        (بكسل على الشاشة) إلى إحداثيات داخل إطار الكاميرا (نِسَب).
        """
        if self.thread is None:
            return None
        frame = self.thread.get_frame()
        if frame is None:
            return None
        fh, fw = frame.shape[:2]
        cropped = self.viewport.crop(frame)
        ch, cw = cropped.shape[:2]
        lw = max(self.video.winfo_width(), 1)
        lh = max(self.video.winfo_height(), 1)
        scale = min(lw / cw, lh / ch)
        # حشود سوداء (letterbox): النافذة قد لا تكون بنفس نسبة أبعاد الصورة المقصوصة
        offx = (lw - cw * scale) / 2
        offy = (lh - ch * scale) / 2
        return scale, offx, offy, cw, ch, fw, fh

    def _on_wheel(self, event):
        """عجلة الماوس للأعلى = تقريب، للأسفل = إبعاد — حول موضع الماوس."""
        if not event.delta:
            return
        factor = self.WHEEL_ZOOM_FACTOR if event.delta > 0 else 1 / self.WHEEL_ZOOM_FACTOR
        m = self._frame_metrics()
        if m is None:
            # لا بث بعد: نقرّب حول المركز كما يفعل زر (+)
            self.viewport.zoom(factor)
            return
        scale, offx, offy, cw, ch, fw, fh = m
        # تحويل موضع الماوس (بكسل) إلى نقطة على كامل إطار الكاميرا (نِسَب 0..1)
        fx = self.viewport.x + max(0.0, event.x - offx) / scale / fw
        fy = self.viewport.y + max(0.0, event.y - offy) / scale / fh
        self.viewport.zoom_at(factor, min(max(fx, 0.0), 1.0), min(max(fy, 0.0), 1.0))

    def _on_mouse_down(self, event):
        """تخزين موضع بداية السحب."""
        self._drag_last = (event.x, event.y)

    def _on_mouse_move(self, event):
        """أثناء السحب: تحريك المشهد في اتجاه السحب (كأنك تسحب صورة بيدك)."""
        if not hasattr(self, "_drag_last") or self._drag_last is None:
            return
        lx, ly = self._drag_last
        self._drag_last = (event.x, event.y)
        m = self._frame_metrics()
        if m is None:
            return
        scale, offx, offy, cw, ch, fw, fh = m
        # تحويل حركة الماوس بالبكسل إلى نِسَب من إطار الكاميرا (المسار عكس اتجاه السحب)
        dx = -(event.x - lx) / (cw * scale)
        dy = -(event.y - ly) / (ch * scale)
        self.viewport.pan(dx, dy)

    def _on_mouse_release(self, event):
        """تصفير موضع السحب عند إفلات الزر."""
        self._drag_last = None

    def _on_right_click(self, event):
        """الزر الأيمن: إعادة ضبط العرض (نفس مفتاح المسافة)."""
        self.viewport.reset()

    # ---- الاتصال بالكاميرا ----
    def connect(self):
        url = self.url_var.get().strip()
        if not url:
            messagebox.showwarning(ar("عنوان ناقص"), ar("أدخل عنوان الكاميرا أولًا\nمثال: rtsp://admin:PASSWORD@192.168.1.100:554/"))
            return
        if not url.lower().startswith("rtsp://") and not url.lower().startswith("http"):
            messagebox.showwarning(ar("عنوان غير صحيح"),
                                   ar("العنوان يجب أن يبدأ بـ rtsp://\n"
                                   "(أو رابط http مباشر مثل http://IP:8080/video)\n\n"
                                   "أمثلة شائعة لكاميرات مراقبة:\n"
                                   "• Hikvision: rtsp://admin:PASS@IP:554/Streaming/Channels/101\n"
                                   "• Dahua: rtsp://admin:PASS@IP:554/cam/realmonitor?channel=1&subtype=0"))
            return
        save_config({"url": url})   # نحفظ العنوان للاتصال التلقائي في المرة القادمة
        self._start_thread(url)

    def _start_thread(self, url):
        # إيقاف أي خيط قديم قبل بدء جديد
        if self.thread is not None:
            self.thread.stop()
            self.thread = None
        self.status_var.set(ar("… جارٍ الاتصال بالكاميرا …"))
        self.thread = StreamThread(url)
        self.thread.start()

    # ---- حلقة التحديث: تقرأ الرسائل والإطارات وتعرضها ----
    def _poll(self):
        if self.thread is not None:
            try:
                kind, text = self.thread.messages.get_nowait()
            except queue.Empty:
                pass
            else:
                self.status_var.set(ar(text))
                if kind == "error":
                    # نكرر رسالة الخطأ كل 15 ثانية على الأكثر حتى لا تزعج المستخدم
                    now = time.time()
                    if now - self._last_msg_shown > 15:
                        self._last_msg_shown = now
                        messagebox.showerror(ar("مشكلة في الكاميرا"), ar(text))
            frame = self.thread.get_frame()
            if frame is not None:
                self.video.configure(text="")
                self._draw_frame(frame)
        self.after(30, self._poll)  # ~33 إطارًا في الثانية

    # ---- إعادة رسم آخر إطار (عند تغيّر حجم النافذة) ----
    def _redraw(self):
        """يُرسم آخر إطار متاح من البث؛ يُستدعى تلقائيًا عند تغيير حجم النافذة."""
        if self.thread is not None:
            frame = self.thread.get_frame()
            if frame is not None:
                self._draw_frame(frame)

    # ---- تحويل الإطار إلى صورة معروضة مع تطبيق pan/zoom ----
    def _draw_frame(self, frame):
        cropped = self.viewport.crop(frame)
        # حجم منطقة العرض الحالية على الشاشة
        lw = max(self.video.winfo_width(), 10)
        lh = max(self.video.winfo_height(), 10)
        ch, cw = cropped.shape[:2]
        # نحجم الصورة للحفاظ على النسبة (مع حشود سوداء عند الحاجة)
        scale = min(lw / cw, lh / ch)
        new_w = max(1, int(cw * scale))
        new_h = max(1, int(ch * scale))
        rgb = cv2.cvtColor(cropped, cv2.COLOR_BGR2RGB)
        img = Image.fromarray(rgb).resize((new_w, new_h), Image.BILINEAR)
        self.photo = ImageTk.PhotoImage(img)  # نحفظ مرجعًا دائمًا وإلا جُمعت الصورة واختفت
        self.video.configure(image=self.photo)

    # ---- إغلاق التطبيق ----
    def on_close(self):
        if self.thread is not None:
            self.thread.stop()
        self.destroy()


def main():
    app = App()
    app.mainloop()


if __name__ == "__main__":
    main()

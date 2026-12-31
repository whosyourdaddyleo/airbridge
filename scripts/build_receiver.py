# -*- coding: utf-8 -*-
"""把 receiver/template.html + receiver/app.js + vendor/jsQR.js 合并为单文件 dist/receiver.html。

纯标准库，可在任意机器上重复执行：
    python scripts/build_receiver.py
"""
import io
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TEMPLATE = os.path.join(ROOT, "receiver", "template.html")
APP = os.path.join(ROOT, "receiver", "app.js")
JSQR = os.path.join(ROOT, "vendor", "jsQR.js")
OUT = os.path.join(ROOT, "dist", "receiver.html")


def read(path):
    with io.open(path, "r", encoding="utf-8") as f:
        return f.read()


def safe_inline(js):
    # 内联脚本里不能出现 </script 结束标记
    return js.replace("</script", "<\\/script")


def main():
    tpl = read(TEMPLATE)
    app = read(APP)
    jsqr = read(JSQR)
    if "/*__INLINE_JSQR__*/" not in tpl or "/*__INLINE_APP__*/" not in tpl:
        raise SystemExit("template.html 缺少内联占位符")
    html = tpl.replace("/*__INLINE_JSQR__*/", "%%JSQR%%")
    html = html.replace("/*__INLINE_APP__*/", "%%APP%%")
    # 用 str.replace 的字符串替换会解释反斜杠转义，这里改成分段拼接更稳妥
    parts = html.split("%%JSQR%%")
    if len(parts) != 2:
        raise SystemExit("占位符替换异常")
    head, tail = parts
    parts2 = tail.split("%%APP%%")
    if len(parts2) != 2:
        raise SystemExit("占位符替换异常")
    mid, end = parts2
    html = head + safe_inline(jsqr) + mid + safe_inline(app) + end
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with io.open(OUT, "w", encoding="utf-8", newline="\n") as f:
        f.write(html)
    size = os.path.getsize(OUT)
    print("built %s  (%.1f KB)" % (OUT, size / 1024.0))


if __name__ == "__main__":
    main()

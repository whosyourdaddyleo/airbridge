#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
airbridge.py — 离线设备文档传输工具（Python 3.8 标准库，零第三方依赖）

做什么：
  1) 读入纯文本 / Markdown 文件 / 文本框 / .docx（受限解析）
  2) 规范化 -> zlib 压缩 -> 切片 -> 帧封装 -> Base64URL -> 自实现二维码 -> PNG -> 全屏轮播页 player.html
  3) 产物只写在本机磁盘，绝不联网；内容只通过屏幕二维码传到接收设备

用法：
  python airbridge.py --text "一段短文本"
  python airbridge.py --file 报告.docx
  python airbridge.py --file 说明.md --out ./out
  python airbridge.py --text "短文本" --single        # 单张纯文本二维码 PNG，微信直接扫出文字

仅使用标准库：zlib struct base64 hashlib json argparse pathlib zipfile xml.etree.ElementTree
（可选 tkinter 未使用；无需 Pillow / qrcode / python-docx 等任何第三方库）
"""
import argparse
import base64
import hashlib
import json
import os
import re
import secrets
import struct
import sys
import time
import zipfile
import zlib
import xml.etree.ElementTree as ET


class AirBridgeError(Exception):
    """可预期的输入/容量类错误：命令行与 Web 界面直接展示其文字。"""


# ============================================================================
# 1. 纯标准库 QR Code 编码器（Byte 模式，版本 1-40，纠错级别 L/M/Q/H）
#    算法参照 ISO/IEC 18004 与 Nayuki QR Code generator 的公开参考实现
# ============================================================================

_ECC_CW = {
    # 每块纠错码字数，索引为版本号（0 位占位）
    "L": (-1, 7, 10, 15, 20, 26, 18, 20, 24, 30, 18, 20, 24, 26, 30, 22, 24, 28, 30, 28,
          28, 28, 28, 30, 30, 26, 28, 30, 30, 30, 30, 30, 30, 30, 30, 30, 30, 30, 30, 30, 30),
    "M": (-1, 10, 16, 26, 18, 24, 16, 18, 22, 22, 26, 30, 22, 22, 24, 24, 28, 28, 26, 26, 26,
          26, 28, 28, 28, 28, 28, 28, 28, 28, 28, 28, 28, 28, 28, 28, 28, 28, 28, 28, 28),
    "Q": (-1, 13, 22, 18, 26, 18, 24, 18, 22, 20, 24, 28, 26, 24, 20, 30, 24, 28, 28, 26, 30,
          28, 30, 30, 30, 30, 28, 30, 30, 30, 30, 30, 30, 30, 30, 30, 30, 30, 30, 30, 30),
    "H": (-1, 17, 28, 22, 16, 22, 28, 26, 26, 24, 28, 24, 28, 22, 24, 24, 30, 28, 28, 26, 28,
          30, 24, 30, 30, 30, 30, 30, 30, 30, 30, 30, 30, 30, 30, 30, 30, 30, 30, 30, 30),
}
_NUM_BLOCKS = {
    "L": (-1, 1, 1, 1, 1, 1, 2, 2, 2, 2, 4, 4, 4, 4, 4, 6, 6, 6, 6, 7, 8, 8, 9, 9, 10, 12,
          12, 12, 13, 14, 15, 16, 17, 18, 19, 19, 20, 21, 22, 24, 25),
    "M": (-1, 1, 1, 1, 2, 2, 4, 4, 4, 5, 5, 5, 8, 9, 9, 10, 10, 11, 13, 14, 16, 17, 17, 18, 20,
          21, 23, 25, 26, 28, 29, 31, 33, 35, 37, 38, 40, 43, 45, 47, 49),
    "Q": (-1, 1, 1, 2, 2, 4, 4, 6, 6, 8, 8, 8, 10, 12, 16, 12, 17, 16, 18, 21, 20, 23, 23, 25,
          27, 29, 34, 34, 35, 38, 40, 43, 45, 48, 51, 53, 56, 59, 62, 65, 68),
    "H": (-1, 1, 1, 2, 4, 4, 4, 5, 6, 8, 8, 11, 11, 16, 16, 18, 16, 19, 21, 25, 25, 25, 34, 30,
          32, 35, 37, 40, 42, 45, 48, 51, 54, 57, 60, 63, 66, 70, 74, 77, 81),
}
_ECL_FORMAT_BITS = {"L": 1, "M": 0, "Q": 3, "H": 2}


def _raw_modules(ver):
    r = (16 * ver + 128) * ver + 64
    if ver >= 2:
        na = ver // 7 + 2
        r -= (25 * na - 10) * na - 55
        if ver >= 7:
            r -= 36
    return r


def _data_codewords(ver, ecc):
    return _raw_modules(ver) // 8 - _ECC_CW[ecc][ver] * _NUM_BLOCKS[ecc][ver]


def _align_positions(ver):
    if ver == 1:
        return []
    na = ver // 7 + 2
    step = 26 if ver == 32 else (ver * 4 + na * 2 + 1) // (na * 2 - 2) * 2
    res = [6]
    pos = ver * 4 + 10
    for _ in range(na - 1):
        res.insert(1, pos)
        pos -= step
    return res


def _gf_mul(x, y):
    z = 0
    for i in range(7, -1, -1):
        z = (z << 1) ^ ((z >> 7) * 0x11D)
        z ^= ((y >> i) & 1) * x
    return z & 0xFF


def _rs_divisor(degree):
    res = [0] * degree
    res[degree - 1] = 1
    root = 1
    for _ in range(degree):
        for j in range(degree):
            res[j] = _gf_mul(res[j], root)
            if j + 1 < degree:
                res[j] ^= res[j + 1]
        root = _gf_mul(root, 0x02)
    return res


def _rs_remainder(data, divisor):
    res = [0] * len(divisor)
    for b in data:
        factor = b ^ res[0]
        res.pop(0)
        res.append(0)
        for i in range(len(divisor)):
            res[i] ^= _gf_mul(divisor[i], factor)
    return res


def _append_bits(bits, val, n):
    for i in range(n - 1, -1, -1):
        bits.append((val >> i) & 1)


def _encode_codewords(data, ver, ecc):
    cap = _data_codewords(ver, ecc) * 8
    bits = []
    _append_bits(bits, 4, 4)  # byte mode
    _append_bits(bits, len(data), 8 if ver <= 9 else 16)
    for b in data:
        _append_bits(bits, b, 8)
    if len(bits) > cap:
        raise ValueError("数据超出该版本容量")
    _append_bits(bits, 0, min(4, cap - len(bits)))
    while len(bits) % 8:
        bits.append(0)
    pad = 0xEC
    while len(bits) < cap:
        _append_bits(bits, pad, 8)
        pad ^= 0xEC ^ 0x11
    dat = []
    for i in range(0, len(bits), 8):
        v = 0
        for b in bits[i:i + 8]:
            v = (v << 1) | b
        dat.append(v)

    # 分块 + 纠错 + 交织
    num_blocks = _NUM_BLOCKS[ecc][ver]
    block_ecc = _ECC_CW[ecc][ver]
    raw_cw = _raw_modules(ver) // 8
    num_short = num_blocks - raw_cw % num_blocks
    short_len = raw_cw // num_blocks
    div = _rs_divisor(block_ecc)
    blocks = []
    off = 0
    for i in range(num_blocks):
        ln = short_len - block_ecc + (0 if i < num_short else 1)
        chunk = dat[off:off + ln]
        off += ln
        ecc_cw = _rs_remainder(chunk, div)
        blk = list(chunk)
        if i < num_short:
            blk.append(0)  # 占位以对齐交织
        blk.extend(ecc_cw)
        blocks.append(blk)
    out = []
    for i in range(len(blocks[0])):
        for j in range(num_blocks):
            if i != short_len - block_ecc or j >= num_short:
                out.append(blocks[j][i])
    return out


def qr_encode(data, ecc="L", version=None, _mask=None):
    """Encode bytes to a QR matrix. Returns dict(version, size, mask, modules[list of list of bool])."""
    if ecc not in _ECC_CW:
        raise ValueError("ecc 只能是 L/M/Q/H")
    if version is None:
        n = len(data)
        for v in range(1, 41):
            cc = 8 if v <= 9 else 16
            if 4 + cc + 8 * n <= _data_codewords(v, ecc) * 8:
                version = v
                break
        if version is None:
            raise ValueError("数据过长：单个二维码最多 2953 字节（版本 40-L）")
    else:
        cc = 8 if version <= 9 else 16
        if 4 + cc + 8 * len(data) > _data_codewords(version, ecc) * 8:
            raise ValueError("数据超出指定版本容量")
    cw = _encode_codewords(data, version, ecc)
    size = version * 4 + 17
    mod = [[False] * size for _ in range(size)]
    fun = [[False] * size for _ in range(size)]

    def setfun(x, y, v):
        if 0 <= x < size and 0 <= y < size:
            mod[y][x] = bool(v)
            fun[y][x] = True

    def draw_finder(cx, cy):
        for dy in range(-4, 5):
            for dx in range(-4, 5):
                dist = max(abs(dx), abs(dy))
                setfun(cx + dx, cy + dy, dist != 2 and dist != 4)

    def draw_format_bits(mask):
        data_fmt = (_ECL_FORMAT_BITS[ecc] << 3) | mask
        rem = data_fmt
        for _ in range(10):
            rem = (rem << 1) ^ ((rem >> 9) * 0x537)
        bitsv = ((data_fmt << 10) | rem) ^ 0x5412

        def gb(i):
            return (bitsv >> i) & 1

        for i in range(6):
            setfun(8, i, gb(i))
        setfun(8, 7, gb(6))
        setfun(8, 8, gb(7))
        setfun(7, 8, gb(8))
        for i in range(9, 15):
            setfun(14 - i, 8, gb(i))
        for i in range(8):
            setfun(size - 1 - i, 8, gb(i))
        for i in range(8, 15):
            setfun(8, size - 15 + i, gb(i))
        setfun(8, size - 8, True)

    def draw_version_bits():
        if version < 7:
            return
        rem = version
        for _ in range(12):
            rem = (rem << 1) ^ ((rem >> 11) * 0x1F25)
        bitsv = (version << 12) | rem
        for i in range(18):
            bit = (bitsv >> i) & 1
            a = size - 11 + i % 3
            b = i // 3
            setfun(a, b, bit)
            setfun(b, a, bit)

    # 功能图形
    for i in range(size):
        setfun(6, i, i % 2 == 0)
        setfun(i, 6, i % 2 == 0)
    draw_finder(3, 3)
    draw_finder(size - 4, 3)
    draw_finder(3, size - 4)
    pos = _align_positions(version)
    na = len(pos)
    for i in range(na):
        for j in range(na):
            if (i == 0 and j == 0) or (i == 0 and j == na - 1) or (i == na - 1 and j == 0):
                continue
            cx, cy = pos[i], pos[j]
            for dy in range(-2, 3):
                for dx in range(-2, 3):
                    setfun(cx + dx, cy + dy, max(abs(dx), abs(dy)) != 1)
    draw_format_bits(0)   # 占位
    draw_version_bits()

    # 数据位按 Z 字形填入
    dat_bits = []
    for b in cw:
        _append_bits(dat_bits, b, 8)
    bi = 0
    right = size - 1
    while right >= 1:
        if right == 6:
            right = 5
        for vert in range(size):
            for j in range(2):
                x = right - j
                upward = ((right + 1) & 2) == 0
                y = size - 1 - vert if upward else vert
                if not fun[y][x] and bi < len(dat_bits):
                    mod[y][x] = bool(dat_bits[bi])
                    bi += 1
        right -= 2

    def apply_mask(mask):
        for y in range(size):
            for x in range(size):
                if fun[y][x]:
                    continue
                if mask == 0:
                    inv = (x + y) % 2 == 0
                elif mask == 1:
                    inv = y % 2 == 0
                elif mask == 2:
                    inv = x % 3 == 0
                elif mask == 3:
                    inv = (x + y) % 3 == 0
                elif mask == 4:
                    inv = (x // 3 + y // 2) % 2 == 0
                elif mask == 5:
                    inv = (x * y) % 2 + (x * y) % 3 == 0
                elif mask == 6:
                    inv = ((x * y) % 2 + (x * y) % 3) % 2 == 0
                else:
                    inv = ((x + y) % 2 + (x * y) % 3) % 2 == 0
                if inv:
                    mod[y][x] = not mod[y][x]

    p1 = [1, 0, 1, 1, 1, 0, 1, 0, 0, 0, 0]
    p2 = [0, 0, 0, 0, 1, 0, 1, 1, 1, 0, 1]

    def penalty():
        s = 0
        for y in range(size):
            run = 1
            for x in range(1, size):
                if mod[y][x] == mod[y][x - 1]:
                    run += 1
                else:
                    if run >= 5:
                        s += 3 + run - 5
                    run = 1
            if run >= 5:
                s += 3 + run - 5
        for x in range(size):
            run = 1
            for y in range(1, size):
                if mod[y][x] == mod[y - 1][x]:
                    run += 1
                else:
                    if run >= 5:
                        s += 3 + run - 5
                    run = 1
            if run >= 5:
                s += 3 + run - 5
        for y in range(size - 1):
            row0 = mod[y]
            row1 = mod[y + 1]
            for x in range(size - 1):
                c = row0[x]
                if c == row0[x + 1] == row1[x] == row1[x + 1]:
                    s += 3
        for y in range(size):
            row = mod[y]
            for x in range(size - 10):
                w = [1 if row[x + k] else 0 for k in range(11)]
                if w == p1 or w == p2:
                    s += 40
        for x in range(size):
            for y in range(size - 10):
                w = [1 if mod[y + k][x] else 0 for k in range(11)]
                if w == p1 or w == p2:
                    s += 40
        dark = sum(1 for row in mod for v in row if v)
        total = size * size
        k = abs(dark * 100 - total * 50) // total // 5
        s += k * 10
        return s

    best_mask, best_score = 0, None
    if _mask is not None:
        apply_mask(_mask)
        draw_format_bits(_mask)
        best_mask = _mask
    else:
        for m in range(8):
            apply_mask(m)
            draw_format_bits(m)
            sc = penalty()
            if best_score is None or sc < best_score:
                best_score, best_mask = sc, m
            apply_mask(m)  # 还原
        apply_mask(best_mask)
        draw_format_bits(best_mask)
    return {"version": version, "size": size, "mask": best_mask, "modules": mod}


def png_bytes(modules, scale=8, border=4):
    """把模块矩阵渲染为 1-bit 灰度 PNG（纯 zlib+struct 手写，不依赖 Pillow）。"""
    n = len(modules)
    px = (n + border * 2) * scale
    row_bytes = (px + 7) // 8
    last_mask = (0xFF << (8 - px % 8)) & 0xFF if px % 8 else 0xFF
    white_row = bytearray(b"\xff" * row_bytes)
    white_row[-1] &= last_mask

    def module_row_bytes(mrow):
        row = bytearray(white_row)
        for mx in range(n):
            if mrow[mx]:
                start = (mx + border) * scale
                for k in range(scale):
                    p = start + k
                    row[p >> 3] &= ~(0x80 >> (p & 7)) & 0xFF
        return bytes(row)

    raw = bytearray()
    blank = b"\x00" + bytes(white_row)
    for _ in range(border * scale):
        raw.extend(blank)
    for my in range(n):
        line = b"\x00" + module_row_bytes(modules[my])
        for _ in range(scale):
            raw.extend(line)
    for _ in range(border * scale):
        raw.extend(blank)

    def chunk(tag, data):
        c = struct.pack(">I", len(data)) + tag + data
        return c + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)

    ihdr = struct.pack(">IIBBBBB", px, px, 1, 0, 0, 0, 0)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr)
            + chunk(b"IDAT", zlib.compress(bytes(raw), 9)) + chunk(b"IEND", b""))


def auto_scale(module_count, target_px=1160):
    s = target_px // (module_count + 8)
    return max(3, min(16, s))


# ============================================================================
# 2. 分帧协议：AB1.<sid>.<i>.<n>.<crc32>.<base64url>
# ============================================================================

SID_ALPHABET = "23456789ABCDEFGHJKMNPQRSTUVWXYZ"
FRAME_RE = re.compile(r"^AB1\.([2-9A-Z]{5})\.(\d+)\.(\d+)\.([0-9a-f]{8})\.([A-Za-z0-9_-]+)$")


def b64url_e(b):
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode("ascii")


def b64url_d(s):
    pad = "=" * ((4 - len(s) % 4) % 4)
    return base64.urlsafe_b64decode(s + pad)


def new_sid():
    return "".join(secrets.choice(SID_ALPHABET) for _ in range(5))


def build_frames(text, name="材料", fmt="markdown", chunk_size=1000, notes=None, ecc="L"):
    raw = text.encode("utf-8")
    comp = zlib.compress(raw, 9)
    meta = {
        "v": 1,
        "name": name,
        "fmt": fmt,
        "raw_len": len(raw),
        "chars": len(text),
        "clen": len(comp),
        "sha256": hashlib.sha256(raw).hexdigest(),
        "comp": "zlib",
        "created": time.strftime("%Y-%m-%d %H:%M:%S"),
        "notes": notes or [],
    }
    meta_b = json.dumps(meta, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    container = b"AB1C" + struct.pack(">I", len(meta_b)) + meta_b + comp
    chunks = [container[i:i + chunk_size] for i in range(0, len(container), chunk_size)]
    n = len(chunks)
    sid = new_sid()
    frames = []
    for idx, ch in enumerate(chunks, 1):
        p = b64url_e(ch)
        crc = zlib.crc32(p.encode("ascii")) & 0xFFFFFFFF
        frames.append("AB1.%s.%d.%d.%08x.%s" % (sid, idx, n, crc, p))
    return {"sid": sid, "frames": frames, "meta": meta, "n": n, "container_len": len(container)}


# ============================================================================
# 3. DOCX -> Markdown（标准库 zipfile + ElementTree，受限解析 + 保真体检）
# ============================================================================

_NS_W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
_NS_R = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
_NS_A = "http://schemas.openxmlformats.org/drawingml/2006/main"
_NS_V = "urn:schemas-microsoft-com:vml"
_NS_M = "http://schemas.openxmlformats.org/officeDocument/2006/math"
_NS_WP = "http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing"


def _w(tag):
    return "{%s}%s" % (_NS_W, tag)


W_P = _w("p")
W_R = _w("r")
W_T = _w("t")
W_TBL = _w("tbl")
W_TR = _w("tr")
W_TC = _w("tc")
W_TCPR = _w("tcPr")
W_PPR = _w("pPr")
W_RPR = _w("rPr")
W_SDT = _w("sdt")
W_SDT_CONTENT = _w("sdtContent")
W_BODY = _w("body")
W_HYPERLINK = _w("hyperlink")
W_INS = _w("ins")
W_DEL = _w("del")
W_VAL = _w("val")
W_VAL_ATTR = _w("val")
W_GRIDSPAN = _w("gridSpan")
W_VMERGE = _w("vMerge")
W_NUMPR = _w("numPr")
W_NUMID = _w("numId")
W_ILVL = _w("ilvl")
W_STYLE = _w("pStyle")
W_OUTLINE = _w("outlineLvl")
W_B = _w("b")
W_I = _w("i")
W_U = _w("u")
W_STRIKE = _w("strike")
W_VERTALIGN = _w("vertAlign")
W_COLOR = _w("color")
W_RFONTS = _w("rFonts")
W_SZ = _w("sz")
W_BR = _w("br")
W_CR = _w("cr")
W_TAB = _w("tab")
W_NOBREAKHYPHEN = _w("noBreakHyphen")
W_SOFT_HYPHEN = _w("softHyphen")
W_DRAWING = _w("drawing")
W_PICT = _w("pict")
W_OBJECT = _w("object")
W_TXBX = _w("txbxContent")
W_FOOTNOTEREF = _w("footnoteReference")
W_ENDNOTEREF = _w("endnoteReference")
W_COMMENTREF = _w("commentReference")
W_COMMENTRANGE = _w("commentRangeStart")
W_FLDSIMPLE = _w("fldSimple")
W_FLDCHAR = _w("fldChar")
W_INSTRTEXT = _w("instrText")
W_BOOKMARK_START = _w("bookmarkStart")
W_BOOKMARK_END = _w("bookmarkEnd")
W_PROOFERR = _w("proofErr")
W_MOVE_FROM = _w("moveFrom")
W_MOVE_TO = _w("moveTo")
W_SECTPR = _w("sectPr")
W_SMARTTAG = _w("smartTag")
W_CUSTOMXML = _w("customXml")
W_DIR = _w("dir")
W_FLD = _w("fld")


def _a(tag):
    return "{%s}%s" % (_NS_A, tag)


def _v(tag):
    return "{%s}%s" % (_NS_V, tag)


def _m(tag):
    return "{%s}%s" % (_NS_M, tag)


R_ID = "{%s}id" % _NS_R
R_EMBED = "{%s}embed" % _NS_R
A_BLIP = _a("blip")
V_IMAGEDATA = _v("imagedata")
V_SHAPE = _v("shape")


def esc_md(s, table_cell=False):
    s = s.replace("\\", "\\\\").replace("*", "\\*").replace("_", "\\_")
    if table_cell:
        s = s.replace("|", "\\|")
    return s


class DocxConverter(object):
    def __init__(self, path):
        self.path = path
        self.z = zipfile.ZipFile(path)
        self.names = self.z.namelist()
        self.rels = {}
        self.styles = {}
        self.numfmt = {}
        self.ocount = {}
        self.img_no = 0
        self.stats = {
            "images": [], "tables": 0, "hmerge": 0, "vmerge": 0, "textboxes": 0,
            "nested_tables": 0, "charts": 0, "math": 0, "comments": 0, "revisions": 0,
            "footnotes": 0, "headers": 0, "footers": 0, "links": 0,
            "colors": set(), "fonts": set(), "sizes": set(),
        }
        self._load_rels()
        self._load_styles()
        self._load_numbering()

    def _load_rels(self):
        fn = "word/_rels/document.xml.rels"
        if fn not in self.names:
            return
        try:
            root = ET.fromstring(self.z.read(fn))
        except ET.ParseError:
            return
        for rel in root:
            rid = rel.get("Id")
            tgt = rel.get("Target") or ""
            mode = rel.get("TargetMode") or ""
            if rid:
                self.rels[rid] = (tgt, mode)

    def _load_styles(self):
        fn = "word/styles.xml"
        if fn not in self.names:
            return
        try:
            root = ET.fromstring(self.z.read(fn))
        except ET.ParseError:
            return
        for st in root.findall(_w("style")):
            sid = st.get(_w("styleId")) or ""
            name_el = st.find(_w("name"))
            name = name_el.get(W_VAL) if name_el is not None else ""
            outline = None
            numid = None
            ilvl = 0
            based = st.find(_w("basedOn"))
            based_on = based.get(W_VAL) if based is not None else None
            ppr = st.find(W_PPR)
            if ppr is not None:
                ol = ppr.find(W_OUTLINE)
                if ol is not None:
                    try:
                        outline = int(ol.get(W_VAL))
                    except (TypeError, ValueError):
                        outline = None
                np = ppr.find(W_NUMPR)
                if np is not None:
                    nid_el = np.find(W_NUMID)
                    il_el = np.find(W_ILVL)
                    if nid_el is not None:
                        numid = nid_el.get(W_VAL) or "0"
                    if il_el is not None:
                        try:
                            ilvl = int(il_el.get(W_VAL))
                        except (TypeError, ValueError):
                            ilvl = 0
            self.styles[sid] = {"name": name, "outline": outline, "based_on": based_on,
                                "numid": numid, "ilvl": ilvl}

    def _load_numbering(self):
        fn = "word/numbering.xml"
        if fn not in self.names:
            return
        try:
            root = ET.fromstring(self.z.read(fn))
        except ET.ParseError:
            return
        abstract = {}
        for an in root.findall(_w("abstractNum")):
            aid = an.get(_w("abstractNumId"))
            lv = {}
            for lvl in an.findall(_w("lvl")):
                try:
                    il = int(lvl.get(_w("ilvl")))
                except (TypeError, ValueError):
                    continue
                f = lvl.find(_w("numFmt"))
                lv[il] = f.get(W_VAL) if f is not None else "bullet"
            abstract[aid] = lv
        for n in root.findall(_w("num")):
            nid = n.get(_w("numId"))
            a_el = n.find(_w("abstractNumId"))
            if a_el is not None and nid:
                self.numfmt[nid] = abstract.get(a_el.get(W_VAL), {})

    # ---- 行内解析 ----
    def _run(self, r, out):
        rpr = r.find(W_RPR)
        b = i = u = strike = sub = sup = False
        if rpr is not None:
            el = rpr.find(W_B)
            b = el is not None and (el.get(W_VAL) not in ("0", "false", "off", "none"))
            el = rpr.find(W_I)
            i = el is not None and (el.get(W_VAL) not in ("0", "false", "off", "none"))
            el = rpr.find(W_U)
            u = el is not None and (el.get(W_VAL) != "none")
            el = rpr.find(W_STRIKE)
            strike = el is not None and (el.get(W_VAL) not in ("0", "false", "off", "none"))
            el = rpr.find(W_VERTALIGN)
            if el is not None:
                v = el.get(W_VAL)
                sub = v == "subscript"
                sup = v == "superscript"
            c = rpr.find(W_COLOR)
            if c is not None:
                cv = (c.get(W_VAL) or "").lower()
                if cv and cv != "auto":
                    self.stats["colors"].add(cv)
            f = rpr.find(W_RFONTS)
            if f is not None:
                for attr in ("ascii", "eastAsia", "hAnsi"):
                    fv = f.get(_w(attr))
                    if fv:
                        self.stats["fonts"].add(fv)
            sz = rpr.find(W_SZ)
            if sz is not None and sz.get(W_VAL):
                self.stats["sizes"].add(sz.get(W_VAL))

        buf = []

        def flush():
            if not buf:
                return
            txt = esc_md("".join(buf))
            buf[:] = []
            if not txt.strip():
                out.append(txt)
                return
            if strike:
                txt = "~~" + txt + "~~"
            if u:
                txt = "<u>" + txt + "</u>"
            if sup:
                txt = "<sup>" + txt + "</sup>"
            if sub:
                txt = "<sub>" + txt + "</sub>"
            if b and i:
                txt = "***" + txt + "***"
            elif b:
                txt = "**" + txt + "**"
            elif i:
                txt = "*" + txt + "*"
            out.append(txt)

        for ch in r:
            tag = ch.tag
            if tag == W_T:
                buf.append(ch.text or "")
            elif tag == W_BR:
                buf.append("  \n")
            elif tag == W_CR:
                buf.append("  \n")
            elif tag == W_TAB:
                buf.append(" ")
            elif tag == W_NOBREAKHYPHEN:
                buf.append("-")
            elif tag == W_SOFT_HYPHEN:
                pass
            elif tag in (W_DRAWING, W_PICT, W_OBJECT):
                flush()
                self._object(ch, out)
            elif tag in (W_FOOTNOTEREF, W_ENDNOTEREF):
                self.stats["footnotes"] += 1
            elif tag == W_COMMENTREF:
                self.stats["comments"] += 1
        flush()

    def _object(self, ch, out):
        # 文本框？
        tb = ch.find(".//" + W_TXBX)
        if tb is not None:
            txt = self._plain_text(tb)
            self.stats["textboxes"] += 1
            if txt.strip():
                out.append("> [文本框] " + esc_md(txt.strip().replace("\n", " / ")))
            return
        # 图表？
        for sub in ch.iter():
            ln = sub.tag.split("}")[-1]
            if ln == "chart":
                self.stats["charts"] += 1
                out.append("[图表未传输]")
                return
        # 图片？
        blip = ch.find(".//" + A_BLIP)
        im = ch.find(".//" + V_IMAGEDATA)
        rid = None
        if blip is not None:
            rid = blip.get(R_EMBED)
        elif im is not None:
            rid = im.get(R_ID)
        if rid or ch.tag in (W_DRAWING, W_PICT, W_OBJECT):
            fname = "image"
            if rid and rid in self.rels:
                fname = os.path.basename(self.rels[rid][0]) or "image"
            self.img_no += 1
            self.stats["images"].append(fname)
            out.append("[图片 #%d · %s]" % (self.img_no, fname))

    def _plain_text(self, el):
        parts = []
        for it in el.iter():
            if it.tag == W_T:
                parts.append(it.text or "")
            elif it.tag == W_TAB:
                parts.append(" ")
            elif it.tag == W_BR or it.tag == W_CR:
                parts.append("\n")
            elif it.tag == W_P:
                parts.append("\n")
        s = "".join(parts)
        s = re.sub(r"\n{2,}", "\n", s)
        return s.strip()

    def _walk_inline(self, el, out):
        for ch in el:
            tag = ch.tag
            if tag == W_R:
                self._run(ch, out)
            elif tag == W_HYPERLINK:
                rid = ch.get(R_ID)
                url = ""
                if rid and rid in self.rels:
                    tgt, mode = self.rels[rid]
                    if mode == "External":
                        url = tgt
                start = len(out)
                self._walk_inline(ch, out)
                if url:
                    inner = "".join(out[start:]).strip()
                    out[start:] = ["[" + inner + "](" + url + ")"]
                    self.stats["links"] += 1
            elif tag in (W_INS, W_MOVE_TO):
                self._walk_inline(ch, out)
            elif tag in (W_DEL, W_MOVE_FROM):
                self.stats["revisions"] += 1
            elif tag == W_SMARTTAG or tag == W_CUSTOMXML or tag == W_DIR or tag == W_FLDSIMPLE:
                self._walk_inline(ch, out)
            elif tag == W_SDT or tag == W_SDT_CONTENT:
                self._walk_inline(ch, out)
            elif tag == W_FLDCHAR:
                pass
            elif tag == W_COMMENTRANGE:
                self.stats["comments"] += 1
            elif tag in (W_PPR, W_BOOKMARK_START, W_BOOKMARK_END, W_PROOFERR):
                pass
            elif tag == _m("oMath") or tag == _m("oMathPara"):
                self.stats["math"] += 1
                out.append("[公式]")
            else:
                # 未知容器：继续向下找 run
                if len(ch):
                    self._walk_inline(ch, out)

    def _heading_level(self, ppr):
        if ppr is None:
            return 0
        ol = ppr.find(W_OUTLINE)
        if ol is not None:
            try:
                v = int(ol.get(W_VAL))
            except (TypeError, ValueError):
                v = 9
            return v + 1 if v < 6 else 0
        ps = ppr.find(W_STYLE)
        if ps is not None:
            sid = ps.get(W_VAL) or ""
            info = self.styles.get(sid, {})
            name = info.get("name", "") or ""
            for cand in (name, sid):
                s = cand.strip().lower().replace(" ", "")
                mm = re.match(r"^(?:heading|标题)(\d)$", s)
                if mm:
                    return int(mm.group(1))
            if info.get("outline") is not None and info["outline"] < 6:
                return info["outline"] + 1
        return 0

    def _para_to_md(self, p):
        ppr = p.find(W_PPR)
        out = []
        self._walk_inline(p, out)
        text = "".join(out).strip()
        if not text:
            return ""
        lvl = self._heading_level(ppr)
        if lvl:
            return "#" * min(lvl, 6) + " " + text
        num = None
        if ppr is not None:
            numpr = ppr.find(W_NUMPR)
            if numpr is not None:
                nid_el = numpr.find(W_NUMID)
                ilvl_el = numpr.find(W_ILVL)
                numid = nid_el.get(W_VAL) if nid_el is not None else "0"
                try:
                    ilvl = int(ilvl_el.get(W_VAL)) if ilvl_el is not None else 0
                except (TypeError, ValueError):
                    ilvl = 0
                num = (numid, ilvl)
            if num is None:
                num = self._style_numpr(ppr)
        if num is not None and num[0] not in ("0", "", None):
            numid, ilvl = num
            fmt = self.numfmt.get(numid, {}).get(ilvl, "bullet")
            indent = "  " * max(0, min(ilvl, 5))
            if fmt in ("bullet", "none", "", None):
                return indent + "- " + text
            key = (numid, ilvl)
            self.ocount[key] = self.ocount.get(key, 0) + 1
            return indent + "%d. " % self.ocount[key] + text
        return text

    def _style_numpr(self, ppr):
        """列表编号有时定义在段落样式（如 ListBullet / 列表段落）而非段落直接属性上。"""
        ps = ppr.find(W_STYLE)
        if ps is None:
            return None
        sid = ps.get(W_VAL) or ""
        seen = set()
        while sid and sid not in seen:
            seen.add(sid)
            info = self.styles.get(sid)
            if not info:
                break
            if info.get("numid") is not None and info.get("numid") not in ("0", ""):
                return info["numid"], info.get("ilvl", 0) or 0
            sid = info.get("based_on")

    def _cell_text(self, tc):
        parts = []
        for ch in tc:
            if ch.tag == W_P:
                out = []
                self._walk_inline(ch, out)
                t = "".join(out).strip()
                if t:
                    parts.append(t)
            elif ch.tag == W_TBL:
                self.stats["nested_tables"] += 1
                flat = []
                for tr in ch.findall(W_TR):
                    cells = []
                    for tc2 in tr.findall(W_TC):
                        ct = self._cell_text(tc2).replace("<br>", " ")
                        if ct:
                            cells.append(ct)
                    if cells:
                        flat.append("，".join(cells))
                if flat:
                    parts.append("嵌套表：" + "；".join(flat))
            elif ch.tag == W_SDT:
                cont = ch.find(W_SDT_CONTENT)
                if cont is not None:
                    t = self._cell_text(cont)
                    if t:
                        parts.append(t)
        return "<br>".join(parts)

    def _table_md(self, tbl):
        self.stats["tables"] += 1
        rows = []
        for tr in tbl.findall(W_TR):
            row = []
            for tc in tr.findall(W_TC):
                tcpr = tc.find(W_TCPR)
                span = 1
                vm = None
                if tcpr is not None:
                    gs = tcpr.find(W_GRIDSPAN)
                    if gs is not None:
                        try:
                            span = max(1, int(gs.get(W_VAL)))
                        except (TypeError, ValueError):
                            span = 1
                        if span > 1:
                            self.stats["hmerge"] += 1
                    vmel = tcpr.find(W_VMERGE)
                    if vmel is not None:
                        vm = vmel.get(W_VAL) or "continue"
                        self.stats["vmerge"] += 1
                txt = self._cell_text(tc)
                if vm == "continue":
                    txt = ""
                # 单元格内的换行要转成 Markdown 的 <br>，否则会断开表格行
                txt = txt.replace("\r", "").replace("\n", "<br>")
                txt = txt.replace("|", "\\|")
                row.append(txt)
                row.extend([""] * (span - 1))
            rows.append(row)
        if not rows:
            return ""
        ncols = max(len(r) for r in rows)
        if ncols == 0:
            return ""
        for r in rows:
            r.extend([""] * (ncols - len(r)))
        lines = ["| " + " | ".join(rows[0]) + " |",
                 "| " + " | ".join(["---"] * ncols) + " |"]
        for r in rows[1:]:
            lines.append("| " + " | ".join(r) + " |")
        return "\n".join(lines)

    def _walk_body(self, container, blocks):
        for ch in container:
            if ch.tag == W_P:
                blocks.append(self._para_to_md(ch))
            elif ch.tag == W_TBL:
                blocks.append(self._table_md(ch))
            elif ch.tag == W_SDT:
                cont = ch.find(W_SDT_CONTENT)
                if cont is not None:
                    self._walk_body(cont, blocks)
            elif ch.tag == W_SECTPR:
                continue
            elif ch.tag == W_TXBX:
                txt = self._plain_text(ch)
                self.stats["textboxes"] += 1
                if txt.strip():
                    blocks.append("> [文本框] " + esc_md(txt.strip().replace("\n", " / ")))
            else:
                # 其他结构容器，尝试递归
                if len(ch) and ch.tag.split("}")[-1] not in ("sectPr",):
                    self._walk_body(ch, blocks)

    def convert(self):
        root = ET.fromstring(self.z.read("word/document.xml"))
        body = root.find(W_BODY)
        blocks = []
        if body is not None:
            self._walk_body(body, blocks)
        # 合并：段落之间空行，跳过连续空块
        out = []
        for b in blocks:
            b = b.rstrip("\n")
            if not b.strip():
                if out and out[-1] != "":
                    out.append("")
                continue
            if out and out[-1] != "":
                out.append("")
            out.append(b)
        md = "\n".join(out).strip() + "\n"
        # 页眉页脚 / 批注计数
        self.stats["headers"] = sum(1 for n in self.names if re.match(r"word/header\d*\.xml$", n))
        self.stats["footers"] = sum(1 for n in self.names if re.match(r"word/footer\d*\.xml$", n))
        if "word/comments.xml" in self.names:
            try:
                croot = ET.fromstring(self.z.read("word/comments.xml"))
                self.stats["comments"] = max(self.stats["comments"],
                                             len(croot.findall(_w("comment"))))
            except ET.ParseError:
                pass
        return md, self.report()

    def report(self):
        st = self.stats
        notes = []
        if st["images"]:
            notes.append("图片 %d 张 → 占位符（不随包传输，接收端按序号补图）" % len(st["images"]))
        if st["tables"]:
            extra = []
            if st["hmerge"]:
                extra.append("横向合并 %d 处" % st["hmerge"])
            if st["vmerge"]:
                extra.append("纵向合并 %d 处" % st["vmerge"])
            if st["nested_tables"]:
                extra.append("嵌套表 %d 个" % st["nested_tables"])
            tail = ("（%s，按展开/留空处理）" % "，".join(extra)) if extra else ""
            notes.append("表格 %d 个 → Markdown 表格%s" % (st["tables"], tail))
        if st["textboxes"]:
            notes.append("文本框 %d 个 → 文字保留为引用块" % st["textboxes"])
        if st["charts"]:
            notes.append("图表 %d 个 → 未传输（接收端重做）" % st["charts"])
        if st["math"]:
            notes.append("公式 %d 处 → 仅标记 [公式]" % st["math"])
        if st["headers"] or st["footers"]:
            notes.append("页眉 %d / 页脚 %d → 丢弃" % (st["headers"], st["footers"]))
        if st["comments"] or st["revisions"]:
            notes.append("批注 %d / 修订痕迹 %d → 丢弃（建议发送端先接受修订并删批注）"
                         % (st["comments"], st["revisions"]))
        if st["colors"] or st["fonts"] or st["sizes"]:
            notes.append("字体 %d 种 / 字号 %d 种 / 颜色 %d 种 → 不迁移，导出套统一模板"
                         % (len(st["fonts"]), len(st["sizes"]), len(st["colors"])))
        if st["links"]:
            notes.append("外链 %d 个 → 保留链接文字与地址" % st["links"])
        return notes


# ============================================================================
# 4. 输入读取
# ============================================================================

def read_text_file(path):
    with open(path, "rb") as f:
        data = f.read()
    if data.startswith(b"\xef\xbb\xbf"):
        return data[3:].decode("utf-8", "replace")
    for enc in ("utf-8", "gb18030"):
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", "replace")


def normalize_text(s):
    s = s.replace("\r\n", "\n").replace("\r", "\n")
    s = s.replace("\u00a0", " ").replace("\u200b", "").replace("\ufeff", "")
    s = re.sub(r"\n{4,}", "\n\n\n", s)
    return s.strip("\n") + "\n"


def load_input(args):
    """returns (text, fmt, name, notes)"""
    if args.text is not None:
        txt = normalize_text(args.text)
        return txt, "markdown", args.name or "文本材料", []
    path = args.file
    if not os.path.isfile(path):
        raise SystemExit("找不到文件：%s" % path)
    ext = os.path.splitext(path)[1].lower()
    base = os.path.basename(path)
    if ext in (".docx",):
        conv = DocxConverter(path)
        md, notes = conv.convert()
        return normalize_text(md), "markdown", args.name or base, notes
    if ext in (".doc",):
        raise SystemExit("老版 .doc 二进制格式无法用标准库解析：请在 Word 中“另存为 .docx”或 .txt 后再传。")
    if ext in (".pdf",):
        raise SystemExit("PDF 无法用标准库抽取文本：请先转成 .docx 或 .txt 后再传。")
    if ext in (".md", ".markdown"):
        return normalize_text(read_text_file(path)), "markdown", args.name or base, []
    if ext in (".txt", ".text", ".log", ".csv", ".json", ".xml", ".html", ".htm"):
        txt = normalize_text(read_text_file(path))
        fmt = "markdown" if args.as_md else "text"
        return txt, fmt, args.name or base, []
    # 未知后缀按文本处理
    txt = normalize_text(read_text_file(path))
    fmt = "markdown" if args.as_md else "text"
    return txt, fmt, args.name or base, []


# ============================================================================
# 5. 播放器 player.html
# ============================================================================

PLAYER_TMPL = r"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>AirBridge 轮播 · __SID__ · __N__ 帧</title>
<style>
  :root { color-scheme: light; }
  * { box-sizing: border-box; }
  html, body { margin: 0; height: 100%; background: #fff; color: #111; font-family: "Microsoft YaHei", "PingFang SC", "Segoe UI", sans-serif; }
  body { display: flex; flex-direction: column; }
  header { flex: 0 0 auto; display: flex; align-items: center; gap: 16px; padding: 10px 20px; border-bottom: 1px solid #e5e5e5; flex-wrap: wrap; }
  .sid { font-weight: 700; font-size: 20px; letter-spacing: 1px; }
  .cnt { font-size: 20px; font-variant-numeric: tabular-nums; }
  .meta { color: #666; font-size: 13px; }
  .spacer { flex: 1 1 auto; }
  button { font: inherit; font-size: 14px; padding: 6px 14px; border: 1px solid #bbb; background: #f6f6f6; border-radius: 6px; cursor: pointer; }
  button:hover { background: #ececec; }
  body.playing button#btnPlay { background: #111; color: #fff; border-color: #111; }
  input[type=number] { width: 72px; font: inherit; font-size: 14px; padding: 5px 8px; border: 1px solid #bbb; border-radius: 6px; }
  input[type=range] { width: 120px; vertical-align: middle; }
  main { flex: 1 1 auto; display: flex; align-items: center; justify-content: center; padding: 10px; min-height: 0; }
  #qr { display: block; max-width: 100%; max-height: 100%; width: auto; height: auto; image-rendering: pixelated; }
  .bar { height: 4px; background: #eee; flex: 0 0 auto; }
  .bar > i { display: block; height: 100%; width: 0; background: #111; transition: width 80ms linear; }
  body.paused .bar > i { background: #c9a227; }
  footer { flex: 0 0 auto; padding: 8px 20px 14px; color: #555; font-size: 13px; line-height: 1.7; }
  kbd { border: 1px solid #ccc; border-bottom-width: 2px; border-radius: 4px; padding: 0 5px; font-size: 12px; background: #fafafa; }
  @media print { header, footer, .bar { display: none; } }
</style>
</head>
<body class="playing">
<header>
  <span class="sid">AB1 · __SID__</span>
  <span class="cnt" id="cnt">第 1 帧 / 共 __N__ 帧</span>
  <span class="meta" id="meta"></span>
  <span class="spacer"></span>
  <button id="btnPlay" title="空格">暂停</button>
  <button id="btnPrev" title="←">上一帧</button>
  <button id="btnNext" title="→">下一帧</button>
  <span class="meta">跳至</span><input id="jump" type="number" min="1" max="__N__" placeholder="帧号"><button id="btnJump">发送该帧</button>
  <span class="meta">停留</span><input id="speed" type="range" min="0.5" max="3" step="0.1" value="__INTERVAL__"><span class="meta" id="speedv">__INTERVAL__s</span>
  <button id="btnFs" title="F">全屏</button>
</header>
<div class="bar"><i id="prog"></i></div>
<main><img id="qr" alt="二维码"></main>
<footer>
  接收设备打开接收页（__URL__）对准屏幕扫码即可。空格 暂停/继续 · ← → 单帧步进 · F 全屏 · 缺帧时在“跳至”输入帧号后点“发送该帧”。
  <span id="one"></span>
</footer>
<script>
var FRAMES = __FRAMES__;
var INTERVAL = __INTERVAL__;
var META = __META__;
var idx = 0, playing = true, timer = null, tick = 0;
var img = document.getElementById('qr');
var cnt = document.getElementById('cnt');
var meta = document.getElementById('meta');
var prog = document.getElementById('prog');
var jump = document.getElementById('jump');
var speed = document.getElementById('speed');
var speedv = document.getElementById('speedv');
var btnPlay = document.getElementById('btnPlay');
meta.textContent = (META.name || '') + ' · ' + META.chars + ' 字 · ' + META.raw_len + ' 字节 → ' + META.clen + ' 字节(压缩) · SHA-256 ' + META.sha_short;
var STEP = 60;
function show(i) {
  idx = ((i % FRAMES.length) + FRAMES.length) % FRAMES.length;
  img.src = FRAMES[idx];
  cnt.textContent = '第 ' + (idx + 1) + ' 帧 / 共 ' + FRAMES.length + ' 帧';
  tick = 0;
  prog.style.width = '0%';
}
function setPlaying(p) {
  playing = p;
  document.body.classList.toggle('playing', p);
  document.body.classList.toggle('paused', !p);
  btnPlay.textContent = p ? '暂停' : '继续';
  if (p) { tick = 0; } else if (timer) { clearInterval(timer); timer = null; }
  if (p && !timer) startTimer();
}
function startTimer() {
  if (timer) clearInterval(timer);
  timer = setInterval(function () {
    if (!playing) return;
    tick += STEP;
    var total = INTERVAL * 1000;
    prog.style.width = Math.min(100, tick / total * 100) + '%';
    if (tick >= total) { show(idx + 1); }
  }, STEP);
  window.__t = timer;
}
window.__t = null;
startTimer();
btnPlay.onclick = function () { setPlaying(!playing); };
document.getElementById('btnPrev').onclick = function () { setPlaying(false); show(idx - 1); };
document.getElementById('btnNext').onclick = function () { setPlaying(false); show(idx + 1); };
document.getElementById('btnJump').onclick = function () {
  var v = parseInt(jump.value, 10);
  if (!isNaN(v) && v >= 1 && v <= FRAMES.length) { setPlaying(false); show(v - 1); }
};
document.getElementById('btnFs').onclick = function () {
  if (!document.fullscreenElement) { document.documentElement.requestFullscreen && document.documentElement.requestFullscreen(); }
  else if (document.exitFullscreen) { document.exitFullscreen(); }
};
speed.oninput = function () {
  INTERVAL = parseFloat(speed.value);
  speedv.textContent = INTERVAL.toFixed(1) + 's';
  tick = 0;
};
document.addEventListener('keydown', function (e) {
  if (e.target && e.target.tagName === 'INPUT' && e.target.type === 'number') return;
  if (e.code === 'Space') { e.preventDefault(); setPlaying(!playing); }
  else if (e.code === 'ArrowLeft') { setPlaying(false); show(idx - 1); }
  else if (e.code === 'ArrowRight') { setPlaying(false); show(idx + 1); }
  else if (e.key === 'f' || e.key === 'F') { document.getElementById('btnFs').onclick(); }
});
show(0);
</script>
</body>
</html>
"""


def build_player(frames_png, frame_texts, meta, sid, interval, receiver_url):
    import json as _json
    data_uris = ["data:image/png;base64," + base64.b64encode(p).decode("ascii") for p in frames_png]
    meta_short = {
        "name": meta["name"], "chars": meta["chars"], "raw_len": meta["raw_len"],
        "clen": meta["clen"],
        "sha_short": meta["sha256"][:4] + "…" + meta["sha256"][-4:],
    }
    html = PLAYER_TMPL
    html = html.replace("__SID__", sid)
    html = html.replace("__N__", str(len(frames_png)))
    html = html.replace("__INTERVAL__", ("%.1f" % interval))
    html = html.replace("__URL__", receiver_url)
    html = html.replace("__FRAMES__", _json.dumps(data_uris))
    html = html.replace("__META__", _json.dumps(meta_short, ensure_ascii=False))
    return html


# ============================================================================
# 6. 主流程
# ============================================================================

# 接收页地址（仅用于在终端/页面提示文字中显示，不会发起任何请求）。
# 部署好自己的 receiver.html 后，用环境变量 AIRBRIDGE_RECEIVER 或 --receiver 指定。
DEFAULT_RECEIVER_URL = os.environ.get("AIRBRIDGE_RECEIVER", "https://receiver.example.com/airbridge/")


def human(n):
    if n < 1024:
        return "%d B" % n
    if n < 1024 * 1024:
        return "%.1f KB" % (n / 1024.0)
    return "%.2f MB" % (n / 1024.0 / 1024.0)


def _emit(progress, stage, pct, message):
    if progress:
        try:
            progress(stage, max(0, min(100, int(pct))), message)
        except Exception:
            pass


def generate_single(text, outdir, name, ecc="L", scale=0, progress=None):
    """单张纯文本二维码。返回结果字典；可预期错误抛 AirBridgeError。"""
    data = text.encode("utf-8")
    _emit(progress, "encode", 8, "编码单张二维码…")
    try:
        qr = qr_encode(data, ecc=ecc)
    except ValueError:
        raise AirBridgeError("文本过长（%d 字节，上限 2953 字节）。请关闭“单张模式”，改用多帧轮播。" % len(data))
    scale = scale or auto_scale(qr["size"])
    _emit(progress, "qr", 45, "渲染二维码图像（版本 %d，%dx%d 模块）…" % (qr["version"], qr["size"], qr["size"]))
    png = png_bytes(qr["modules"], scale=scale)
    os.makedirs(outdir, exist_ok=True)
    out_png = os.path.join(outdir, "single.png")
    with open(out_png, "wb") as f:
        f.write(png)
    with open(os.path.join(outdir, "single.txt"), "w", encoding="utf-8", newline="\n") as f:
        f.write(text)
    _emit(progress, "done", 100, "完成")
    return {
        "mode": "single", "outdir": outdir, "name": name,
        "single_png": out_png, "single_bytes": len(png),
        "chars": len(text), "raw_len": len(data),
        "qr_version": qr["version"], "qr_size": qr["size"], "ecc": ecc, "scale": scale,
        "near_limit": len(data) > 1200,
    }


def generate_multi(text, fmt, name, notes, outdir, ecc="L", chunk=1000, scale=0,
                   interval=1.2, receiver=DEFAULT_RECEIVER_URL, write_png=True, progress=None):
    """多帧轮播二维码 + player.html。返回结果字典；可预期错误抛 AirBridgeError。"""
    chunk = max(200, min(int(chunk), 2100))
    interval = max(0.5, min(float(interval), 10.0))
    _emit(progress, "pack", 4, "压缩并分帧…")
    res = build_frames(text, name=name, fmt=fmt, chunk_size=chunk, notes=notes, ecc=ecc)
    frames, sid, meta = res["frames"], res["sid"], res["meta"]
    max_len = max(len(s) for s in frames)
    try:
        ver_preview = qr_encode(("x" * max_len).encode("ascii"), ecc=ecc)
    except ValueError:
        raise AirBridgeError("帧过长（%d 字符），请减小每帧字节数（例如 800）" % max_len)
    scale = scale or auto_scale(ver_preview["size"])

    os.makedirs(outdir, exist_ok=True)
    fdir = os.path.join(outdir, "frames")
    if write_png:
        os.makedirs(fdir, exist_ok=True)

    total = len(frames)
    frames_png = []
    qr_info = None
    last_emit = 0.0
    for i, s in enumerate(frames, 1):
        qr_info = qr_encode(s.encode("ascii"), ecc=ecc, version=ver_preview["version"])
        p = png_bytes(qr_info["modules"], scale=scale)
        frames_png.append(p)
        if write_png:
            with open(os.path.join(fdir, "%04d.png" % i), "wb") as f:
                f.write(p)
        now = time.time()
        if i == total or now - last_emit >= 0.1:
            last_emit = now
            _emit(progress, "qr", 8 + 82.0 * i / total, "生成二维码 %d / %d 帧…" % (i, total))

    _emit(progress, "save", 92, "保存源文本与元信息…")
    with open(os.path.join(outdir, "source.txt"), "w", encoding="utf-8", newline="\n") as f:
        f.write(text)
    with open(os.path.join(outdir, "meta.json"), "w", encoding="utf-8") as f:
        json.dump({"sid": sid, "frames": total, "meta": meta,
                   "ecc": ecc, "qr_version": qr_info["version"],
                   "interval": interval, "chunk": chunk}, f, ensure_ascii=False, indent=2)

    _emit(progress, "player", 95, "组装播放页 player.html…")
    player = build_player(frames_png, frames, meta, sid, interval, receiver)
    phtml = os.path.join(outdir, "player.html")
    with open(phtml, "w", encoding="utf-8", newline="\n") as f:
        f.write(player)

    sha = meta["sha256"]
    result = {
        "mode": "multi", "outdir": outdir, "name": name, "fmt": fmt,
        "sid": sid, "frames": total, "chunk": chunk, "max_len": max_len,
        "meta": meta, "notes": notes,
        "ecc": ecc, "qr_version": qr_info["version"], "qr_size": qr_info["size"], "scale": scale,
        "interval": interval, "sha": sha, "sha_short": sha[:4] + "…" + sha[-4:],
        "est": total * interval,
        "player_path": phtml, "player_bytes": len(player.encode("utf-8")),
        "frames_dir": fdir if write_png else None, "png_count": len(frames_png) if write_png else 0,
    }
    _emit(progress, "done", 100, "完成")
    return result


def main(argv=None):
    ap = argparse.ArgumentParser(
        description="AirBridge 发送端：把文字材料变成屏幕轮播二维码或单张二维码（纯标准库，不联网）",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="示例：\n  python airbridge.py --file 报告.docx\n  python airbridge.py --text \"一段短文本\" --single\n  python airbridge.py --file 说明.md --out out --interval 1.2\n  python webui.py                      # 本地网页界面（推荐，浏览器里上传/录入）")
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--text", help="直接录入的文本")
    g.add_argument("--file", help="文件路径：.txt / .md / .docx（.doc/.pdf 需先转换）")
    ap.add_argument("--out", default="airbridge_out", help="输出目录（默认 ./airbridge_out）")
    ap.add_argument("--name", default=None, help="材料名称（默认取文件名）")
    ap.add_argument("--as-md", action="store_true", help="把 .txt 也按 Markdown 渲染")
    ap.add_argument("--single", action="store_true", help="单张纯文本二维码（≤约 900 汉字，微信直接扫出文字）")
    ap.add_argument("--chunk", type=int, default=1000, help="每帧原始字节数（默认 1000）")
    ap.add_argument("--ecc", default="L", choices=list("LMQH"), help="二维码纠错级别（默认 L）")
    ap.add_argument("--scale", type=int, default=0, help="每个模块的像素数（0=自动）")
    ap.add_argument("--interval", type=float, default=1.2, help="轮播每帧停留秒数（默认 1.2）")
    ap.add_argument("--receiver", default=DEFAULT_RECEIVER_URL, help="接收页地址（仅写入提示文字）")
    ap.add_argument("--no-png", action="store_true", help="不写出 frames/*.png（只留 player.html）")
    ap.add_argument("--print-md", action="store_true", help="把解析后的 Markdown 打印到终端")
    args = ap.parse_args(argv)

    text, fmt, name, notes = load_input(args)

    if args.print_md:
        sys.stdout.write(text)
        sys.stdout.write("\n")

    if not text.strip():
        raise SystemExit("输入内容为空。")

    outdir = os.path.abspath(args.out)
    os.makedirs(outdir, exist_ok=True)

    # ---------- 单张纯文本二维码 ----------
    if args.single:
        try:
            r = generate_single(text, outdir, name, ecc=args.ecc, scale=args.scale)
        except AirBridgeError as e:
            raise SystemExit(str(e))
        print("== AirBridge 单张二维码 ==")
        print("内容      : %s（%d 字 / %d 字节）" % (name, r["chars"], r["raw_len"]))
        print("二维码    : 版本 %d · %dx%d 模块 · 纠错 %s · %d 像素/模块" % (
            r["qr_version"], r["qr_size"], r["qr_size"], r["ecc"], r["scale"]))
        print("产物      : %s（%s）" % (r["single_png"], human(r["single_bytes"])))
        print("用法      : 打开图片放大显示，接收设备用微信/系统相机扫码即可得到纯文本。")
        if r["near_limit"]:
            print("提示      : 当前字节数接近极限，屏上直扫可能挑设备；建议改用默认多帧模式。")
        return 0

    # ---------- 多帧模式 ----------
    try:
        r = generate_multi(text, fmt, name, notes, outdir, ecc=args.ecc, chunk=args.chunk,
                           scale=args.scale, interval=args.interval, receiver=args.receiver,
                           write_png=not args.no_png)
    except AirBridgeError as e:
        raise SystemExit(str(e))

    meta = r["meta"]
    print("== AirBridge 多帧二维码 ==")
    print("材料      : %s（%d 字 / %d 字节，原始格式 %s）" % (name, meta["chars"], meta["raw_len"],
                                                      "Markdown" if fmt == "markdown" else "纯文本"))
    print("压缩      : %s → %s（zlib）" % (human(meta["raw_len"]), human(meta["clen"])))
    print("会话      : %s   帧数：%d 帧   每帧：%d 字节原始负载 / %d 字符" % (
        r["sid"], r["frames"], r["chunk"], r["max_len"]))
    print("二维码    : 版本 %d（%dx%d 模块）· 纠错 %s · %d 像素/模块" % (
        r["qr_version"], r["qr_size"], r["qr_size"], r["ecc"], r["scale"]))
    print("整包校验  : SHA-256 %s" % r["sha"])
    print("对照短码  : %s   ← 接收页校验通过后应显示同一串" % r["sha_short"])
    print("预估耗时  : 约 %.0f 秒（每帧 %.1f 秒，含补扫余量请多留 30%%）" % (r["est"], r["interval"]))
    print("产物      : %s（%s）" % (r["player_path"], human(r["player_bytes"])))
    print("           : %s/frames/ 共 %d 张 PNG（备用）" % (outdir, r["png_count"]))
    if notes:
        print("保真体检  :")
        for n in notes:
            print("           - " + n)
    else:
        print("保真体检  : 未发现需要降级提示的格式项")
    print("下一步    : 双击打开 player.html 并全屏；接收设备打开接收页 %s 对准屏幕扫码。" % args.receiver)
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        sys.exit(130)

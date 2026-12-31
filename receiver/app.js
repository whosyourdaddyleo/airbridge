/* AirBridge receiver logic — pure functions + UI glue.
 * 纯前端、零网络请求：解码、校验、渲染、导出全部在本机浏览器完成。
 * 既可在浏览器以 <script> 运行，也可在 Node 中 require 做单元测试。 */
(function (global) {
  'use strict';

  var hasDOM = typeof document !== 'undefined';
  var AB = {};

  /* ======================================================================
   * 1. 字节 / 编码工具
   * ==================================================================== */
  var _enc = typeof TextEncoder !== 'undefined' ? new TextEncoder() : null;
  var _dec = typeof TextDecoder !== 'undefined' ? new TextDecoder('utf-8') : null;

  function utf8Encode(str) {
    if (_enc) return _enc.encode(str);
    var b = Buffer.from(String(str), 'utf8');
    return new Uint8Array(b.buffer, b.byteOffset, b.byteLength);
  }
  function utf8Decode(u8) {
    if (_dec) return _dec.decode(u8);
    return Buffer.from(u8).toString('utf8');
  }
  function concatU8(list) {
    var total = 0, i;
    for (i = 0; i < list.length; i++) total += list[i].length;
    var out = new Uint8Array(total), off = 0;
    for (i = 0; i < list.length; i++) { out.set(list[i], off); off += list[i].length; }
    return out;
  }
  function hex8(n) { return (n >>> 0).toString(16).padStart(8, '0'); }
  function hexBytes(u8) {
    var s = '';
    for (var i = 0; i < u8.length; i++) s += u8[i].toString(16).padStart(2, '0');
    return s;
  }

  /* ---- CRC32 (与 Python zlib.crc32 完全一致) ---- */
  var CRC_TABLE = (function () {
    var t = new Uint32Array(256);
    for (var n = 0; n < 256; n++) {
      var c = n;
      for (var k = 0; k < 8; k++) c = (c & 1) ? (0xEDB88320 ^ (c >>> 1)) : (c >>> 1);
      t[n] = c >>> 0;
    }
    return t;
  })();
  function crc32Bytes(u8) {
    var c = 0xFFFFFFFF;
    for (var i = 0; i < u8.length; i++) c = CRC_TABLE[(c ^ u8[i]) & 0xFF] ^ (c >>> 8);
    return (c ^ 0xFFFFFFFF) >>> 0;
  }

  /* ---- Base64URL ---- */
  function b64urlToBytes(s) {
    s = String(s).replace(/-/g, '+').replace(/_/g, '/');
    var pad = (4 - (s.length % 4)) % 4;
    var bin = atob(s + '='.repeat(pad));
    var u8 = new Uint8Array(bin.length);
    for (var i = 0; i < bin.length; i++) u8[i] = bin.charCodeAt(i);
    return u8;
  }

  /* ---- SHA-256（优先 SubtleCrypto，降级为纯 JS 实现） ---- */
  var SHA_K = [
    0x428a2f98, 0x71374491, 0xb5c0fbcf, 0xe9b5dba5, 0x3956c25b, 0x59f111f1, 0x923f82a4, 0xab1c5ed5,
    0xd807aa98, 0x12835b01, 0x243185be, 0x550c7dc3, 0x72be5d74, 0x80deb1fe, 0x9bdc06a7, 0xc19bf174,
    0xe49b69c1, 0xefbe4786, 0x0fc19dc6, 0x240ca1cc, 0x2de92c6f, 0x4a7484aa, 0x5cb0a9dc, 0x76f988da,
    0x983e5152, 0xa831c66d, 0xb00327c8, 0xbf597fc7, 0xc6e00bf3, 0xd5a79147, 0x06ca6351, 0x14292967,
    0x27b70a85, 0x2e1b2138, 0x4d2c6dfc, 0x53380d13, 0x650a7354, 0x766a0abb, 0x81c2c92e, 0x92722c85,
    0xa2bfe8a1, 0xa81a664b, 0xc24b8b70, 0xc76c51a3, 0xd192e819, 0xd6990624, 0xf40e3585, 0x106aa070,
    0x19a4c116, 0x1e376c08, 0x2748774c, 0x34b0bcb5, 0x391c0cb3, 0x4ed8aa4a, 0x5b9cca4f, 0x682e6ff3,
    0x748f82ee, 0x78a5636f, 0x84c87814, 0x8cc70208, 0x90befffa, 0xa4506ceb, 0xbef9a3f7, 0xc67178f2
  ];
  function rotr(x, n) { return (x >>> n) | (x << (32 - n)); }
  function sha256HexJS(data) {
    var l = data.length, bitLen = l * 8;
    var padded = new Uint8Array((((l + 9) + 63) >> 6) << 6);
    padded.set(data); padded[l] = 0x80;
    var dv = new DataView(padded.buffer);
    dv.setUint32(padded.length - 8, Math.floor(bitLen / 0x100000000), false);
    dv.setUint32(padded.length - 4, bitLen >>> 0, false);
    var h = [0x6a09e667, 0xbb67ae85, 0x3c6ef372, 0xa54ff53a, 0x510e527f, 0x9b05688c, 0x1f83d9ab, 0x5be0cd19];
    var w = new Uint32Array(64);
    for (var off = 0; off < padded.length; off += 64) {
      var i;
      for (i = 0; i < 16; i++) w[i] = dv.getUint32(off + i * 4, false);
      for (i = 16; i < 64; i++) {
        var s0 = rotr(w[i - 15], 7) ^ rotr(w[i - 15], 18) ^ (w[i - 15] >>> 3);
        var s1 = rotr(w[i - 2], 17) ^ rotr(w[i - 2], 19) ^ (w[i - 2] >>> 10);
        w[i] = (w[i - 16] + s0 + w[i - 7] + s1) >>> 0;
      }
      var a = h[0], b = h[1], c = h[2], d = h[3], e = h[4], f = h[5], g = h[6], hh = h[7];
      for (i = 0; i < 64; i++) {
        var S1 = rotr(e, 6) ^ rotr(e, 11) ^ rotr(e, 25);
        var ch = (e & f) ^ (~e & g);
        var t1 = (hh + S1 + ch + SHA_K[i] + w[i]) >>> 0;
        var S0 = rotr(a, 2) ^ rotr(a, 13) ^ rotr(a, 22);
        var maj = (a & b) ^ (a & c) ^ (b & c);
        var t2 = (S0 + maj) >>> 0;
        hh = g; g = f; f = e; e = (d + t1) >>> 0; d = c; c = b; b = a; a = (t1 + t2) >>> 0;
      }
      h[0] = (h[0] + a) >>> 0; h[1] = (h[1] + b) >>> 0; h[2] = (h[2] + c) >>> 0; h[3] = (h[3] + d) >>> 0;
      h[4] = (h[4] + e) >>> 0; h[5] = (h[5] + f) >>> 0; h[6] = (h[6] + g) >>> 0; h[7] = (h[7] + hh) >>> 0;
    }
    var out = new Uint8Array(32);
    var odv = new DataView(out.buffer);
    for (var k = 0; k < 8; k++) odv.setUint32(k * 4, h[k], false);
    return hexBytes(out);
  }
  async function sha256Hex(u8) {
    if (global.crypto && global.crypto.subtle) {
      try {
        var d = await global.crypto.subtle.digest('SHA-256', u8);
        return hexBytes(new Uint8Array(d));
      } catch (e) { /* 非安全上下文等情况降级 */ }
    }
    return sha256HexJS(u8);
  }

  /* ---- 纯 JS inflate（RFC1951 raw + zlib 包装），离线兜底 ---- */
  function inflateRaw(u8) {
    var bitPos = 0;
    function bits(n) {
      var v = 0;
      for (var i = 0; i < n; i++) {
        var b = (u8[bitPos >> 3] >> (bitPos & 7)) & 1;
        v |= b << i;
        bitPos++;
      }
      return v;
    }
    var out = new Uint8Array(1 << 16), outLen = 0;
    function ensure(n) {
      if (outLen + n <= out.length) return;
      var cap = out.length;
      while (cap < outLen + n) cap *= 2;
      var nx = new Uint8Array(cap);
      nx.set(out.subarray(0, outLen));
      out = nx;
    }
    function buildHuff(lengths) {
      var counts = new Uint16Array(16), i;
      for (i = 0; i < lengths.length; i++) counts[lengths[i]]++;
      counts[0] = 0;
      var offs = new Uint16Array(16), sum = 0;
      for (i = 1; i < 16; i++) { offs[i] = sum; sum += counts[i]; }
      var symbols = new Uint16Array(sum);
      for (i = 0; i < lengths.length; i++) { var l = lengths[i]; if (l) symbols[offs[l]++] = i; }
      return { counts: counts, symbols: symbols };
    }
    function decodeSym(h) {
      var code = 0, first = 0, index = 0;
      for (var len = 1; len <= 15; len++) {
        code |= bits(1);
        var count = h.counts[len];
        if (code - count < first) return h.symbols[index + (code - first)];
        index += count; first += count; first <<= 1; code <<= 1;
      }
      throw new Error('inflate：无效的霍夫曼编码');
    }
    var LBASE = [3, 4, 5, 6, 7, 8, 9, 10, 11, 13, 15, 17, 19, 23, 27, 31, 35, 43, 51, 59, 67, 83, 99, 115, 131, 163, 195, 227, 258];
    var LEXT = [0, 0, 0, 0, 0, 0, 0, 0, 1, 1, 1, 1, 2, 2, 2, 2, 3, 3, 3, 3, 4, 4, 4, 4, 5, 5, 5, 5, 0];
    var DBASE = [1, 2, 3, 4, 5, 7, 9, 13, 17, 25, 33, 49, 65, 97, 129, 193, 257, 385, 513, 769, 1025, 1537, 2049, 3073, 4097, 6145, 8193, 12289, 16385, 24577];
    var DEXT = [0, 0, 0, 0, 1, 1, 2, 2, 3, 3, 4, 4, 5, 5, 6, 6, 7, 7, 8, 8, 9, 9, 10, 10, 11, 11, 12, 12, 13, 13];
    var FIXED_LIT = (function () {
      var l = new Uint8Array(288);
      for (var i = 0; i < 144; i++) l[i] = 8;
      for (i = 144; i < 256; i++) l[i] = 9;
      for (i = 256; i < 280; i++) l[i] = 7;
      for (i = 280; i < 288; i++) l[i] = 8;
      return buildHuff(l);
    })();
    var FIXED_DIST = buildHuff(new Uint8Array(32).fill(5));

    var last = 0;
    while (!last) {
      last = bits(1);
      var type = bits(2);
      if (type === 0) {
        bitPos = (bitPos + 7) & ~7;
        var len = bits(16), nlen = bits(16);
        if ((len ^ 0xFFFF) !== nlen) throw new Error('inflate：存储块长度校验失败');
        ensure(len);
        for (var i = 0; i < len; i++) out[outLen++] = bits(8);
        continue;
      }
      var lit = null, dist = null;
      if (type === 1) {
        lit = FIXED_LIT; dist = FIXED_DIST;
      } else if (type === 2) {
        var hlit = bits(5) + 257, hdist = bits(5) + 1, hclen = bits(4) + 4;
        var order = [16, 17, 18, 0, 8, 7, 9, 6, 10, 5, 11, 4, 12, 3, 13, 2, 14, 1, 15];
        var clLens = new Uint8Array(19);
        for (var c = 0; c < hclen; c++) clLens[order[c]] = bits(3);
        var clHuff = buildHuff(clLens);
        var lens = new Uint8Array(hlit + hdist);
        var idx = 0;
        while (idx < lens.length) {
          var sym = decodeSym(clHuff);
          if (sym < 16) { lens[idx++] = sym; }
          else if (sym === 16) {
            if (idx === 0) throw new Error('inflate：重复码无前值');
            var prev = lens[idx - 1], rep = 3 + bits(2);
            for (var k = 0; k < rep; k++) lens[idx++] = prev;
          } else if (sym === 17) {
            var r17 = 3 + bits(3);
            for (var k17 = 0; k17 < r17; k17++) lens[idx++] = 0;
          } else {
            var r18 = 11 + bits(7);
            for (var k18 = 0; k18 < r18; k18++) lens[idx++] = 0;
          }
          if (idx > lens.length) throw new Error('inflate：码长表越界');
        }
        lit = buildHuff(lens.subarray(0, hlit));
        dist = buildHuff(lens.subarray(hlit));
      } else {
        throw new Error('inflate：非法的块类型');
      }
      for (;;) {
        var s = decodeSym(lit);
        if (s < 256) { ensure(1); out[outLen++] = s; }
        else if (s === 256) break;
        else {
          var li = s - 257;
          if (li >= LBASE.length) throw new Error('inflate：非法长度码');
          var length = LBASE[li] + bits(LEXT[li]);
          var ds = decodeSym(dist);
          if (ds >= DBASE.length) throw new Error('inflate：非法距离码');
          var d = DBASE[ds] + bits(DEXT[ds]);
          if (d > outLen) throw new Error('inflate：距离越界');
          ensure(length);
          for (var m = 0; m < length; m++) { out[outLen] = out[outLen - d]; outLen++; }
        }
      }
    }
    return out.slice(0, outLen);
  }

  async function inflateZlib(u8) {
    if (typeof global.DecompressionStream !== 'undefined' && typeof global.Blob !== 'undefined' && typeof global.Response !== 'undefined') {
      try {
        var stream = new global.Blob([u8]).stream().pipeThrough(new global.DecompressionStream('deflate'));
        var buf = await new global.Response(stream).arrayBuffer();
        return new Uint8Array(buf);
      } catch (e) { /* 降级到内置 inflate */ }
    }
    if (u8.length < 6) throw new Error('压缩数据太短');
    var cmf = u8[0], flg = u8[1];
    if (((cmf << 8) + flg) % 31 !== 0) throw new Error('zlib 头校验失败');
    var off = 2;
    if (flg & 0x20) off += 4;
    return inflateRaw(u8.subarray(off, u8.length - 4));
  }

  /* ======================================================================
   * 2. 帧协议与容器
   * ==================================================================== */
  var FRAME_SRC = 'AB1\\.([2-9A-Z]{5})\\.(\\d+)\\.(\\d+)\\.([0-9a-f]{8})\\.([A-Za-z0-9_-]+)';
  function extractFrames(text) {
    var re = new RegExp(FRAME_SRC, 'g'), out = [], m;
    var s = String(text || '');
    while ((m = re.exec(s))) {
      out.push({ sid: m[1], idx: parseInt(m[2], 10), n: parseInt(m[3], 10), crc: m[4], payload: m[5] });
    }
    return out;
  }

  function Session(sid, n) {
    this.sid = sid;
    this.n = n;
    this.frames = new Map();   // idx -> { payload, bytes }
    this.bad = 0;
    this.conflicts = new Set();
    this.state = 'collecting'; // collecting | assembling | verified | invalid
    this.error = '';
    this.meta = null;
    this.text = '';
    this.sha = '';
    this.fmt = 'markdown';
    this.blocks = null;
    this.previewHtml = '';
    this.clipHtml = '';
    this.uiOpen = false;
    this.createdAt = Date.now();
    this.touchedAt = Date.now();
  }
  Session.prototype.missing = function () {
    var out = [];
    for (var i = 1; i <= this.n; i++) if (!this.frames.has(i)) out.push(i);
    return out;
  };
  Session.prototype.add = function (frame) {
    if (!frame || !frame.sid) return 'ignore';
    if (frame.n !== this.n) {
      this.note = '帧总数不一致：收到 ' + frame.n + '，已记录 ' + this.n;
      return 'ignore';
    }
    if (frame.idx < 1 || frame.idx > frame.n) return 'ignore';
    var payloadBytes = utf8Encode(frame.payload);
    if (hex8(crc32Bytes(payloadBytes)) !== frame.crc) { this.bad++; return 'bad'; }
    var existing = this.frames.get(frame.idx);
    if (existing) {
      if (existing.payload === frame.payload) {
        if (this.conflicts.delete(frame.idx)) return 'resolved';
        return 'dup';
      }
      this.conflicts.add(frame.idx);
      return 'conflict';
    }
    this.frames.set(frame.idx, { payload: frame.payload, bytes: b64urlToBytes(frame.payload) });
    this.touchedAt = Date.now();
    return 'new';
  };

  async function assemble(session) {
    var parts = [], i;
    for (i = 1; i <= session.n; i++) {
      var f = session.frames.get(i);
      if (!f) throw new Error('缺少第 ' + i + ' 帧');
      parts.push(f.bytes);
    }
    var container = concatU8(parts);
    if (container.length < 8) throw new Error('数据长度不足，不是完整容器');
    var magic = String.fromCharCode(container[0], container[1], container[2], container[3]);
    if (magic !== 'AB1C') throw new Error('容器标识不匹配（可能混入了其他分帧包）');
    var dv = new DataView(container.buffer, container.byteOffset, container.byteLength);
    var metaLen = dv.getUint32(4, false);
    if (metaLen <= 0 || 8 + metaLen > container.length) throw new Error('元数据长度异常');
    var meta = JSON.parse(utf8Decode(container.subarray(8, 8 + metaLen)));
    if (!meta || meta.v !== 1) throw new Error('协议版本不支持');
    var comp = container.subarray(8 + metaLen);
    var raw = await inflateZlib(comp);
    if (raw.length !== meta.raw_len) throw new Error('解压后长度与声明不符（' + raw.length + ' ≠ ' + meta.raw_len + '）');
    var sha = await sha256Hex(raw);
    if (sha !== meta.sha256) throw new Error('整包 SHA-256 校验失败，请重新扫描');
    var text = utf8Decode(raw);
    return { meta: meta, text: text, sha: sha, rawLen: raw.length };
  }

  /* ======================================================================
   * 3. Markdown 解析（输出块结构，HTML / Word 两套渲染共用）
   * ==================================================================== */
  function parseMarkdown(md) {
    var src = String(md == null ? '' : md).replace(/\r\n?/g, '\n');
    return parseBlocks(src.split('\n'));
  }

  function splitTableRow(s) {
    s = s.trim();
    var cells = [], cur = '';
    for (var k = 0; k < s.length; k++) {
      var ch = s[k];
      if (ch === '\\' && s[k + 1] === '|') { cur += '\\|'; k++; continue; }
      if (ch === '|') { cells.push(cur); cur = ''; } else { cur += ch; }
    }
    cells.push(cur);
    if (s.charAt(0) === '|') cells.shift();
    if (cells.length && cells[cells.length - 1].trim() === '' && s.charAt(s.length - 1) === '|') cells.pop();
    return cells;
  }

  function parseBlocks(lines) {
    var blocks = [], i = 0;
    while (i < lines.length) {
      var line = lines[i];
      if (!line.trim()) { i++; continue; }

      /* fenced code */
      var m = /^\s{0,3}(`{3,}|~{3,})\s*([\w+.#-]*)\s*$/.exec(line);
      if (m) {
        var fenceCh = m[1].charAt(0), fenceLen = m[1].length, lang = m[2] || '';
        var closeRe = new RegExp('^\\s{0,3}' + (fenceCh === '`' ? '`' : '~') + '{' + fenceLen + ',}\\s*$');
        var buf = [];
        i++;
        while (i < lines.length && !closeRe.test(lines[i])) { buf.push(lines[i]); i++; }
        if (i < lines.length) i++;
        blocks.push({ t: 'code', lang: lang, text: buf.join('\n') });
        continue;
      }

      /* heading */
      m = /^\s{0,3}(#{1,6})\s+(.*?)\s*#*\s*$/.exec(line);
      if (m) {
        blocks.push({ t: 'h', level: m[1].length, inl: parseInline(m[2]) });
        i++;
        continue;
      }

      /* hr */
      if (/^\s{0,3}([-*_])(\s*\1){2,}\s*$/.test(line)) { blocks.push({ t: 'hr' }); i++; continue; }

      /* blockquote */
      if (/^\s{0,3}>/.test(line)) {
        var qb = [];
        while (i < lines.length && /^\s{0,3}>/.test(lines[i])) {
          qb.push(lines[i].replace(/^\s{0,3}>\s?/, ''));
          i++;
        }
        blocks.push({ t: 'quote', blocks: parseBlocks(qb) });
        continue;
      }

      /* table (GFM) */
      if (line.indexOf('|') >= 0 && i + 1 < lines.length &&
          /^\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)*\|?\s*$/.test(lines[i + 1]) && lines[i + 1].indexOf('-') >= 0) {
        var headerCells = splitTableRow(line);
        var sepCells = splitTableRow(lines[i + 1]);
        var aligns = sepCells.map(function (c) {
          var t = c.trim(), l = t.charAt(0) === ':', r = t.charAt(t.length - 1) === ':';
          return (l && r) ? 'center' : (r ? 'right' : (l ? 'left' : ''));
        });
        i += 2;
        var rows = [];
        while (i < lines.length && lines[i].trim() && lines[i].indexOf('|') >= 0) {
          rows.push(splitTableRow(lines[i]).map(function (c) { return parseInline(c.trim()); }));
          i++;
        }
        var ncols = Math.max(headerCells.length, aligns.length);
        rows.forEach(function (r) { while (r.length < ncols) r.push([]); });
        blocks.push({
          t: 'table', ncols: ncols, aligns: aligns,
          header: headerCells.map(function (c) { return parseInline(c.trim()); }), rows: rows
        });
        continue;
      }

      /* list */
      m = /^(\s*)([-*+]|\d+[.)])\s+(.*)$/.exec(line);
      if (m) {
        var items = [], stack = [], listRootOrdered = null, listBaseIndent = null;
        while (i < lines.length) {
          var lm = /^(\s*)([-*+]|\d+[.)])\s+(.*)$/.exec(lines[i]);
          if (!lm) {
            if (lines[i].trim() && /^\s+/.test(lines[i]) && items.length &&
                !/^\s*(#{1,6}\s|>|`{3}|~{3})/.test(lines[i])) {
              items[items.length - 1].text += '\n' + lines[i].trim();
              i++;
              continue;
            }
            // 松散列表：项与项之间隔了空行，若后面仍是列表项则继续同一列表
            if (!lines[i].trim()) {
              var j = i + 1;
              while (j < lines.length && !lines[j].trim()) j++;
              var nm = j < lines.length ? /^(\s*)([-*+]|\d+[.)])\s+/.exec(lines[j]) : null;
              if (nm) {
                var nind = nm[1].replace(/\t/g, '  ').length;
                var nordered = /\d/.test(nm[2]);
                // 顶级列表标记从无序切到有序（或反之）视为新列表，不合并
                if (nind <= listBaseIndent && nordered !== listRootOrdered) break;
                i = j;
                continue;
              }
            }
            break;
          }
          var ind = lm[1].replace(/\t/g, '  ').length;
          while (stack.length && ind < stack[stack.length - 1]) stack.pop();
          if (!stack.length || ind > stack[stack.length - 1]) stack.push(ind);
          var depth = stack.length - 1;
          var ordered = /\d/.test(lm[2]);
          if (items.length === 0) { listBaseIndent = ind; listRootOrdered = ordered; }
          items.push({ depth: depth, ordered: ordered, num: ordered ? parseInt(lm[2], 10) : null, text: lm[3] });
          i++;
        }
        var cnt = {};
        var outItems = items.map(function (it) {
          if (it.ordered) {
            if (it.num === 1 || cnt[it.depth] === undefined) cnt[it.depth] = it.num || 1;
            else cnt[it.depth] = cnt[it.depth] + 1;
            return { depth: it.depth, ordered: true, marker: cnt[it.depth], inl: parseInline(it.text) };
          }
          delete cnt[it.depth];
          return { depth: it.depth, ordered: false, marker: null, inl: parseInline(it.text) };
        });
        blocks.push({ t: 'list', items: outItems });
        continue;
      }

      /* paragraph */
      var pbuf = [line.trim()];
      i++;
      while (i < lines.length && lines[i].trim() &&
             !/^\s{0,3}(#{1,6}\s|>|`{3}|~{3})/.test(lines[i]) &&
             !/^(\s*)([-*+]|\d+[.)])\s+/.test(lines[i]) &&
             !(lines[i].indexOf('|') >= 0 && i + 1 < lines.length && /^\s*\|?\s*:?-{2,}:?\s*\|/.test(lines[i + 1]))) {
        pbuf.push(lines[i].trim());
        i++;
      }
      blocks.push({ t: 'p', inl: parseInline(pbuf.join('\n')) });
    }
    return blocks;
  }

  function parseInline(src) {
    var s = String(src == null ? '' : src);
    var out = [], buf = '', i = 0;
    function flush() { if (buf) { out.push({ t: 'text', v: buf }); buf = ''; } }
    while (i < s.length) {
      var ch = s.charAt(i);
      if (ch === '<') {
        var bm = /^<br\s*\/?>/i.exec(s.slice(i, i + 6));
        if (bm) { flush(); out.push({ t: 'br' }); i += bm[0].length; continue; }
      }
      if (ch === '\\' && i + 1 < s.length && '\\`*_{}[]()#+-.!~|>'.indexOf(s.charAt(i + 1)) >= 0) {
        buf += s.charAt(i + 1); i += 2; continue;
      }
      if (ch === '`') {
        var ce = s.indexOf('`', i + 1);
        if (ce > i) { flush(); out.push({ t: 'code', v: s.slice(i + 1, ce) }); i = ce + 1; continue; }
      }
      if (ch === '!' && s.charAt(i + 1) === '[') {
        var im = /^!\[([^\]]*)\]\(([^)\s]+)(?:\s+"[^"]*")?\)/.exec(s.slice(i));
        if (im) { flush(); out.push({ t: 'img', v: im[1] || '图片', href: im[2] }); i += im[0].length; continue; }
      }
      if (ch === '[') {
        var lm = /^\[([^\]]*)\]\(([^)\s]+)(?:\s+"[^"]*")?\)/.exec(s.slice(i));
        if (lm) { flush(); out.push({ t: 'link', c: parseInline(lm[1]), href: lm[2] }); i += lm[0].length; continue; }
      }
      if (ch === '*' || ch === '_' || ch === '~') {
        var isUnderscore = ch === '_';
        var prevCh = i > 0 ? s.charAt(i - 1) : '';
        if (isUnderscore && /[A-Za-z0-9]/.test(prevCh)) { buf += ch; i++; continue; }
        var defs = ch === '~' ? [['~~', 's']] : [['***', 'bi'], ['**', 'b'], [ch, 'i']];
        var matched = false;
        for (var di = 0; di < defs.length && !matched; di++) {
          var delim = defs[di][0], type = defs[di][1];
          if (s.slice(i, i + delim.length) !== delim) continue;
          var from = i + delim.length;
          for (;;) {
            var j = s.indexOf(delim, from);
            if (j < 0) break;
            var content = s.slice(i + delim.length, j);
            var after = s.charAt(j + delim.length);
            var ok = content.trim().length > 0 && !/^\s/.test(content) && !/\s$/.test(content) &&
                     !(isUnderscore && /[A-Za-z0-9]/.test(after));
            if (ok) {
              flush();
              out.push({ t: type, c: parseInline(content) });
              i = j + delim.length;
              matched = true;
              break;
            }
            from = j + 1;
          }
        }
        if (matched) continue;
        buf += ch; i++; continue;
      }
      buf += ch; i++;
    }
    flush();
    return out;
  }

  function blocksFromPlain(text) {
    var s = String(text == null ? '' : text).replace(/\r\n?/g, '\n');
    var paras = s.split(/\n{2,}/);
    var out = [];
    paras.forEach(function (p) {
      if (!p.trim()) return;
      out.push({ t: 'p', inl: [{ t: 'text', v: p }] });
    });
    return out;
  }

  /* ======================================================================
   * 4. HTML 渲染（预览用 class 样式；剪贴板用内联样式，Word 更认）
   * ==================================================================== */
  function escHtml(s) {
    return String(s == null ? '' : s)
      .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;').replace(/'/g, '&#39;');
  }
  function safeHref(url) {
    var u = String(url || '').trim();
    if (/^(https?:|mailto:)/i.test(u)) return u;
    return null;
  }

  function inlineHtml(tokens) {
    var out = '';
    (tokens || []).forEach(function (tk) {
      if (tk.t === 'text') out += escHtml(tk.v).replace(/\n/g, '<br>');
      else if (tk.t === 'br') out += '<br>';
      else if (tk.t === 'code') out += '<code>' + escHtml(tk.v) + '</code>';
      else if (tk.t === 'b') out += '<strong>' + inlineHtml(tk.c) + '</strong>';
      else if (tk.t === 'i') out += '<em>' + inlineHtml(tk.c) + '</em>';
      else if (tk.t === 's') out += '<del>' + inlineHtml(tk.c) + '</del>';
      else if (tk.t === 'bi') out += '<strong><em>' + inlineHtml(tk.c) + '</em></strong>';
      else if (tk.t === 'link') {
        var href = safeHref(tk.href);
        out += href
          ? '<a href="' + escHtml(href) + '" target="_blank" rel="noopener noreferrer">' + inlineHtml(tk.c) + '</a>'
          : inlineHtml(tk.c);
      } else if (tk.t === 'img') {
        out += '<span class="imgph">[图片：' + escHtml(tk.v) + '（原图未随包传输）]</span>';
      }
    });
    return out;
  }

  function renderBlocksHtml(blocks, forWord) {
    var out = '', W = !!forWord;
    blocks.forEach(function (b) {
      if (b.t === 'h') {
        var st = W ? ' style="font-size:' + ({ 1: 20, 2: 16, 3: 14, 4: 13, 5: 12, 6: 12 }[b.level] || 12) + 'pt;font-weight:bold;margin:12pt 0 6pt"' : '';
        out += '<h' + b.level + st + '>' + inlineHtml(b.inl) + '</h' + b.level + '>';
      } else if (b.t === 'p') {
        var ps = W ? ' style="margin:0 0 6pt;line-height:1.6"' : '';
        out += '<p' + ps + '>' + inlineHtml(b.inl) + '</p>';
      } else if (b.t === 'code') {
        var cs = W ? ' style="font-family:Consolas,monospace;font-size:10pt;background:#f5f5f5;border:1px solid #ddd;padding:6pt;white-space:pre-wrap"' : '';
        var pre = W ? '<div' + cs + '>' : '<pre><code>';
        var post = W ? '</div>' : '</code></pre>';
        out += pre + escHtml(b.text) + post;
      } else if (b.t === 'quote') {
        var qs = W ? ' style="margin:0 0 6pt;padding-left:10pt;border-left:2pt solid #bbb;color:#555"' : '';
        out += '<blockquote' + qs + '>' + renderBlocksHtml(b.blocks, W) + '</blockquote>';
      } else if (b.t === 'hr') {
        out += '<hr>';
      } else if (b.t === 'list') {
        out += renderListHtml(b.items, W);
      } else if (b.t === 'table') {
        out += renderTableHtml(b, W);
      }
    });
    return out;
  }

  function renderListHtml(items, W) {
    var out = '', stack = [];
    items.forEach(function (it) {
      var d = it.depth;
      while (stack.length && stack[stack.length - 1].depth >= d) {
        var top = stack.pop();
        out += '</li></' + (top.ordered ? 'ol' : 'ul') + '>';
      }
      if (!stack.length || stack[stack.length - 1].depth < d) {
        var tag = it.ordered ? 'ol' : 'ul';
        out += '<' + tag + '>';
        stack.push({ depth: d, ordered: it.ordered, first: true });
      }
      var cur = stack[stack.length - 1];
      if (!cur.first) out += '</li>';
      cur.first = false;
      out += '<li>' + inlineHtml(it.inl);
    });
    while (stack.length) {
      var t = stack.pop();
      out += '</li></' + (t.ordered ? 'ol' : 'ul') + '>';
    }
    return out;
  }

  function renderTableHtml(b, W) {
    var out = '<table' + (W ? ' border="1" cellspacing="0" cellpadding="4" style="border-collapse:collapse;width:100%;font-size:10.5pt"' : '') + '><thead><tr>';
    var tdStyle = W ? ' style="border:1px solid #999;padding:4pt 6pt;font-weight:bold;background:#f0f0f0"' : '';
    var tdStyle2 = W ? ' style="border:1px solid #999;padding:4pt 6pt"' : '';
    var ta = function (a) { return a ? ' style="text-align:' + a + '"' : ''; };
    for (var c = 0; c < b.ncols; c++) {
      out += '<th' + (W ? tdStyle : '') + (b.aligns[c] ? ta(b.aligns[c]) : '') + '>' + inlineHtml(b.header[c] || []) + '</th>';
    }
    out += '</tr></thead><tbody>';
    b.rows.forEach(function (r) {
      out += '<tr>';
      for (var c = 0; c < b.ncols; c++) {
        out += '<td' + (W ? tdStyle2 : '') + (b.aligns[c] ? ta(b.aligns[c]) : '') + '>' + inlineHtml(r[c] || []) + '</td>';
      }
      out += '</tr>';
    });
    out += '</tbody></table>';
    return out;
  }

  function mdToHtml(md) { return renderBlocksHtml(parseMarkdown(md), false); }

  /* ======================================================================
   * 5. DOCX 生成（纯 JS：WML + 存储式 ZIP）
   * ==================================================================== */
  function escXml(s) {
    return String(s == null ? '' : s)
      .replace(/[\u0000-\u0008\u000B\u000C\u000E-\u001F]/g, '')
      .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;').replace(/'/g, '&apos;');
  }
  function xmlEscapeAttr(s) { return escXml(s).replace(/\n/g, ' '); }

  var W_NS = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"';

  function wRunText(text, o) {
    o = o || {};
    var rpr = [];
    if (o.font) rpr.push('<w:rFonts w:ascii="' + o.font + '" w:hAnsi="' + o.font + '" w:eastAsia="' + o.font + '" w:cs="' + o.font + '"/>');
    if (o.bold) rpr.push('<w:b/><w:bCs/>');
    if (o.italic) rpr.push('<w:i/><w:iCs/>');
    if (o.strike) rpr.push('<w:strike/>');
    if (o.color) rpr.push('<w:color w:val="' + o.color + '"/>');
    if (o.size) rpr.push('<w:sz w:val="' + o.size + '"/><w:szCs w:val="' + o.size + '"/>');
    if (o.underline) rpr.push('<w:u w:val="single"/>');
    var rprXml = rpr.length ? '<w:rPr>' + rpr.join('') + '</w:rPr>' : '';
    var segs = String(text == null ? '' : text).split('\n');
    var inner = '';
    segs.forEach(function (seg, idx) {
      if (idx > 0) inner += '<w:br/>';
      if (seg) inner += '<w:t xml:space="preserve">' + escXml(seg) + '</w:t>';
    });
    if (!inner) return '';
    return '<w:r>' + rprXml + inner + '</w:r>';
  }

  function wRuns(tokens, base, ctx) {
    var xml = '';
    (tokens || []).forEach(function (tk) {
      if (tk.t === 'text') xml += wRunText(tk.v, base);
      else if (tk.t === 'br') xml += '<w:r><w:br/></w:r>';
      else if (tk.t === 'code') xml += wRunText(tk.v, assign(base, { font: 'Consolas', color: 'A31515', size: 20 }));
      else if (tk.t === 'b') xml += wRuns(tk.c, assign(base, { bold: true }), ctx);
      else if (tk.t === 'i') xml += wRuns(tk.c, assign(base, { italic: true }), ctx);
      else if (tk.t === 's') xml += wRuns(tk.c, assign(base, { strike: true }), ctx);
      else if (tk.t === 'bi') xml += wRuns(tk.c, assign(base, { bold: true, italic: true }), ctx);
      else if (tk.t === 'link') {
        var href = safeHref(tk.href);
        var inner = wRuns(tk.c, assign(base, { color: '0563C1', underline: true }), ctx);
        if (href && ctx) {
          xml += '<w:hyperlink r:id="' + addLinkRel(ctx, href) + '" w:history="1">' + inner + '</w:hyperlink>';
        } else {
          xml += inner;
        }
      }
      else if (tk.t === 'img') xml += wRunText('[图片：' + tk.v + '（原图未随包传输）]', assign(base, { color: '7F7F7F' }));
    });
    return xml;
  }

  function newDocxCtx() { return { nums: [], links: new Map(), linkOrder: [] }; }
  function addNumDef(ctx, ordered) {
    var id = 2 + ctx.nums.length;
    ctx.nums.push({ id: id, ordered: !!ordered });
    return id;
  }
  function addLinkRel(ctx, url) {
    var rid = ctx.links.get(url);
    if (!rid) {
      rid = 'rId' + (10 + ctx.linkOrder.length);
      ctx.links.set(url, rid);
      ctx.linkOrder.push({ rid: rid, url: url });
    }
    return rid;
  }
  function assign(base, extra) {
    var o = {};
    if (base) for (var k in base) o[k] = base[k];
    for (var k2 in extra) o[k2] = extra[k2];
    return o;
  }

  function wPara(inner, pPr) {
    if (!inner) inner = '<w:r><w:t xml:space="preserve"></w:t></w:r>';
    return '<w:p>' + (pPr ? '<w:pPr>' + pPr + '</w:pPr>' : '') + inner + '</w:p>';
  }

  function docxBody(blocks, ctx) {
    var out = '';
    blocks.forEach(function (b) {
      if (b.t === 'h') {
        var lv = Math.min(6, Math.max(1, b.level || 1));
        out += wPara(wRuns(b.inl, null, ctx), '<w:pStyle w:val="Heading' + lv + '"/>');
      } else if (b.t === 'p') {
        out += wPara(wRuns(b.inl, null, ctx), '<w:pStyle w:val="BodyIndent"/>');
      } else if (b.t === 'code') {
        var lines = String(b.text).replace(/\t/g, '    ').split('\n');
        var shade = '<w:shd w:val="clear" w:color="auto" w:fill="F5F6F8"/>';
        var border = '<w:pBdr><w:top w:val="single" w:sz="4" w:space="2" w:color="E1E5EB"/><w:left w:val="single" w:sz="4" w:space="6" w:color="E1E5EB"/><w:bottom w:val="single" w:sz="4" w:space="2" w:color="E1E5EB"/><w:right w:val="single" w:sz="4" w:space="6" w:color="E1E5EB"/></w:pBdr>';
        lines.forEach(function (ln, idx) {
          var isFirst = idx === 0, isLast = idx === lines.length - 1;
          var ppr = '<w:pStyle w:val="CodeBlock"/><w:spacing w:before="' + (isFirst ? 80 : 0) + '" w:after="' + (isLast ? 120 : 0) + '" w:line="240" w:lineRule="auto"/>' + shade +
                    (isFirst || isLast ? border : '<w:pBdr><w:left w:val="single" w:sz="4" w:space="6" w:color="E1E5EB"/><w:right w:val="single" w:sz="4" w:space="6" w:color="E1E5EB"/></w:pBdr>');
          out += wPara(wRunText(ln, { font: 'Consolas', size: 19, color: '1F2937' }), ppr);
        });
        if (!lines.length) out += wPara(wRunText(' ', { font: 'Consolas', size: 19 }), '<w:pStyle w:val="CodeBlock"/>');
      } else if (b.t === 'quote') {
        out += docxBodyQuote(b.blocks, ctx);
      } else if (b.t === 'hr') {
        out += wPara('', '<w:pBdr><w:bottom w:val="single" w:sz="6" w:space="1" w:color="BFBFBF"/></w:pBdr><w:spacing w:before="120" w:after="120"/>');
      } else if (b.t === 'list') {
        // 每个列表块分配独立的 numId（无序/有序各一个），保证有序列表从 1 重新计数
        var bulletId = addNumDef(ctx, false);
        var orderedId = addNumDef(ctx, true);
        b.items.forEach(function (it) {
          var numId = it.ordered ? orderedId : bulletId;
          var ppr = '<w:pStyle w:val="ListPara"/><w:numPr><w:ilvl w:val="' + Math.min(5, it.depth) + '"/><w:numId w:val="' + numId + '"/></w:numPr>' +
                    '<w:spacing w:before="30" w:after="30" w:line="300" w:lineRule="auto"/>';
          out += wPara(wRuns(it.inl, null, ctx), ppr);
        });
      } else if (b.t === 'table') {
        out += docxTable(b, ctx);
      }
    });
    return out;
  }

  function docxBodyQuote(blocks, ctx) {
    var out = '';
    blocks.forEach(function (b) {
      if (b.t === 'p') out += wPara(wRuns(b.inl, { color: '4B5563', italic: false }, ctx), '<w:pStyle w:val="Quote"/>');
      else if (b.t === 'h') out += wPara(wRuns(b.inl, { color: '4B5563' }, ctx), '<w:pStyle w:val="Quote"/>');
      else if (b.t === 'code') out += wPara(wRunText(b.text, { font: 'Consolas', size: 19, color: '4B5563' }), '<w:pStyle w:val="Quote"/>');
      else if (b.t === 'list') b.items.forEach(function (it) { out += wPara(wRunText((it.ordered ? it.marker + '. ' : '•  ')) + wRuns(it.inl, { color: '4B5563' }, ctx), '<w:pStyle w:val="Quote"/>'); });
      else if (b.t === 'quote') out += docxBodyQuote(b.blocks, ctx);
    });
    return out;
  }

  function docxTable(b, ctx) {
    var ncols = b.ncols || 1;
    var total = 9026;
    var colW = Math.floor(total / ncols);
    var xml = '<w:tbl><w:tblPr><w:tblW w:w="' + total + '" w:type="dxa"/><w:tblLayout w:type="autofit"/>' +
      '<w:tblBorders>' +
      '<w:top w:val="single" w:sz="4" w:space="0" w:color="A6A6A6"/>' +
      '<w:left w:val="single" w:sz="4" w:space="0" w:color="A6A6A6"/>' +
      '<w:bottom w:val="single" w:sz="4" w:space="0" w:color="A6A6A6"/>' +
      '<w:right w:val="single" w:sz="4" w:space="0" w:color="A6A6A6"/>' +
      '<w:insideH w:val="single" w:sz="4" w:space="0" w:color="A6A6A6"/>' +
      '<w:insideV w:val="single" w:sz="4" w:space="0" w:color="A6A6A6"/>' +
      '</w:tblBorders>' +
      '<w:tblCellMar><w:top w:w="60" w:type="dxa"/><w:left w:w="100" w:type="dxa"/><w:bottom w:w="60" w:type="dxa"/><w:right w:w="100" w:type="dxa"/></w:tblCellMar>' +
      '</w:tblPr><w:tblGrid>';
    for (var c = 0; c < ncols; c++) xml += '<w:gridCol w:w="' + colW + '"/>';
    xml += '</w:tblGrid>';
    function cell(tokens, isHead, align) {
      var tcpr = '<w:tcW w:w="' + colW + '" w:type="dxa"/>' + (isHead ? '<w:shd w:val="clear" w:color="auto" w:fill="F2F4F7"/>' : '') + '<w:vAlign w:val="center"/>';
      var jc = align === 'center' ? '<w:jc w:val="center"/>' : (align === 'right' ? '<w:jc w:val="right"/>' : '');
      var ppr = '<w:spacing w:before="20" w:after="20" w:line="260" w:lineRule="auto"/>' + jc;
      var runs = wRuns(tokens, isHead ? { bold: true } : null, ctx);
      return '<w:tc><w:tcPr>' + tcpr + '</w:tcPr>' + wPara(runs, ppr) + '</w:tc>';
    }
    xml += '<w:tr><w:trPr><w:tblHeader/><w:cantSplit/></w:trPr>';
    for (var h = 0; h < ncols; h++) xml += cell(b.header[h] || [], true, b.aligns[h]);
    xml += '</w:tr>';
    b.rows.forEach(function (r) {
      xml += '<w:tr><w:trPr><w:cantSplit/></w:trPr>';
      for (var i = 0; i < ncols; i++) xml += cell(r[i] || [], false, b.aligns[i]);
      xml += '</w:tr>';
    });
    xml += '</w:tbl>';
    // 表格后补一个空段，避免两个表格粘连
    return xml + wPara('', '<w:spacing w:before="0" w:after="60" w:line="240" w:lineRule="auto"/>');
  }

  function zipStore(files) {
    var chunks = [], central = [], offset = 0, i;
    var now = new Date();
    var dosTime = ((now.getHours() << 11) | (now.getMinutes() << 5) | (now.getSeconds() >> 1)) & 0xFFFF;
    var dosDate = (((now.getFullYear() - 1980) << 9) | ((now.getMonth() + 1) << 5) | now.getDate()) & 0xFFFF;
    var u16 = function (v) { return [v & 0xFF, (v >>> 8) & 0xFF]; };
    var u32 = function (v) { return [v & 0xFF, (v >>> 8) & 0xFF, (v >>> 16) & 0xFF, (v >>> 24) & 0xFF]; };
    for (i = 0; i < files.length; i++) {
      var nameB = utf8Encode(files[i].name);
      var data = typeof files[i].data === 'string' ? utf8Encode(files[i].data) : files[i].data;
      var crc = crc32Bytes(data);
      var lh = [].concat(
        u32(0x04034b50), u16(20), u16(0x0800), u16(0), u16(dosTime), u16(dosDate),
        u32(crc), u32(data.length), u32(data.length), u16(nameB.length), u16(0)
      );
      chunks.push(new Uint8Array(lh), nameB, data);
      var cd = [].concat(
        u32(0x02014b50), u16(20), u16(20), u16(0x0800), u16(0), u16(dosTime), u16(dosDate),
        u32(crc), u32(data.length), u32(data.length), u16(nameB.length), u16(0), u16(0),
        u16(0), u16(0), u32(0), u32(offset)
      );
      central.push(new Uint8Array(cd), nameB);
      offset += 30 + nameB.length + data.length;
    }
    var cdBuf = concatU8(central);
    var eocd = new Uint8Array([].concat(
      u32(0x06054b50), u16(0), u16(0), u16(files.length), u16(files.length),
      u32(cdBuf.length), u32(offset), u16(0)
    ));
    return concatU8(chunks.concat([cdBuf, eocd]));
  }

  var STYLES_XML = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n' +
    '<w:styles ' + W_NS + '>' +
    '<w:docDefaults><w:rPrDefault><w:rPr><w:rFonts w:ascii="Times New Roman" w:hAnsi="Times New Roman" w:eastAsia="宋体" w:cs="Times New Roman"/><w:sz w:val="24"/><w:szCs w:val="24"/><w:lang w:val="en-US" w:eastAsia="zh-CN" w:bidi="ar-SA"/></w:rPr></w:rPrDefault>' +
    '<w:pPrDefault><w:pPr><w:spacing w:before="0" w:after="60" w:line="320" w:lineRule="auto"/></w:pPr></w:pPrDefault></w:docDefaults>' +
    '<w:style w:type="paragraph" w:default="1" w:styleId="Normal"><w:name w:val="Normal"/><w:qFormat/></w:style>' +
    headingStyle(1, 36, '280', '160') + headingStyle(2, 32, '240', '120') + headingStyle(3, 28, '200', '100') +
    headingStyle(4, 26, '160', '80') + headingStyle(5, 24, '140', '60') + headingStyle(6, 24, '120', '60') +
    '<w:style w:type="paragraph" w:styleId="BodyIndent"><w:name w:val="Body Indent"/><w:basedOn w:val="Normal"/><w:qFormat/>' +
    '<w:pPr><w:spacing w:before="0" w:after="80" w:line="340" w:lineRule="auto"/><w:ind w:firstLineChars="200" w:firstLine="480"/><w:jc w:val="both"/></w:pPr></w:style>' +
    '<w:style w:type="paragraph" w:styleId="Quote"><w:name w:val="Quote"/><w:basedOn w:val="Normal"/>' +
    '<w:pPr><w:pBdr><w:left w:val="single" w:sz="18" w:space="8" w:color="CBD5E1"/></w:pBdr><w:shd w:val="clear" w:color="auto" w:fill="F8FAFC"/><w:spacing w:before="60" w:after="60" w:line="300" w:lineRule="auto"/><w:ind w:left="420" w:right="240"/></w:pPr>' +
    '<w:rPr><w:color w:val="475467"/></w:rPr></w:style>' +
    '<w:style w:type="paragraph" w:styleId="CodeBlock"><w:name w:val="Code Block"/><w:basedOn w:val="Normal"/>' +
    '<w:pPr><w:wordWrap w:val="0"/><w:spacing w:before="0" w:after="0" w:line="240" w:lineRule="auto"/><w:ind w:left="120" w:right="120"/></w:pPr>' +
    '<w:rPr><w:rFonts w:ascii="Consolas" w:hAnsi="Consolas" w:eastAsia="等线" w:cs="Consolas"/><w:sz w:val="19"/><w:szCs w:val="19"/></w:rPr></w:style>' +
    '<w:style w:type="paragraph" w:styleId="ListPara"><w:name w:val="List Paragraph"/><w:basedOn w:val="Normal"/><w:qFormat/>' +
    '<w:pPr><w:spacing w:before="30" w:after="30" w:line="300" w:lineRule="auto"/><w:jc w:val="both"/></w:pPr></w:style>' +
    '<w:style w:type="character" w:styleId="Hyperlink"><w:name w:val="Hyperlink"/><w:rPr><w:color w:val="0563C1"/><w:u w:val="single"/></w:rPr></w:style>' +
    '</w:styles>';

  function headingStyle(level, halfPt, before, after) {
    return '<w:style w:type="paragraph" w:styleId="Heading' + level + '"><w:name w:val="heading ' + level + '"/>' +
      '<w:basedOn w:val="Normal"/><w:next w:val="Normal"/><w:qFormat/>' +
      '<w:pPr><w:keepNext/><w:keepLines/><w:spacing w:before="' + before + '" w:after="' + after + '" w:line="280" w:lineRule="auto"/><w:outlineLvl w:val="' + (level - 1) + '"/></w:pPr>' +
      '<w:rPr><w:rFonts w:ascii="Arial" w:hAnsi="Arial" w:eastAsia="黑体" w:cs="Arial"/><w:b/><w:bCs/><w:sz w:val="' + halfPt + '"/><w:szCs w:val="' + halfPt + '"/></w:rPr></w:style>';
  }

  /* 列表编号定义：abstractNum 0 = 无序（•），1 = 有序（1. 2. 3.），支持 6 级缩进 */
  function numberingXml(ctx) {
    var out = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n<w:numbering ' + W_NS + '>';
    out += '<w:abstractNum w:abstractNumId="0"><w:multiLevelType w:val="hybridMultilevel"/>';
    for (var lv = 0; lv < 6; lv++) {
      var left = 420 * (lv + 1);
      out += '<w:lvl w:ilvl="' + lv + '"><w:start w:val="1"/><w:numFmt w:val="bullet"/><w:lvlText w:val="•"/>' +
        '<w:lvlJc w:val="left"/><w:pPr><w:ind w:left="' + left + '" w:hanging="420"/></w:pPr>' +
        '<w:rPr><w:rFonts w:ascii="Arial" w:hAnsi="Arial" w:eastAsia="Arial" w:hint="default"/></w:rPr></w:lvl>';
    }
    out += '</w:abstractNum>';
    out += '<w:abstractNum w:abstractNumId="1"><w:multiLevelType w:val="hybridMultilevel"/>';
    for (var lv2 = 0; lv2 < 6; lv2++) {
      var left2 = 420 * (lv2 + 1);
      out += '<w:lvl w:ilvl="' + lv2 + '"><w:start w:val="1"/><w:numFmt w:val="decimal"/><w:lvlText w:val="%' + (lv2 + 1) + '."/>' +
        '<w:lvlJc w:val="left"/><w:pPr><w:ind w:left="' + left2 + '" w:hanging="420"/></w:pPr>' +
        '<w:rPr><w:rFonts w:ascii="Arial" w:hAnsi="Arial" w:hint="default"/></w:rPr></w:lvl>';
    }
    out += '</w:abstractNum>';
    ctx.nums.forEach(function (n) {
      out += '<w:num w:numId="' + n.id + '"><w:abstractNumId w:val="' + (n.ordered ? 1 : 0) + '"/></w:num>';
    });
    out += '</w:numbering>';
    return out;
  }

  function buildDocx(blocks, meta) {
    meta = meta || {};
    var title = meta.name || '材料';
    var nowIso = new Date().toISOString().replace(/\.\d+Z$/, 'Z');
    var ctx = newDocxCtx();
    var bodyXml = docxBody(blocks, ctx);
    var documentXml = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n' +
      '<w:document ' + W_NS + '><w:body>' + bodyXml +
      '<w:sectPr><w:pgSz w:w="11906" w:h="16838"/><w:pgMar w:top="1440" w:right="1418" w:bottom="1440" w:left="1418" w:header="851" w:footer="992" w:gutter="0"/><w:cols w:space="425"/><w:docGrid w:type="lines" w:linePitch="312"/></w:sectPr>' +
      '</w:body></w:document>';

    var contentTypes = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n' +
      '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">' +
      '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>' +
      '<Default Extension="xml" ContentType="application/xml"/>' +
      '<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>' +
      '<Override PartName="/word/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.styles+xml"/>' +
      '<Override PartName="/word/numbering.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.numbering+xml"/>' +
      '<Override PartName="/docProps/core.xml" ContentType="application/vnd.openxmlformats-package.core-properties+xml"/>' +
      '<Override PartName="/docProps/app.xml" ContentType="application/vnd.openxmlformats-officedocument.extended-properties+xml"/>' +
      '</Types>';

    var rels = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n' +
      '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">' +
      '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/>' +
      '<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/package/2006/relationships/metadata/core-properties" Target="docProps/core.xml"/>' +
      '<Relationship Id="rId3" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/extended-properties" Target="docProps/app.xml"/>' +
      '</Relationships>';

    var docRels = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n' +
      '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">' +
      '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/>' +
      '<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/numbering" Target="numbering.xml"/>';
    ctx.linkOrder.forEach(function (lk) {
      docRels += '<Relationship Id="' + lk.rid + '" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/hyperlink" Target="' + escXml(lk.url) + '" TargetMode="External"/>';
    });
    docRels += '</Relationships>';

    var core = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n' +
      '<cp:coreProperties xmlns:cp="http://schemas.openxmlformats.org/package/2006/metadata/core-properties" xmlns:dc="http://purl.org/dc/elements/1.1/" xmlns:dcterms="http://purl.org/dc/terms/" xmlns:dcmitype="http://purl.org/dc/dcmitype/" xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">' +
      '<dc:title>' + escXml(title) + '</dc:title><dc:creator>AirBridge</dc:creator><cp:lastModifiedBy>AirBridge</cp:lastModifiedBy>' +
      '<dcterms:created xsi:type="dcterms:W3CDTF">' + nowIso + '</dcterms:created><dcterms:modified xsi:type="dcterms:W3CDTF">' + nowIso + '</dcterms:modified>' +
      '</cp:coreProperties>';

    var app = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n' +
      '<Properties xmlns="http://schemas.openxmlformats.org/officeDocument/2006/extended-properties" xmlns:vt="http://schemas.openxmlformats.org/officeDocument/2006/docPropsVTypes">' +
      '<Application>AirBridge Receiver</Application></Properties>';

    return zipStore([
      { name: '[Content_Types].xml', data: contentTypes },
      { name: '_rels/.rels', data: rels },
      { name: 'word/document.xml', data: documentXml },
      { name: 'word/styles.xml', data: STYLES_XML },
      { name: 'word/numbering.xml', data: numberingXml(ctx) },
      { name: 'word/_rels/document.xml.rels', data: docRels },
      { name: 'docProps/core.xml', data: core },
      { name: 'docProps/app.xml', data: app }
    ]);
  }

  /* ======================================================================
   * 6. 导出接口
   * ==================================================================== */
  AB.crc32Bytes = crc32Bytes;
  AB.hex8 = hex8;
  AB.utf8Encode = utf8Encode;
  AB.utf8Decode = utf8Decode;
  AB.b64urlToBytes = b64urlToBytes;
  AB.sha256Hex = sha256Hex;
  AB.sha256HexJS = sha256HexJS;
  AB.inflateRaw = inflateRaw;
  AB.inflateZlib = inflateZlib;
  AB.extractFrames = extractFrames;
  AB.Session = Session;
  AB.assemble = assemble;
  AB.parseMarkdown = parseMarkdown;
  AB.parseInline = parseInline;
  AB.blocksFromPlain = blocksFromPlain;
  AB.mdToHtml = mdToHtml;
  AB.renderBlocksHtml = renderBlocksHtml;
  AB.escHtml = escHtml;
  AB.escXml = escXml;
  AB.buildDocx = buildDocx;
  AB.zipStore = zipStore;
  global.AirBridge = AB;

  if (typeof module !== 'undefined' && module.exports) module.exports = AB;
  if (!hasDOM) return;

  /* ======================================================================
   * 7. 浏览器 UI
   * ==================================================================== */
  var els = {}, state = {
    sessions: new Map(), order: [], scanning: false, paused: false,
    stream: null, facing: 'environment', mode: null, detector: null,
    timer: null, canvas: null, ctx2d: null, actx: null, toastTimer: null,
    lastBrief: { text: '', at: 0 }, lastNonFrame: ''
  };

  function $(id) { return document.getElementById(id); }

  function init() {
    ['video', 'camCover', 'coverBig', 'coverSmall', 'reticle', 'liveTag', 'liveTxt', 'camCount',
     'btnStart', 'btnPause', 'btnFlip', 'engineLine', 'engineName', 'pasteBox', 'pasteInput', 'btnPaste',
     'pasteMsg', 'sessions', 'sessCount', 'emptyHint', 'toast', 'printArea'].forEach(function (id) { els[id] = $(id); });

    els.btnStart.addEventListener('click', function () { if (state.scanning) stopCamera(); else startCamera(); });
    els.btnPause.addEventListener('click', function () { if (state.scanning) setPaused(!state.paused); });
    els.btnFlip.addEventListener('click', function () {
      state.facing = state.facing === 'environment' ? 'user' : 'environment';
      if (state.scanning) startCamera(); else toast('已切换到' + (state.facing === 'environment' ? '后置' : '前置') + '镜头');
    });
    els.btnPaste.addEventListener('click', handlePaste);
    els.sessions.addEventListener('click', handleSessionClick);

    if (!global.isSecureContext) {
      els.coverBig.textContent = '当前页面不是 HTTPS，浏览器会拒绝摄像头权限';
      els.coverSmall.textContent = '请改用 https:// 地址打开本页；也可以展开下方「粘贴帧文本」，用微信/相机逐帧扫码后手动粘贴。';
      els.btnStart.disabled = true;
    } else if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
      els.coverBig.textContent = '当前浏览器不支持调用摄像头';
      els.coverSmall.textContent = '请换用 Chrome / Edge / Safari 较新版本，或展开下方「粘贴帧文本」手动粘贴。';
      els.btnStart.disabled = true;
    }
    els.engineName.textContent = detectEngineLabel();
    renderSessions();
    setInterval(function () { /* 轻量刷新无操作，界面由事件驱动 */ }, 60000);
  }

  function detectEngineLabel() {
    if ('BarcodeDetector' in global) return '系统 BarcodeDetector（优先）+ 内置 jsQR 兜底';
    return '内置 jsQR（离线解码）';
  }

  /* ---- toast ---- */
  function toast(text, kind) {
    if (!els.toast) return;
    els.toast.textContent = text;
    els.toast.className = 'toast show' + (kind === 'err' ? ' err' : (kind === 'ok' ? ' ok' : ''));
    clearTimeout(state.toastTimer);
    state.toastTimer = setTimeout(function () { els.toast.className = 'toast'; }, 3000);
  }
  function toastBrief(text, kind) {
    var now = Date.now();
    if (text === state.lastBrief.text && now - state.lastBrief.at < 3500) return;
    state.lastBrief = { text: text, at: now };
    toast(text, kind);
  }

  /* ---- 摄像头 ---- */
  async function startCamera() {
    if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
      toast('当前浏览器不支持摄像头调用，请改用粘贴模式', 'err');
      return;
    }
    stopCamera();
    try {
      state.stream = await navigator.mediaDevices.getUserMedia({
        audio: false,
        video: { facingMode: { ideal: state.facing }, width: { ideal: 1920 }, height: { ideal: 1080 } }
      });
    } catch (err) {
      var name = err && err.name;
      if (name === 'NotAllowedError' || name === 'SecurityError') toast('摄像头权限被拒绝：请在地址栏的站点设置中允许摄像头后重试', 'err');
      else if (name === 'NotFoundError' || name === 'OverconstrainedError') toast('没有找到可用的摄像头', 'err');
      else if (name === 'NotReadableError') toast('摄像头被其它应用占用，请关闭后重试', 'err');
      else toast('无法开启摄像头：' + (err && err.message ? err.message : name), 'err');
      return;
    }
    try { els.video.srcObject = state.stream; await els.video.play(); } catch (e) { /* autoplay 兜底 */ }
    await setupDetector();
    state.scanning = true;
    state.paused = false;
    els.camCover.classList.add('hide');
    els.reticle.classList.add('on');
    els.liveTag.classList.remove('hide');
    els.liveTag.classList.remove('paused');
    els.liveTxt.textContent = '取景中';
    els.btnStart.textContent = '停止扫码';
    els.btnStart.classList.remove('primary');
    els.btnPause.hidden = false;
    els.btnPause.textContent = '暂停';
    els.btnFlip.hidden = false;
    scheduleTick();
  }

  function stopCamera() {
    clearTimeout(state.timer);
    state.timer = null;
    state.scanning = false;
    state.paused = false;
    if (state.stream) {
      try { state.stream.getTracks().forEach(function (t) { t.stop(); }); } catch (e) { }
      state.stream = null;
    }
    if (els.video) { try { els.video.srcObject = null; } catch (e) { } }
    if (!els.camCover) return;
    els.camCover.classList.remove('hide');
    els.reticle.classList.remove('on');
    els.liveTag.classList.add('hide');
    els.btnStart.textContent = '开启摄像头扫码';
    els.btnStart.classList.add('primary');
    els.btnPause.hidden = true;
    els.btnFlip.hidden = true;
  }

  async function setupDetector() {
    state.detector = null;
    state.mode = 'jsqr';
    if ('BarcodeDetector' in global) {
      try {
        var fmts = await global.BarcodeDetector.getSupportedFormats();
        if (fmts && fmts.indexOf('qr_code') >= 0) {
          state.detector = new global.BarcodeDetector({ formats: ['qr_code'] });
          state.mode = 'barcode';
        }
      } catch (e) { /* 降级 jsQR */ }
    }
    els.engineName.textContent = state.mode === 'barcode' ? '系统 BarcodeDetector（原生）' : '内置 jsQR（离线）';
  }

  function setPaused(p) {
    state.paused = p;
    els.liveTag.classList.toggle('paused', p);
    els.liveTxt.textContent = p ? '已暂停' : '取景中';
    els.btnPause.textContent = p ? '继续扫码' : '暂停';
    if (!p) scheduleTick();
  }

  function scheduleTick() {
    if (!state.scanning || state.paused) return;
    clearTimeout(state.timer);
    state.timer = setTimeout(tick, state.mode === 'barcode' ? 110 : 50);
  }

  async function tick() {
    state.timer = null;
    if (!state.scanning || state.paused) return;
    var text = null;
    try {
      if (state.mode === 'barcode' && state.detector) {
        var codes = await state.detector.detect(els.video);
        for (var i = 0; i < codes.length; i++) { if (codes[i] && codes[i].rawValue) { text = codes[i].rawValue; break; } }
      } else {
        text = scanWithJsqr();
      }
    } catch (e) { /* 单帧识别异常忽略，继续下一轮 */ }
    if (text) onScanText(text);
    scheduleTick();
  }

  function scanWithJsqr() {
    var v = els.video;
    var vw = v.videoWidth, vh = v.videoHeight;
    if (!vw || !vh || v.readyState < 2) return null;
    var maxW = 1920, cw = vw, ch = vh;
    if (vw > maxW) { cw = maxW; ch = Math.round(vh * maxW / vw); }
    if (!state.canvas) state.canvas = document.createElement('canvas');
    var cv = state.canvas;
    if (cv.width !== cw || cv.height !== ch) { cv.width = cw; cv.height = ch; }
    if (!state.ctx2d) state.ctx2d = cv.getContext('2d', { willReadFrequently: true });
    state.ctx2d.drawImage(v, 0, 0, cw, ch);
    var img = state.ctx2d.getImageData(0, 0, cw, ch);
    var jsQR = typeof global.jsQR === 'function' ? global.jsQR : (global.jsQR && global.jsQR.default);
    if (!jsQR) return null;
    var res = jsQR(img.data, cw, ch, { inversionAttempts: 'dontInvert' });
    return res ? res.data : null;
  }

  function onScanText(raw) {
    var frames = extractFrames(raw || '');
    if (!frames.length) {
      var t = String(raw || '').trim();
      if (t && t !== state.lastNonFrame) {
        state.lastNonFrame = t;
        toastBrief('扫到普通二维码文本（' + t.length + ' 字），不是 AirBridge 分帧；短文本请直接用微信扫', 'err');
      }
      return;
    }
    var sawConflict = false, sawBad = false, sawGood = false;
    frames.forEach(function (f) {
      var r = addFrame(f);
      if (r === 'new' || r === 'resolved') sawGood = true;
      else if (r === 'conflict') sawConflict = true;
      else if (r === 'bad') sawBad = true;
    });
    if (sawConflict) toastBrief('帧号冲突：同一帧出现两份不同内容，请重新扫描该帧', 'err');
    else if (sawBad) toastBrief('扫到一帧但 CRC 校验失败，已丢弃', 'err');
    if (sawGood || sawConflict || sawBad) renderSessions();
  }

  function addFrame(frame) {
    var s = state.sessions.get(frame.sid);
    if (!s) {
      s = new Session(frame.sid, frame.n);
      state.sessions.set(frame.sid, s);
      state.order.push(frame.sid);
    }
    var r = s.add(frame);
    if (r === 'new' || r === 'resolved' || r === 'conflict') {
      s.touchedAt = Date.now();
      checkComplete(s);
    }
    return r;
  }

  function checkComplete(s) {
    if (s.state !== 'collecting') return;
    if (s.n > 0 && s.frames.size === s.n && s.conflicts.size === 0) runAssemble(s);
  }

  async function runAssemble(s) {
    s.state = 'assembling';
    s.error = '';
    renderSessions();
    try {
      var out = await assemble(s);
      s.meta = out.meta;
      s.text = out.text;
      s.sha = out.sha;
      s.fmt = out.meta.fmt === 'markdown' ? 'markdown' : 'text';
      s.blocks = s.fmt === 'markdown' ? parseMarkdown(s.text) : blocksFromPlain(s.text);
      s.previewHtml = renderBlocksHtml(s.blocks, false);
      s.clipHtml = renderBlocksHtml(s.blocks, true);
      s.state = 'verified';
      s.uiOpen = true;
      onVerified(s);
    } catch (err) {
      s.state = 'invalid';
      s.error = (err && err.message) ? err.message : String(err);
      toast('校验失败：' + s.error, 'err');
    }
    renderSessions();
  }

  function onVerified(s) {
    try {
      if (navigator.vibrate) navigator.vibrate([50, 40, 80]);
      beep(true);
    } catch (e) { }
    if (state.scanning && !state.paused) setPaused(true);
    toast('「' + ((s.meta && s.meta.name) || s.sid) + '」已收齐并通过校验，可导出', 'ok');
  }

  function beep(ok) {
    try {
      var AC = global.AudioContext || global.webkitAudioContext;
      if (!AC) return;
      if (!state.actx) state.actx = new AC();
      var actx = state.actx, t = actx.currentTime;
      var play = function (freq, at, dur) {
        var o = actx.createOscillator(), g = actx.createGain();
        o.type = 'sine';
        o.frequency.setValueAtTime(freq, t + at);
        g.gain.setValueAtTime(0.0001, t + at);
        g.gain.exponentialRampToValueAtTime(ok ? 0.14 : 0.1, t + at + 0.02);
        g.gain.exponentialRampToValueAtTime(0.0001, t + at + dur);
        o.connect(g); g.connect(actx.destination);
        o.start(t + at); o.stop(t + at + dur + 0.02);
      };
      if (ok) { play(880, 0, 0.16); play(1318.5, 0.13, 0.22); }
      else { play(320, 0, 0.2); }
    } catch (e) { }
  }

  /* ---- 粘贴模式 ---- */
  function handlePaste() {
    var raw = els.pasteInput.value || '';
    var tokens = raw.split(/\s+/).filter(Boolean);
    var stats = { parsed: 0, 'new': 0, dup: 0, bad: 0, conflict: 0, resolved: 0, ignore: 0 };
    tokens.forEach(function (tk) {
      var frames = extractFrames(tk);
      frames.forEach(function (f) {
        stats.parsed++;
        var r = addFrame(f);
        if (stats[r] === undefined) stats[r] = 0;
        stats[r]++;
      });
    });
    if (!stats.parsed) {
      els.pasteMsg.textContent = '没有识别到合法的帧文本（每行应以 AB1. 开头）';
      return;
    }
    els.pasteInput.value = '';
    renderSessions();
    els.pasteMsg.textContent = '已解析 ' + stats.parsed + ' 条：新增 ' + stats['new'] + '，重复 ' + stats.dup +
      (stats.bad ? '，坏帧 ' + stats.bad : '') + (stats.conflict ? '，冲突 ' + stats.conflict : '');
  }

  /* ---- 会话渲染 ---- */
  function shortSha(sha) { return sha ? (sha.slice(0, 4) + '…' + sha.slice(-4)) : ''; }

  function cardHtml(s) {
    var got = s.frames.size, n = s.n || 0;
    var pct = n ? Math.min(100, Math.round(got / n * 100)) : 0;
    var cls = s.state === 'verified' ? 'verified' : (s.state === 'invalid' ? 'invalid' : '');
    var badge = s.state === 'verified' ? '<span class="badge ok">校验通过</span>' :
      s.state === 'invalid' ? '<span class="badge err">校验失败</span>' :
      s.state === 'assembling' ? '<span class="badge wait">正在校验…</span>' :
      '<span class="badge wait">扫码中</span>';
    var title = s.meta ? escHtml(s.meta.name || '材料') : ('会话 ' + escHtml(s.sid));
    var h = '<article class="card ' + cls + '" data-sid="' + escHtml(s.sid) + '">';
    h += '<div class="card-h"><div class="ttl">' + title + '</div>' + badge + '</div>';
    h += '<div class="card-b">';
    h += '<div class="bar"><i style="width:' + pct + '%"></i></div>';

    if (s.state === 'verified') {
      var m = s.meta;
      var fmtName = s.fmt === 'markdown' ? 'Markdown 结构' : '纯文本';
      h += '<div class="meta"><span>已收 <b>' + got + ' / ' + n + '</b> 帧</span>' +
           '<span>共 <b>' + (m.chars || 0) + '</b> 字</span><span>' + fmtName + '</span>' +
           '<span>SHA-256 <span class="mono" title="' + escHtml(s.sha) + '">' + shortSha(s.sha) + '</span></span></div>';
      if (m.notes && m.notes.length) {
        h += '<div class="note"><b>保真体检（发送端解析时的提示）</b><ul>' +
             m.notes.map(function (x) { return '<li>' + escHtml(x) + '</li>'; }).join('') + '</ul></div>';
      }
      h += '<div class="actions">' +
           '<button class="btn ok sm" data-act="copy">复制富文本</button>' +
           '<button class="btn sm" data-act="docx">下载 .docx</button>' +
           '<button class="btn sm" data-act="print">打印 / 存为 PDF</button>' +
           '<button class="btn sm" data-act="toggle">' + (s.uiOpen ? '收起预览' : '预览') + '</button>' +
           '<span class="sp"></span><button class="btn link" data-act="remove">移除</button></div>';
      if (s.uiOpen) h += '<div class="preview"><div class="doc">' + s.previewHtml + '</div></div>';
      h += '<div class="hintline">复制富文本后可直接粘入 Word；导出文件用统一模板重排，不还原原文档的字体字号。</div>';
    } else if (s.state === 'invalid') {
      h += '<div class="meta"><span>已收 <b>' + got + ' / ' + n + '</b> 帧</span></div>';
      h += '<div class="errbox">' + escHtml(s.error || '校验未通过') + '</div>';
      h += '<div class="actions"><button class="btn sm" data-act="retry">重新校验</button><span class="sp"></span>' +
           '<button class="btn link" data-act="remove">移除</button></div>';
    } else {
      var miss = s.missing();
      h += '<div class="meta"><span>已收 <b>' + got + ' / ' + (n || '?') + '</b> 帧</span>';
      if (s.bad) h += '<span>坏帧丢弃 <b>' + s.bad + '</b></span>';
      if (s.note) h += '<span style="color:var(--err)">' + escHtml(s.note) + '</span>';
      h += '</div>';
      if (miss.length) {
        var show = miss.slice(0, 40);
        h += '<div class="miss">还缺 ' + miss.length + ' 帧' + (miss.length > show.length ? '（仅列前 40 个）' : '') +
             '，让发送端页面继续轮播或单帧步进即可：<div class="chips">' +
             show.map(function (i) { return '<span class="chip">' + i + '</span>'; }).join('') +
             (miss.length > show.length ? '<span class="chip">…</span>' : '') + '</div></div>';
      }
      if (s.conflicts.size) {
        h += '<div class="miss" style="color:var(--err)">帧冲突（同一帧出现不同内容，请重扫该帧）：<div class="chips">' +
             Array.from(s.conflicts).map(function (i) { return '<span class="chip cf">' + i + '</span>'; }).join('') + '</div></div>';
      }
      h += '<div class="actions"><span class="sp"></span><button class="btn link" data-act="remove">移除</button></div>';
    }
    h += '</div></article>';
    return h;
  }

  function renderSessions() {
    if (!els.sessions) return;
    var ids = state.order.filter(function (id) { return state.sessions.has(id); });
    var verifiedCount = 0;
    ids.forEach(function (id) { if (state.sessions.get(id).state === 'verified') verifiedCount++; });
    els.sessCount.textContent = ids.length ? (ids.length + ' 份' + (verifiedCount ? ' · 已校验 ' + verifiedCount : '')) : '';
    els.emptyHint.style.display = ids.length ? 'none' : '';
    els.sessions.innerHTML = ids.map(function (id) { return cardHtml(state.sessions.get(id)); }).join('');
    updateCamCount();
  }

  function updateCamCount() {
    if (!els.camCount) return;
    var active = null;
    for (var i = state.order.length - 1; i >= 0; i--) {
      var s = state.sessions.get(state.order[i]);
      if (s && s.state === 'collecting') { active = s; break; }
    }
    if (active && state.scanning) {
      els.camCount.classList.remove('hide');
      els.camCount.textContent = '已收 ' + active.frames.size + ' / ' + active.n + ' 帧';
    } else {
      els.camCount.classList.add('hide');
    }
  }

  /* ---- 卡片操作 ---- */
  function handleSessionClick(ev) {
    var btn = ev.target.closest ? ev.target.closest('button[data-act]') : null;
    if (!btn) return;
    var card = btn.closest('.card');
    var sid = card && card.getAttribute('data-sid');
    var s = sid && state.sessions.get(sid);
    if (!s) return;
    var act = btn.getAttribute('data-act');
    if (act === 'toggle') { s.uiOpen = !s.uiOpen; renderSessions(); }
    else if (act === 'remove') {
      state.sessions.delete(sid);
      state.order = state.order.filter(function (x) { return x !== sid; });
      renderSessions();
    }
    else if (act === 'retry') { s.state = 'collecting'; s.error = ''; checkComplete(s); renderSessions(); }
    else if (act === 'copy') doCopy(s);
    else if (act === 'docx') doDocx(s);
    else if (act === 'print') doPrint(s);
  }

  function safeName(name) {
    var s = String(name || '材料').replace(/\.(docx|docx|md|txt|markdown)$/i, '');
    s = s.replace(/[\\/:*?"<>|\r\n\t]/g, '_').trim();
    return s || '材料';
  }

  function legacyCopy(html, text) {
    var div = document.createElement('div');
    div.setAttribute('contenteditable', 'true');
    div.style.position = 'fixed';
    div.style.left = '-9999px';
    div.style.top = '0';
    div.innerHTML = html;
    document.body.appendChild(div);
    var range = document.createRange();
    range.selectNodeContents(div);
    var sel = window.getSelection();
    sel.removeAllRanges();
    sel.addRange(range);
    var ok = false;
    try { ok = document.execCommand('copy'); } catch (e) { ok = false; }
    try { sel.removeAllRanges(); } catch (e) { }
    document.body.removeChild(div);
    return ok;
  }

  async function doCopy(s) {
    var html = '<div style="font-family:宋体;font-size:12pt;line-height:1.6">' + s.clipHtml + '</div>';
    var ok = false;
    try {
      if (navigator.clipboard && global.ClipboardItem) {
        await navigator.clipboard.write([new global.ClipboardItem({
          'text/html': new Blob([html], { type: 'text/html' }),
          'text/plain': new Blob([s.text], { type: 'text/plain' })
        })]);
        ok = true;
      }
    } catch (e) { ok = false; }
    if (!ok) ok = legacyCopy(html, s.text);
    toast(ok ? '已复制为富文本，去 Word 里 Ctrl+V 粘贴即可' : '复制被浏览器拦截，请改用「下载 .docx」', ok ? 'ok' : 'err');
  }

  function downloadBlob(blob, filename) {
    var url = URL.createObjectURL(blob);
    var a = document.createElement('a');
    a.href = url;
    a.download = filename;
    a.style.display = 'none';
    document.body.appendChild(a);
    a.click();
    setTimeout(function () {
      try { document.body.removeChild(a); } catch (e) { }
      URL.revokeObjectURL(url);
    }, 1500);
  }

  function doDocx(s) {
    try {
      var bytes = buildDocx(s.blocks, s.meta || { name: '材料' });
      var blob = new Blob([bytes], { type: 'application/vnd.openxmlformats-officedocument.wordprocessingml.document' });
      var fn = safeName((s.meta && s.meta.name) || '材料') + '.docx';
      downloadBlob(blob, fn);
      toast('已生成 ' + fn + '（统一模板排版）', 'ok');
    } catch (e) {
      toast('生成 .docx 失败：' + (e && e.message ? e.message : e), 'err');
    }
  }

  function doPrint(s) {
    els.printArea.innerHTML = '<div class="doc">' + s.previewHtml + '</div>';
    var cleanup = function () {
      els.printArea.innerHTML = '';
      window.removeEventListener('afterprint', cleanup);
    };
    window.addEventListener('afterprint', cleanup);
    setTimeout(function () {
      try { window.print(); } catch (e) { toast('当前浏览器不支持直接打印，请用「下载 .docx」', 'err'); }
    }, 80);
  }

  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', init);
  else init();
})(typeof self !== 'undefined' ? self : this);

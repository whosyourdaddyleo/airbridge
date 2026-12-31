# AirBridge · 离线设备文档文件传输工具

> 把一台离线设备上的文字材料变成**屏幕轮播二维码**，另一台设备用摄像头扫码，在浏览器本地重组、校验并还原，导出 Word / PDF。发送端零第三方依赖、不联网；接收页是单个静态 HTML，数据只在浏览器本地处理。

*AirBridge moves text between offline devices using nothing but the screen and a camera: the sending device renders it as an animated QR stream on screen, and a phone/PC camera on the receiving device reassembles, verifies and exports it as Markdown / Word / PDF. Sender side: Python 3.8 standard library only. Receiver: one offline-friendly static HTML page.*

![AirBridge 发送端本地界面](docs/screenshots/webui_home.png)

```
发送端设备：airbridge.py / webui.py ──► player.html（全屏轮播二维码）
                                            │  屏幕二维码（无网络、无存储介质）
                                            ▼
接收端设备：receiver.html（摄像头扫码 / 粘贴帧文本）
     ──► 去重拼装 ──► CRC32 + SHA-256 校验 ──► Markdown 预览
     ──► 复制富文本 / 下载 .docx / 打印 PDF
```

## 目录

- [特性](#特性)
- [界面预览](#界面预览)
- [快速开始](#快速开始)
- [命令行用法](#命令行用法)
- [本地 Web 界面与接口](#本地-web-界面与接口)
- [协议与校验](#协议与校验)
- [保真边界](#保真边界)
- [容量与速度参考](#容量与速度参考)
- [目录结构](#目录结构)
- [验证说明](#验证说明)
- [已知限制](#已知限制)
- [使用提示](#使用提示)
- [第三方组件与许可](#第三方组件与许可)

## 特性

**发送端（Python 3.8+，仅标准库）**

- 自实现 QR Code 编码器：Byte 模式、版本 1–40、纠错级别 L/M/Q/H、Reed–Solomon、掩码评分、格式/版本信息；PNG 由 `zlib + struct` 手写输出（不需要 Pillow / qrcode）。
- 输入支持纯文本、`.txt`、`.md`、`.docx`（用 `zipfile + xml.etree` 还原标题、加粗/斜体/删除线、有序/无序列表、表格、超链接，图片转占位符），输出规范化为 Markdown。
- `zlib` 压缩 → 分片 → 帧封装 → 生成**单文件 `player.html`**（内联全部帧，双击即全屏自动轮播；空格暂停、`←/→` 步进、可输入帧号单帧重发）。
- **单张模式**（`--single`）：短文本压进一张二维码，接收设备用微信/系统相机直接扫出纯文本。
- **本地 Web 界面**（`webui.py`）：纯标准库 `http.server`，仅监听 `127.0.0.1`；上传文件或录入文本 → 浮窗进度 → 新标签页打开播放页；历史保存在本机磁盘。
- 生成前给出**保真体检**（图片占位、表格降级、格式不迁移等），终端与界面都会展示。

**接收页（单文件 `dist/receiver.html`，约 336 KB）**

- 摄像头扫码（优先原生 `BarcodeDetector`，不支持则自动降级内联 jsQR），也支持**粘贴模式**（微信逐帧扫后粘贴文本）。
- 按会话 ID 分组、自动去重、实时显示缺帧；三项校验全过才解锁导出：帧号齐全无冲突、逐帧 CRC32、整包 SHA-256。
- Markdown 渲染预览；一键**复制富文本**（粘进 Word）、**下载 `.docx`**（内联 ZIP/XML 生成，标题样式、原生编号列表、真表格、可点击超链接）、**打印为 PDF**。
- 完全离线可用、不联网、不写本地存储；放到任意 HTTPS 静态站点即可在手机上使用（手机浏览器只在 HTTPS 下授予摄像头权限）。

## 界面预览

| 生成中（浮窗进度） | 生成完成（浮窗结果） |
|---|---|
| ![进度浮窗](docs/screenshots/webui_progress.png) | ![结果浮窗](docs/screenshots/webui_modal_result.png) |

| Word 解析保真体检 | 单张二维码模式 |
|---|---|
| ![保真体检](docs/screenshots/webui_docx_result.png) | ![单张模式](docs/screenshots/webui_modal_single.png) |

| 播放页（轮播二维码） | 接收页（校验通过） |
|---|---|
| ![播放页](docs/screenshots/player.png) | ![接收页](docs/screenshots/receiver.png) |

## 快速开始

**环境要求**：Python 3.8+（无需安装任何第三方包）；现代浏览器（Chrome / Edge / Safari / Firefox）。

### 1. 发送端：启动本地界面（推荐）

```bash
python sender/webui.py
```

终端打印访问地址并自动打开浏览器（默认 `http://127.0.0.1:8765/`，端口被占用会顺延；`--no-open` 不自动开浏览器）。页面操作：

1. **上传文件**（点击或拖入 `.docx / .md / .txt / .csv / .json / .xml / .html`）或切到**录入文本**直接粘贴；文本框自动识别 Markdown 并勾选「按 Markdown 解析」。
2. 选填材料名称，选择「多帧轮播（推荐）」或「单张（约 ≤ 900 汉字）」，高级选项可调每帧停留、每帧字节数、纠错级别。
3. 点**生成二维码播放页** → 浮窗显示圆环进度、阶段清单（解析输入 → 压缩分帧 → 逐帧生成二维码 → 组装播放页）与实时说明。
4. 完成后点**打开播放页（新标签页）** 进入全屏轮播；关闭浮窗后结果仍在「生成结果」卡片与「最近生成」列表中（重启后仍在，默认保留 30 条）。可复制完整 SHA-256 用于双屏核对。

产物默认写入 `./airbridge_web_out/jobs/<8位会话>/`（`player.html`、`frames/*.png`、`source.txt`、`meta.json`、`result.json`，上传的原件在 `input/`）。可用 `--out-root`、`--keep`、`--port`、`--receiver` 调整。

> `.doc` 与 `.pdf` 会被拦截并提示先另存为 `.docx`/`.txt`（标准库无法解析这两种格式）；上传上限 6 MB、解析后文本上限 600 KB。

### 2. 接收端：使用接收页

接收页就是一个静态页面，三种用法任选：

| 方式 | 做法 | 摄像头 | 说明 |
|---|---|---|---|
| 静态站点托管（推荐） | 把 `dist/receiver.html` 放到自己的 HTTPS 静态站点 | 手机/电脑都能用 | 手机浏览器只在 HTTPS 下授予摄像头权限 |
| 本地打开 | 直接双击 `dist/receiver.html`，或 `python -m http.server 8000` 后访问 `http://localhost:8000/dist/receiver.html` | 桌面浏览器一般可用 | 不同浏览器对 `file://` 摄像头策略不同 |
| 粘贴模式 | 任意方式打开接收页，展开「粘贴帧文本」，用微信/相机逐帧扫码后把每帧文本粘进去 | 不需要 | 只建议短材料（帧数少） |

对准发送端屏幕上的二维码（建议距离 20–40 cm、关闭护眼/夜间模式），页面自动识别、去重计数；收齐后自动停止取景并显示「校验通过 · 可导出」，随后可预览 Markdown、复制富文本、下载 `.docx` 或打印 PDF。发送端终端/界面打印的 SHA-256 短码应与接收页显示的短码一致，可作双屏核对。

### 3. 让发送端显示你的接收页地址

接收页地址仅写入提示文字，不会发起请求。默认是占位地址 `https://receiver.example.com/airbridge/`，用以下任一方式指定真实地址：

```bash
export AIRBRIDGE_RECEIVER="https://your-receiver.example/airbridge/"   # 或 Windows: setx AIRBRIDGE_RECEIVER "..."
python sender/webui.py --receiver "https://your-receiver.example/airbridge/"
```

## 命令行用法

```bash
# 文件（.txt / .md / .docx）→ 多帧轮播页 out/player.html
python sender/airbridge.py --file 报告.docx --out out

# 直接录入文本
python sender/airbridge.py --text "会议纪要正文……" --out out

# 短文本 / 口令：单张纯文本二维码 PNG（接收设备微信直接扫出文字）
python sender/airbridge.py --text "一段短文本" --single --out out

# 常用选项
#   --chunk 1000     每帧原始字节数（默认 1000，可调小以降低二维码版本）
#   --interval 1.2   轮播每帧停留秒数（默认 1.2）
#   --ecc L          纠错级别 L/M/Q/H（默认 L）
#   --scale 0        每模块像素数（0 = 自动）
#   --no-png         不写 frames/*.png，只留 player.html
#   --name 名称      材料名称（默认取文件名）
#   --as-md          .txt 也按 Markdown 渲染
#   --print-md       把解析后的 Markdown 打印到终端
```

终端会打印材料摘要、会话 ID、帧数、二维码版本、整包 SHA-256 短码、预估扫屏时长与**保真体检**，并生成 `out/player.html`。多份材料可并行打开多个播放页，会话 ID 不同不会混。

## 本地 Web 界面与接口

`webui.py` 仅监听 `127.0.0.1`（不对外），不联网。接口：

| 方法与路径 | 作用 |
|---|---|
| `GET /` | 本地界面 `webui.html` |
| `POST /api/generate` | 提交生成任务（JSON：`mode=text/file`、`text` 或 `content_b64`+`filename`、`as_md`、`single`、`name`、`interval`、`chunk`、`ecc`），立即返回 `job.id`，后台线程生成 |
| `GET /api/job?id=` | 查询进度（`percent/stage/message/state`）与结果（`player_url`、`sid`、`frames`、`sha_short`、`notes` 等） |
| `GET /api/jobs` | 最近生成记录（重启后从磁盘恢复） |
| `GET /api/info` | 接收页地址、是否仅本机监听、输出根目录 |
| `GET /out/<job>/<文件>` | 白名单产物：`player.html`、`single.png`、`source.txt`、`meta.json`、`frames/NNNN.png` |

路径参数经过白名单与穿越校验；`--host 0.0.0.0` 可让局域网访问（页面顶部会变成橙色警示，除非确有必要不建议）。

## 协议与校验

**帧文本**（纯 ASCII 一行，任何扫码器都能读出）：

```
AB1.<sid>.<i>.<n>.<crc32>.<base64url 负载>
```

| 字段 | 含义 |
|---|---|
| `AB1` | 魔数与协议版本 |
| `sid` | 5 位会话 ID（`2-9A-Z`），多份材料并行不混 |
| `i` / `n` | 第几帧 / 总帧数（每帧都带，从任意帧开始扫也能立刻知道缺哪些帧） |
| `crc32` | 本帧 Base64URL 字符串的 CRC32（8 位十六进制） |
| 负载 | 容器切片的 Base64URL 编码 |

**容器**：`AB1C` + 元数据长度（4 字节大端）+ JSON 元数据（`name / fmt / raw_len / chars / clen / sha256 / notes / created`）+ `zlib` 压缩的 UTF-8 原文。所有帧按序拼接后解码即得容器。

**收齐判定**（三项全过才解锁导出）：

1. 同一会话下帧号 `1…n` 齐全且无帧冲突；
2. 每帧 CRC32 正确（坏帧丢弃，不计入已收）；
3. 拼装解压后的字节数与 SHA-256 与元数据声明一致。

发送端打印的 SHA-256 短码（前 4 位…后 4 位）与接收页卡片显示的短码一致，可作独立于页面的双屏核对。

## 保真边界

这条链路传递的是**内容结构**，不是原 Word 版式。

| 层 | 处理 |
|---|---|
| 标题 1–6 级、段落、加粗/斜体/删除线、行内代码、引用、代码块、水平线 | 保留；导出 `.docx` 时为 Word 内置标题样式 / 字符格式 |
| 有序 / 无序列表（含嵌套） | 保留；导出 `.docx` 使用 Word 原生编号（`numbering.xml`） |
| 链接 | 保留；导出 `.docx` 为可点击超链接（`w:hyperlink` + 关系文件） |
| 表格 | 保留为 GFM 表格并还原为 Word 表格；合并单元格会展开（横向补空、纵向续行留空），嵌套表格压平，列宽/底纹/对齐不保留 |
| 图片 | **不传输**，原位写占位符 `[图片 #1 · image1.png]`，接收端按序补图 |
| 字体、字号、颜色、行距、缩进、页边距、页眉页脚、页码、批注修订、分节 | **不保留**；导出套用内置模板（A4、标题黑体、正文宋体等） |

发送端 `.docx` 解析基于 `zipfile + xml.etree`，遇到修订/批注/域/图表/SmartArt 会降级并在**保真体检**里提示；样式继承链里的编号定义（如 Word 内置 `ListBullet` / `ListNumber`）已兼容。传之前建议在 Word 里接受全部修订、删除批注并另存。

## 容量与速度参考

以下为实际生成的参考值，会随屏幕分辨率、拍摄距离、手机性能而变化：

| 指标 | 数值 |
|---|---|
| 单帧原始负载 | 默认 1000 字节 → 帧字符串约 1.4 K 字符 → 自动选用适合的二维码版本（样例 5 万字 Markdown 落在版本 26-L） |
| 轮播速度 | 默认 1.2 秒/帧；5 万字中文压缩后约 18 KB → 19 帧 → 约 23 秒播放一轮 |
| 整份建议上限 | 200 KB 纯文本以内；更大请分章节（接收页可同时收多份不同会话的材料） |
| 单张二维码 | 上限 2953 字节（V40-L byte 模式）；建议 ≤ 约 800–900 汉字以保证屏上可扫 |
| 图片/扫描件 | 不适合：JPEG/PNG 已压缩，gzip 无法缩小，一张 100 KB 图约需 130+ 帧 |

## 目录结构

```
airbridge/
├─ sender/
│  ├─ airbridge.py          # 发送端 CLI + QR 编码器 + docx→Markdown + 分帧 + player.html（零第三方依赖）
│  ├─ webui.py              # 本地 Web 服务（http.server，仅 127.0.0.1）
│  └─ webui.html            # 本地界面（单文件，无外部资源）
├─ receiver/
│  ├─ template.html         # 接收页 HTML/CSS 模板
│  └─ app.js                # 接收页逻辑：扫码/粘贴、拼装、校验、Markdown 渲染、docx 生成
├─ vendor/
│  ├─ jsQR.js               # jsQR 1.4.0（已修正 v23 对齐坐标表，见 jsQR.LICENSE）
│  └─ jsQR.LICENSE          # Apache-2.0 许可与修改声明
├─ scripts/
│  └─ build_receiver.py     # 合并 template + app + jsQR → dist/receiver.html
├─ dist/
│  └─ receiver.html         # 构建好的单文件接收页
├─ docs/
│  └─ screenshots/          # 界面截图
├─ LICENSE                  # MIT
└─ README.md
```

## 验证说明

发布前做过以下验证（验证脚本未随仓库发布）：

| 验证项 | 结果 |
|---|---|
| QR 编码器版本 1–40 全扫描 | 生成的二维码均可被 jsQR 正确解码；顺带发现并修正了 jsQR 1.4.0 的 v23 对齐坐标表笔误（`74` → ISO 值 `78`） |
| 5 万字 Markdown 回环 | 19 帧 PNG → jsQR → 重组，SHA-256 与源文件一致；覆盖重复、乱序、缺帧、坏帧与帧冲突 |
| 真实 Word 样本 | 含标题/加粗/斜体/项目符号/编号列表/表格/图片的 `.docx`；发送端解析出正确 Markdown 与保真体检；接收端导出 `.docx` 确认为原生编号列表、真表格、可点击超链接，并可正常导出 PDF |
| 接收页真实浏览器 | 粘贴 18 条帧（17 新 + 1 重）后约 0.6–0.9 秒完成校验并渲染预览；`.docx` 生成成功 |
| 本地 Web 界面 | 接口与浏览器端到端测试全过（文本/docx 上传、单张、错误提示、路径穿越拦截、白名单、重启后历史仍在、端口顺延、413 大请求体、Web 生成帧经 jsQR 回环、进度中间态、结果浮窗新标签链接、播放页渲染） |
| **未实测项** | 真实手机摄像头连续扫码的成功率与帧率（无真机环境），以及不同手机浏览器的 `getUserMedia` 行为。首次使用建议按「20–40 cm、二维码占满取景框、关闭护眼/夜间模式」实测；若高版本码（v20 以上）识别偏慢，可把 `--chunk` 调到 800 或加大 `--scale` |

## 已知限制

- 单帧负载默认 1000 字节原始数据（约 1359 字符 Base64，落在版本 26-L）；`--chunk` 可在 200–2100 之间调整。
- 接收页摄像头依赖 `BarcodeDetector` 或内联 jsQR；无 `BarcodeDetector` 时降级到 jsQR（每帧约 50–150 ms）。iOS Safari 若拒绝摄像头权限，用粘贴模式兜底。
- `--single` 仅输出纯文本二维码（不经接收页），内容上限约 2953 字节。
- `.doc` 与 `.pdf` 不支持直接输入，需先另存为 `.docx` / `.txt`。
- 二维码是**明文可见**的：旁边的人拍屏即可获取内容，请勿用于不宜公开的材料。

## 使用提示

本工具面向**离线设备之间**的文档搬运场景，请在符合所在单位管理规定的前提下使用。

- 发送端不联网、不发任何请求，产物只写入本机磁盘；内容只通过屏幕上的二维码传到接收设备。
- 接收页为纯前端静态页，不上传、不联网、不写 Cookie / localStorage；关闭页面即清空当前会话。
- 本地 Web 服务默认仅监听 `127.0.0.1`，接口只接受白名单产物路径。
- 二维码无加密：物理可视即等同于可被读取，**这是方案本身的边界**，工具无法消除。

## 第三方组件与许可

- **jsQR 1.4.0**（<https://github.com/cozmo/jsQR>）— Apache License 2.0，内联于 `vendor/jsQR.js` 并同步打包进 `dist/receiver.html`；其中 v23 对齐坐标表已按 ISO/IEC 18004 修正（详见 `vendor/jsQR.LICENSE`）。
- 除此之外无任何第三方运行依赖：发送端只用 Python 标准库，接收页的解码、解压、ZIP/docx 生成与 Markdown 渲染均为项目内实现。

本项目自身以 [MIT License](LICENSE) 发布。

---

### English summary

**AirBridge** moves plain or rich text between offline devices using nothing but the screen and a camera. On the sending side, `sender/airbridge.py` (or the local web UI `sender/webui.py`) parses `.txt/.md/.docx` into Markdown, gzip-compresses it, splits it into error-checked frames and renders each frame as a QR code with a self-contained encoder — zero third-party Python packages. `player.html` plays the frames full-screen. On the receiving side, the single-file `dist/receiver.html` scans the stream with any phone/PC camera (or accepts pasted frame text), reassembles the frames, verifies CRC32 per frame and SHA-256 overall, then previews the Markdown and exports it as rich text, `.docx` (native Word lists, tables and hyperlinks) or PDF. The receiver is a static page with no backend; data never leaves the browser. Host `dist/receiver.html` on any HTTPS static site to use it from a phone camera.

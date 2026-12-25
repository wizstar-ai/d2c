[返回 README](../README.md) · [English](cli.en.md)

# 命令行工具参考

所有脚本都可以在终端直接运行（在目标项目根目录执行，`$SKILL` 表示 Skill 的安装目录）。

| 脚本 | 作用 |
|---|---|
| [`figma_index.py`](#figma-index) | 整文件 / 大画板目录 |
| [`figma_fetch.py`](#figma-fetch) | 读取单个节点的设计数据 |
| [`detect_project.py`](#detect-project) | 识别项目技术栈、组件与 Token |
| [`export_assets.py`](#export-assets) | 导出图标与图片 |
| [`check_components.py`](#check-components) | 组件拆分与复用检查 |
| [`measure.py`](#measure) | 浏览器截图与逐属性验收 |
| [`tasks.py`](#tasks) | 多任务拆分、预拉取与汇总 |
| [`clean_markers.py`](#clean-markers) | 清除 `data-figma-node` 标记 |
| [`doctor.py`](#doctor) | 环境检查与依赖安装 |

<a id="figma-index"></a>

### `figma_index.py` — 整文件 / 大画板目录

```bash
# 整文件目录（链接不需要带 node-id，自动展开 Page 和 Section）
python3 "$SKILL/scripts/figma_index.py" "https://www.figma.com/design/<fileKey>/<name>"

# 查看某个 Section 或超长画板下的子区块
python3 "$SKILL/scripts/figma_index.py" "https://www.figma.com/design/<fileKey>/<name>?node-id=99-1" --depth 3

# 为重名或新旧版本的候选画板生成 1x 缩略图，方便区分
python3 "$SKILL/scripts/figma_index.py" "https://www.figma.com/design/<fileKey>/<name>" --thumbnails 10:2,10:8
```

其他参数：`--refresh`（忽略缓存）、`--from-json <file>`（离线模式）、`--project <dir>`。

<a id="figma-fetch"></a>

### `figma_fetch.py` — 读取单个节点的设计数据

```bash
python3 "$SKILL/scripts/figma_fetch.py" "https://www.figma.com/design/<fileKey>/<name>?node-id=1-23"
```

| 参数 | 说明 |
|---|---|
| `--file-key <key> --node-id <1:23>` | 不传 URL 时直接指定文件和节点 |
| `--project <dir>` | 目标项目根目录（默认为当前目录） |
| `--refresh` | 忽略本地缓存，重新请求 Figma API |
| `--no-reference` | 跳过 `reference.png` 渲染 |
| `--from-json <nodes.json> [--reference <ref.png>]` | 离线模式，不需要联网和令牌 |

<a id="detect-project"></a>

### `detect_project.py` — 识别项目技术栈、组件与 Token

```bash
python3 "$SKILL/scripts/detect_project.py"                      # 单包项目
python3 "$SKILL/scripts/detect_project.py" . --package apps/web # Monorepo 子包（会同时扫描关联的 workspace UI 包）
```

结果输出到终端，并保存到 `.d2c/project.json`，包括：

- 框架、已安装的 UI 库和图标库。区分项目自己的二次封装库（`workspace-wrapper`）和底层库（`base-library`），并列出各库的导出组件和项目里实际用到的组件。
- 本地组件清单（`localComponents`），含入口文件、`props`、`propTypes` 和 Vue `slots`，Monorepo 共享包排在最前面。
- 项目的响应式断点和布局外壳（`layoutAdaptation`），来自 `@media`、Tailwind `screens` 和 Layout 组件的 `minWidth` / `maxWidth`。
- CSS 变量数量和启动命令。

<a id="export-assets"></a>

### `export_assets.py` — 导出图标与图片

```bash
python3 "$SKILL/scripts/export_assets.py" --design .d2c/<fileKey>_<nodeId> --out src/assets/figma
```

参数：`--ids 1:40,1:41`（只导出或补导指定节点，其余已导出的映射保留）、`--no-fills`（跳过照片等位图）。导出后会生成 `asset_manifest.txt`，并把本地路径写回 `skeleton.html`。

- **资源命名**：文件名默认取 `graphics.json` 里的建议名。含义不明、同名不同用途的图层标有 `needsNameReview`，导出前在设计目录里写好 `asset-names.json` 指定名称，如 `{"152:10978": "icon-search", "152:11046": "gallery-main"}`。
- **退出码**：`0` 全部完成；`1` 为 `PARTIAL`，按输出里的 `failed` 和 `nameReview` 处理后用 `--ids` 补导；`2` 为命令错误。

<a id="check-components"></a>

### `check_components.py` — 组件拆分与复用检查

编码后、测量前运行，只读、不修改文件，结果不影响浏览器测量结论。从页面入口出发，沿实际渲染的本地组件逐层检查：

```bash
python3 "$SKILL/scripts/check_components.py" --design .d2c/<fileKey>_<nodeId> --entry src/pages/ProductPage.vue
```

| 提示 | 含义 |
|---|---|
| `COMPONENT_SPLIT_REVIEW` | `component-plan.json` 建议拆分，但页面没有子组件，或多个业务区块写在同一个文件里 |
| `COMPONENT_SIZE_REVIEW` | 有超过 350 行的文件（列在 `longFiles`） |
| `COMPONENT_REUSE_REVIEW` | 原生表单或浮层元素（按操作、输入、选择、勾选、开关、日期、上传、标签页、弹层等归类）有可复用的项目组件。`reuseCandidates` 按项目库 → 本地组件 → 底层库的顺序列出候选，`nativeLocations` 给出源码位置。项目一贯用原生写法的类别不提示 |

按[拆分复核](../references/component-selection.md#拆分复核)和[复用复核](../references/component-selection.md#复用复核)处理：能复用就改用项目组件，保留原生时说明依据。需要先运行过 `detect_project.py`。

<a id="measure"></a>

### `measure.py` — 浏览器截图与逐属性验收

```bash
# 测量默认状态
python3 "$SKILL/scripts/measure.py" \
  --design .d2c/<fileKey>_<nodeId> \
  --url http://localhost:5173/your-route

# 测量交互状态：按顺序先输入、再点击打开弹窗，然后截图比对
python3 "$SKILL/scripts/measure.py" \
  --design .d2c/<fileKey>_<modalNodeId> \
  --url http://localhost:5173/your-route \
  --fill 'input[name="promo"]=VIP' \
  --click "#open-coupon-modal"
```

**定位与范围**

| 参数 | 说明 |
|---|---|
| `--selector ".card"` | 指定要截图的根元素（默认为 `[data-figma-node="<根节点ID>"]`，也能找到 Portal / Teleport 挂到 `<body>` 下的弹窗） |
| `--node-id <1:23>` | 只测量整页设计中的某个子区块或弹窗（自动从整页参考图中裁切对应区域） |
| `--viewport 1440x900` | 浏览器视口大小（默认根据设计稿宽度推断） |
| `--batch <cases.json \| '[...]'>` | 批量测量多个节点 / 交互状态，只启动 1 次浏览器 |

**交互与页面准备**

| 参数 | 说明 |
|---|---|
| `--click` / `--hover <selector>`、`--fill <selector>=<text>` | 截图前执行的交互，可以重复传入，按命令行顺序执行 |
| `--dismiss "<selector>"` | 关闭新手引导、协议等前置弹窗（可重复传入，支持 `text=...`，元素不存在时自动跳过） |
| `--wait-for ".loaded"` / `--wait-ms 500` | 等待异步内容加载完成，或额外等待一段时间 |
| `--storage-state <auth.json>` | 注入登录状态（Cookie + localStorage）。项目里有 `.d2c/auth.json` 时会自动加载，传 `none` 可禁用。首次可以运行 `npx playwright open <url> --save-storage=.d2c/auth.json` 手动登录一次来生成 |
| `--header "Name: Value"` | 附加请求头（可重复传入）。**只发给被测页面同源的请求**，不会写入报告 |

**比对选项**

| 参数 | 说明 |
|---|---|
| `--responsive [1280x800,1920x1080]` | 额外检查其他屏幕宽度下的布局：是否横向溢出、文字是否被截断、元素是否丢失、大屏是否铺满。不指定尺寸时：项目有声明就用项目的断点；否则桌面稿测 1280 / 1920，移动稿测 320 / 430 |
| `--responsive-strategy <auto\|fill\|capped\|stepped\|scale\|scroll>` | 响应式策略（默认为 `auto`） |
| `--mask-nodes <1:10,1:11>` | 遮罩真实接口返回的动态图片、视频、二维码区域，不参与像素比对（容器尺寸和圆角仍然会检查），结论记为 `RESTORED_WITH_GAPS` |
| `--ref-bg "#rrggbb"` | 参考图背景透明时，指定页面的实际底色 |

**浏览器与输出**

| 参数 | 说明 |
|---|---|
| `--channel chrome` / `--executable <path>` | 使用本机 Chrome 或指定的浏览器程序（没有 Playwright Chromium 时会自动改用本机 Chrome） |
| `--playwright <path>` | Playwright 包无法自动找到时，指定它的路径 |
| `--json` | 在终端输出完整的 `report.json` |

<a id="tasks"></a>

### `tasks.py` — 多任务拆分、预拉取与汇总

```bash
# 登记子任务，格式为 "标题=nodeId[@落地目录][^前置任务ID]"；设计缺失时写 MISSING
python3 "$SKILL/scripts/tasks.py" set --url "https://www.figma.com/design/<fileKey>/<name>" \
  "公共导航壳层=96:21500@src/layouts,src/router" \
  "预约主页=96:21556@src/pages/appointment^T1" \
  "取消弹窗=96:21800@src/pages/appointment/CancelModal.tsx^T2" \
  "订单中心=96:22100@src/pages/orders^T1" \
  "异常空状态=MISSING"

# 批量拉取所有画板的设计数据和 2x 参考图（同一文件合并请求，多线程下载）
python3 "$SKILL/scripts/tasks.py" prefetch --workers 4

# 追加任务，或经用户确认后跳过某项
python3 "$SKILL/scripts/tasks.py" add "筛选抽屉=96:21950@src/pages/appointment/FilterDrawer.tsx^T2"
python3 "$SKILL/scripts/tasks.py" skip T3 --reason "用户确认二期实现"

# 汇总各任务的测量结果、执行波次、当前可以并行的任务，以及测量后代码是否又被改过（只读，退出码永远为 0）
python3 "$SKILL/scripts/tasks.py" summary
```

以上面的例子来说，T1 先执行；T2 和 T4 都依赖 T1，而且目录不冲突，所以可以并行；T3 依赖 T2，最后执行。

<a id="clean-markers"></a>

### `clean_markers.py` — 清除节点标记

```bash
python3 "$SKILL/scripts/clean_markers.py"                            # 预览要清理的文件和数量，不修改文件
python3 "$SKILL/scripts/clean_markers.py" --apply                    # 删除源码里的 data-figma-node
python3 "$SKILL/scripts/clean_markers.py" --apply --clean-artifacts  # 同时删除 .d2c/ 目录
```

<a id="doctor"></a>

### `doctor.py` — 环境检查与依赖安装

```bash
python3 "$SKILL/scripts/doctor.py"                          # 只检查（全部就绪时退出码为 0，有缺失时为 1）
python3 "$SKILL/scripts/doctor.py" --install                # 安装缺少的依赖（等同于 npm run setup）
python3 "$SKILL/scripts/doctor.py" --install --force-chromium
python3 "$SKILL/scripts/doctor.py" --json
python3 "$SKILL/scripts/doctor.py" --set-token            # 把 Figma 令牌存入系统钥匙串（隐藏输入，需要交互终端）
python3 "$SKILL/scripts/doctor.py" --clear-token          # 删除钥匙串里保存的令牌
```

### 内置还原规则（`references/`）

AI 助手执行到对应步骤时会读取这些文档：

| 文档 | 内容 |
|---|---|
| [requirement-mapping.md](../references/requirement-mapping.md) | PRD 与大型 Figma 文件的对照方法、旧稿排除、缺失设计识别、任务拆分表格式 |
| [reading-figma.md](../references/reading-figma.md) | 如何读 `outline.txt` / `design.json`、FIXED/HUG/FILL 尺寸模式、富文本分段和图片裁切 |
| [component-selection.md](../references/component-selection.md) | React / Vue 3 组件选型顺序、Figma 变体到组件 Props 的对应、主题覆盖顺序 |
| [layout-rules.md](../references/layout-rules.md) | 画板宽度和页面容器的关系、流式布局、Flex 子项收缩和溢出的常见问题 |
| [css-mapping.md](../references/css-mapping.md) | Figma 图层属性到 CSS 的对应（内外描边、渐变、阴影、多层背景、文字截断） |
| [design-fidelity.md](../references/design-fidelity.md) | 还原的完整性要求、矢量和装饰层的合图策略、没有 Auto Layout 的画板如何改写为流式布局 |
| [icon-and-assets.md](../references/icon-and-assets.md) | 何时复用图标库、原件导出和去重、禁止手绘 SVG 路径 |
| [interaction-and-state.md](../references/interaction-and-state.md) | 可交互组件的标准：语义化控件、组件内状态、结构化 Mock 数据、对外 Props |
| [repair-round.md](../references/repair-round.md) | 3 轮修复的方法、测量前如何固定页面状态、修复顺序、如何读 `delta` 和 `diff.png` |

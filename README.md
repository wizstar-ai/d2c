# Design Restore

面向 AI 编程助手的 Figma 设计还原与**量化浏览器验收** Skill：从 **PRD 需求映射与大文件波次并行拆解**，到在**现有** React / Vue 3 项目中按 L1～L4 阶梯复用组件与 Token 落地自适应代码，再到真实浏览器测量客观证据。

---

## 为什么需要它

常见的“截图生成代码”或基础设计读取工具在实际研发中常遇到四个问题：**面对整文件 Figma + PRD 不知该做哪张画板、脱离项目既有组件与 Token、AI 凭感觉宣布“已完美还原”、或者门禁过死换个工程就卡住**。

Design Restore 采用 **“轻流程、重能力”** 的工具箱架构——脚本提供确定性的画板目录、编译级设计事实与真实浏览器测量数据，需求理解与编码交给 AI 助手，最终验收结论由固定阈值自动算出：

```text
conclusion: NOT_RESTORED    fidelity 0.888 (>= 0.9)    changed pixels 0.102 (<= 0.1)
  - fidelity 0.888 < 0.9
  - changed pixels 0.102 > 0.1
measured file:///.../examples/coupon-card/buggy.html at 360x800 dpr 2.0; root size delta +0 x +8 px
blocks with the largest difference:
  Actions (1:4): 28% changed, fidelity 0.889
  Description (1:3): 16% changed, fidelity 0.867
  Title (1:2): 14% changed, fidelity 0.812
property differences: 5 (matched 4/4 design items)
  Title (1:2) fontSize: 20px -> 18px
  Button/Primary (1:5) background: rgba(51,112,255,1.00) -> rgb(22, 119, 255)
  Button/Primary (1:5) borderRadius: 6px -> 4px
  Label (1:6) y: 114 -> 122 (+8px)
  Description (1:3) y: 75 -> 79 (+4px)
graphics: 0/1 match
issues:
  root size differs from design by +0 x +8 px
  graphic icon/arrow-right (1:7) differs: 100% of its drawn pixels changed (missing, redrawn, or misplaced)
```

*（以上为内置离线示例 `examples/coupon-card/buggy.html` 的真实输出。）*

### 核心特性

- **PRD ↔ 大型 Figma 映射、批量预拉取与波次并行**：支持传入**无 `node-id` 的整文件链接**或大型 Section，几秒生成 Page / Section / Frame 浅层目录与文案预览（`figma_index.py`），自动对照 PRD 识别命中画板、重名历史稿歧义与设计缺失项；多画板场景支持同文件单次合批 API 请求 + 多线程并发预拉取全部 2x 参考图（`tasks.py prefetch`），遇到数千节点的超长画板或大批量超时自动对半拆批、按 `depth 4 → 2 → 1` 分层拉取并无缝缝合完整节点树，并根据 `@scope` 目录边界与 `^T1` 依赖关系自动规划无冲突并行执行波次（`readyWave`）。
- **编译级设计事实与参考骨架（Design IR + `outline.txt` + `skeleton.html`）**：过滤隐藏与零像素图层，自动对无 Auto Layout 的自由画布做视觉顺序重排、1D/2D CSS Grid 矩阵推断与浮层相对坐标提取；生成含 100% `data-figma-node` 标记与精确分栏宽度的 **`skeleton.html` 参考蓝图**（让无视觉或中小参数模型也能稳健还原复杂布局），同时支持**富文本分段混排**（`segments`）、**图片 Crop 裁切矩阵**（`crop`）与大半径环境光晕 CSS `blur` 分流。
- **元素级属性与空间差异导航**：不只给一个笼统的像素相似度。通过在关键节点标注 `data-figma-node`（无标记时按文本与几何重叠自动兜底），逐项比对 Figma 设计值与浏览器 `getComputedStyle` 实测值（容器大尺寸错位自动置顶于字号微调之前），同时输出 **3×3 空间差异网格**（`spatial diff (3x3)`）、结构失真预警（`STRUCTURAL WARNING`）与修复处方（`prescriptions`），纯文本模型不看图也能精准定位问题。
- **结论由机器计算，拒绝伪造通过**：`RESTORED` / `RESTORED_WITH_GAPS` / `NOT_RESTORED` 由脚本按固定阈值算出，AI 助手无法通过参数放宽或自行宣布完成；同时生成红色高亮的 `diff.png` 差异热图与跨轮次 `delta`（已解决 / 仍存在 / 新增问题）。
- **四级组件复用阶梯与宿主自适应校验**：自动将 Monorepo workspace 共享 UI 包组件置顶、提取 Props 类型枚举并标注封装库与底层库层级（`workspace-wrapper` / `base-library`），按 **L1 变体直配 → L2 局部换肤/轻量变体 → L3 行为壳与底层 UI 库无皮底座兜底 → L4 非控件容器/原生实现** 逐级复用（定制渐变/胶囊按钮优先回退已装底层库轻量 `Button` 底座零 `!important` 覆盖，不直接退回裸 `<button>`）；容器宽度优先对齐宿主页兄弟模块与项目响应式规则，`measure.py` 自动拦截 `HOST_WIDTH_MISMATCH`（宿主宽度错位）与 `PANEL_OVERFLOW`（面板内控件溢出）。

- **贴合存量项目，零硬门禁卡死**：只读扫描项目已安装的框架、UI 组件库、图标库、样式方案、CSS 变量与启动命令，优先复用现有依赖；除路径与凭据安全底线外，所有检查**只报告、不阻断**，任意工程结构均可跑完闭环。

---

## 支持范围

| 维度 | 支持情况 |
|---|---|
| **前端框架** | React、Vue 3（支持单包工程及 Monorepo 子包 `--package`） |
| **UI 组件库识别** | Ant Design、Material UI、MUI Joy、Chakra UI、Arco Design、TDesign、Mantine、Radix Themes、Headless UI、shadcn/ui、Element Plus、Ant Design Vue、Naive UI、Vuetify、Vant、PrimeVue、Quasar（无 UI 库的原生项目同样支持） |
| **图标与样式识别** | Ant Design Icons、Material Icons、Element Plus Icons、Lucide、React Icons、Heroicons、Iconify、Tabler、Phosphor；Tailwind CSS、UnoCSS、CSS Modules、Sass、Less、styled-components、Emotion、vanilla-extract |
| **适用 AI 助手** | Claude Code、Codex CLI 及所有支持 `SKILL.md` 规范且可执行终端命令的 AI 编程助手 |
| **运行环境** | Python 3.9+（仅依赖 `Pillow`）、Node.js 18+、Playwright Chromium（或本机已安装的 Google Chrome） |

---

## 快速安装

### 1. 放入 AI 助手的 Skills 目录

从发布的 `design-restore.zip` 解压，或将本目录复制为 `design-restore`：

```bash
# Claude Code（个人全局生效）
mkdir -p ~/.claude/skills
unzip -o design-restore.zip -d ~/.claude/skills
# 若从源码目录安装：cp -r <本目录> ~/.claude/skills/design-restore

# Codex CLI（个人全局生效）
mkdir -p ~/.codex/skills
unzip -o design-restore.zip -d ~/.codex/skills

# 仅在单个前端项目内生效（以 Claude Code 为例）
mkdir -p <你的项目>/.claude/skills
unzip -o design-restore.zip -d <你的项目>/.claude/skills
```

### 2. 安装运行依赖（开箱即用 / 一键脚本）

- **零手动操作（推荐）**：解压后可直接开始向 AI 助手发 Figma 链接；首次运行或遇到 `PILLOW_MISSING` / `PLAYWRIGHT_MISSING` / `BROWSER_LAUNCH_FAILED` 时，AI 会自动在 Skill 目录内执行 `python3 scripts/doctor.py --install` 并续跑，且 `measure.py` / `export_assets.py` 会自动无缝切入 `<skill>/.venv`，**全程不改动任何业务项目**。
- **手动提前初始化**（进入安装后的 `design-restore` 目录）：

```bash
cd ~/.claude/skills/design-restore

# 一键体检并自动安装缺失依赖（缺啥装啥、已装自动跳过；自动创建 .venv 避免 macOS PEP 668 冲突；有本机 Chrome 自动跳过 150MB Chromium 下载）
npm run setup
```

> **提示**：如只想只读检查不安装，运行 `python3 scripts/doctor.py`。如果本机已安装 Google Chrome，会自动跳过 150MB Chromium 下载，`measure.py` 会在缺少 Playwright Chromium 时自动回退复用本机 Chrome（无需手动加 `--channel chrome`）；如需强制下载 Playwright Chromium，执行 `python3 scripts/doctor.py --install --force-chromium`。

### 3. 配置 Figma 只读访问令牌

1. 打开 Figma → 左上角头像 → **Settings → Security → Personal access tokens** → **Generate new token**。
2. 权限只需勾选 **File content: Read-only**，复制生成的 `figd_...` 令牌。
3. 在启动 AI 助手的终端环境中设置环境变量 `FIGMA_ACCESS_TOKEN`（**切勿将令牌粘贴到聊天窗口或写入项目文件**）：

**方式 A：macOS 钥匙串托管（推荐，令牌不以明文落盘）**

```bash
# 1. 存入系统钥匙串（执行后按提示粘贴令牌，输入过程不回显）
security add-generic-password -a "$USER" -s figma-access-token -w

# 2. 让终端自动从钥匙串读取
echo 'export FIGMA_ACCESS_TOKEN="$(security find-generic-password -a "$USER" -s figma-access-token -w 2>/dev/null)"' >> ~/.zshenv
```

**方式 B：常规 Shell 环境变量（macOS / Linux）**

```bash
export FIGMA_ACCESS_TOKEN="figd_你的只读令牌"
```

---

## 1 分钟免令牌离线验证

无需 Figma 令牌，直接用内置的优惠券卡片示例验证本机环境与测量链路是否正常：

```bash
mkdir -p /tmp/dr-demo && cd /tmp/dr-demo
SKILL=~/.claude/skills/design-restore

# 1. 从离线 JSON 编译设计事实与 CSS 大纲
python "$SKILL/scripts/figma_fetch.py" \
  --from-json "$SKILL/examples/coupon-card/figma-nodes.json" \
  --reference "$SKILL/examples/coupon-card/reference.png"

cat .design-restore/EXAMPLEcoupon_1-1/outline.txt

# 2. 测量正确实现 → 预期输出 conclusion: RESTORED (fidelity 1.000)
python "$SKILL/scripts/measure.py" \
  --design .design-restore/EXAMPLEcoupon_1-1 \
  --url "file://$SKILL/examples/coupon-card/correct.html"

# 3. 测量带缺陷实现 → 预期输出 conclusion: NOT_RESTORED，精准指出 5 处属性差异与缺失图标
python "$SKILL/scripts/measure.py" \
  --design .design-restore/EXAMPLEcoupon_1-1 \
  --url "file://$SKILL/examples/coupon-card/buggy.html"
```

---

## 使用指南（典型场景与提问示例）

在**目标前端项目根目录**启动 AI 助手，直接用自然语言发任务即可。

### 场景 1：单张画板直接还原（带 `node-id`）

在 Figma 中右键要还原的画板选择 **Copy link to selection**（链接含 `node-id=...`）：

> 按这个 Figma 设计稿在 `src/pages/appointment` 下实现预约详情页，并挂到 `/appointment` 路由上，完成后跑浏览器测量验收：
> https://www.figma.com/design/xxxx/App?node-id=96-21556

### 场景 2：PRD 需求文档 + 整文件 Figma 映射与拆分还原

当你只有整份 Figma 文件链接（或大 Section）和一份需求文档时：

> 按 `docs/iteration-3-prd.md` 的一期需求，在这个 Figma 文件里找到对应的画板，先给我列一份“需求 ↔ Figma 节点映射与拆分表”（有重名稿或缺设计的状态先让我确认），确认后逐个还原并测量验收：
> https://www.figma.com/design/xxxx/App-Design-Master

### 场景 3：超长落地页自动分块还原

当单张页面高度达到三五千像素、包含多个业务模块时：

> 这个落地页很长，请先用 `figma_index` 查看它的子区块并拆分成几个子任务，逐块还原和测量达标后，再做一次整页测量：
> https://www.figma.com/design/xxxx/Landing?node-id=2-13683

### 场景 4：Monorepo 子包项目还原

> 在 `apps/web` 子包里按这个设计稿实现商品筛选栏，优先复用项目里已装的组件库和 CSS 变量：
> https://www.figma.com/design/xxxx/Shop?node-id=12-345

### 场景 5：对已有页面做“还原度体检”与精修

> 本地服务已经跑在 `http://localhost:5173/checkout` 了，请对照这个 Figma 链接测量当前页面的还原度，把差异列出来并修到达标：
> https://www.figma.com/design/xxxx/Shop?node-id=45-678

### 场景 6：只读盘点 PRD 设计覆盖度或提取规范（不改代码）

> 只读分析，不要改项目代码：对照这段需求列表检查这个 Figma 文件里哪些状态已经有设计稿、哪些缺失，并导出目标画板的颜色和字号清单：
> https://www.figma.com/design/xxxx/DesignSystem

---

## 6 步工作流与产物说明

当你发起还原请求后，AI 助手会先调用宿主内置的任务清单工具（如 Claude Code 的 `TodoWrite`、Codex CLI 的 `update_plan` 等）**列出可视化 TodoList 执行计划**（遇到多画板拆分还会动态展开 `T1 / T2 / ...` 子任务），再按 [SKILL.md](SKILL.md) 逐项打钩推进 **6 步闭环**：

| 步骤 | 动作 | 使用的脚本 / 规则 |
|---|---|---|
| **1. 范围映射与拆分** | **单节点直通**（直接进第 2 步）；若为 **PRD + 大文件 / 超长画板**，先拉浅层画板目录，输出《需求 ↔ 节点映射与拆分表》，确认后用 `tasks.py set` 登记节点（可选 `@目录` 与 `^依赖`）并用 `tasks.py prefetch` 批量并发预拉取全部画板，按无冲突波次推进 | `figma_index.py` + `tasks.py` + [requirement-mapping.md](references/requirement-mapping.md) |
| **2. 读设计与看项目** | 编译目标节点的 Design IR、逐行 CSS 大纲（含自由画布重排、2D Grid 推断、图片 `crop` 与富文本 `segments`）、`skeleton.html` 参考蓝图、色板与 2x 参考图；只读识别项目框架、本地与 Monorepo workspace 共享组件（含 Props / Slots）、UI/图标库与 CSS 变量 | `figma_fetch.py` + `detect_project.py` |
| **3. 选型与导出资源** | 对照 Figma 主组件真名与本地组件 `propTypes`，按 **L1 变体直配 → L2 局部换肤 → L3 行为壳 + 触发器 → L4 原生实现** 选型；按字节去重导出 SVG/PNG 图形并生成 `asset_manifest.txt` | `export_assets.py` + [component-selection.md](references/component-selection.md) |
| **4. 编码实现** | 以 `skeleton.html` 锚定结构与层序，按宿主页兄弟宽度与项目规则做自适应流式转译，交付真实可交互 `PageView` 并加齐 `data-figma-node="<节点ID>"` | [layout-rules.md](references/layout-rules.md) + [css-mapping.md](references/css-mapping.md) + [interaction-and-state.md](references/interaction-and-state.md) |
| **5. 浏览器测量** | 在 DPR 2 下截图并采集计算样式，输出整体指标、三联对照图 `compare.png`、差异区块排名、逐节点属性差异、宿主对齐与面板防溢出巡检 | `measure.py` |
| **6. 修复与交付** | 按“上方传导位移 → 尺寸 → 颜色/字重/圆角 → 图标”优先级**最多修复 3 轮**（对比跨轮次 `delta`）；多任务用 `tasks.py summary` 自动核对全部子任务测量报告；按需清除节点标记并输出报告 | `measure.py` + `tasks.py` + `clean_markers.py` + [repair-round.md](references/repair-round.md) |

### `.design-restore/` 目录结构

所有缓存与测量产物统一保存在目标项目的 `.design-restore/` 下（首次运行自动生成 `.design-restore/.gitignore` 忽略全部内容，不污染 Git 工作区）：

```text
.design-restore/
├── .gitignore
├── cache/                            # Figma API 响应缓存（重跑免重复请求）
├── project.json                      # detect_project.py 产出的项目环境与 CSS 变量全集
├── tasks.json                        # tasks.py 产出的多任务拆分账本（可选，支持断点续跑与自动汇总）
├── log.jsonl                         # 历次测量的时间线记录（仅供追溯，不阻断任何操作）
├── <fileKey>_index/                  # figma_index.py 产出的整文件/大区块浅层目录
│   ├── index.txt                     # 人类与 AI 可读的 Page / Section / Frame 目录与文案预览
│   ├── index.json                    # 结构化目录树
│   └── thumbnails/                   # 可选的 1x 候选画板缩略图（--thumbnails）
└── <fileKey>_<nodeId>/               # figma_fetch.py 产出的单个设计节点事实与测量记录
    ├── outline.txt                   # 逐节点大纲：视觉重排顺序、相对 box、CSS 声明、图片 crop、富文本 segments
    ├── skeleton.html                 # 确定性 HTML+CSS 参考蓝图（含精确分栏宽度、2D Grid、浮层坐标与完整 data-figma-node）
    ├── palette.json                  # 颜色、文字样式、圆角、间距、阴影频次表（用于对齐项目 Token）
    ├── graphics.json                 # 需导出为 SVG/PNG 的图形根节点与位图填充清单
    ├── assets.json                   # export_assets.py 产出的导出文件映射与去重 JSON
    ├── asset_manifest.txt            # 精简的文件 ↔ 节点尺寸接线速查表（折叠重复复用节点，供组件与 Mock 数据直接 import）
    ├── design.json                   # 完整 Design IR 2.0 结构数据
    ├── reference.png                 # Figma 导出的 2x 基准参考图
    └── measure/<timestamp>/          # 每次运行 measure.py 生成的快照
        ├── compare.png               # 三联并排对照图（左 Reference | 中 Actual | 右 Diff，供多模态模型单次读图自查）
        ├── actual.png                # 浏览器实测 2x 截图
        ├── diff.png                  # 差异热图（浅底 + 红色高亮变化像素）
        └── report.json               # 完整结构化测量报告、visualFocus 与跨轮次 delta
```

---

## 命令行工具参考

你也可以在终端直接单独调用这 7 个脚本（均在目标项目根目录下执行，以下 `$SKILL` 指本 Skill 安装目录）：

### 1. `figma_index.py` — 整文件 / 大画板轻量目录索引

```bash
# 整文件目录（链接无需带 node-id，自动展开 Page 与 Section）
python "$SKILL/scripts/figma_index.py" "https://www.figma.com/design/<fileKey>/<name>"

# 对某个 Section 或超长画板下钻查看子区块
python "$SKILL/scripts/figma_index.py" "https://www.figma.com/design/<fileKey>/<name>?node-id=99-1" --depth 3

# 为重名/疑似新旧稿候选节点渲染 1x 缩略图以便判别
python "$SKILL/scripts/figma_index.py" "https://www.figma.com/design/<fileKey>/<name>" --thumbnails 10:2,10:8
```

### 2. `figma_fetch.py` — 读取单个目标节点并编译设计事实

```bash
python "$SKILL/scripts/figma_fetch.py" "https://www.figma.com/design/<fileKey>/<name>?node-id=1-23"
```

常用参数：
- `--file-key <key> --node-id <1:23>`：不传完整 URL 时直接指定文件与节点 ID
- `--project <dir>`：指定目标项目根目录（默认当前目录）
- `--refresh`：忽略本地缓存，强制重新请求 Figma API
- `--no-reference`：只编译结构数据，跳过渲染 `reference.png`
- `--from-json <nodes.json> [--reference <ref.png>]`：离线模式，无需联网和令牌

### 3. `detect_project.py` — 识别项目技术栈、本地组件与 Token

```bash
python "$SKILL/scripts/detect_project.py"                     # 单包项目
python "$SKILL/scripts/detect_project.py" . --package apps/web # Monorepo 子包（自动扫描关联的 workspace UI 包）
```

直接在标准输出与 `.design-restore/project.json` 中返回框架、已装 UI/图标库（自动标注 `workspace-wrapper` 封装库、`base-library` 底层库及 `:where()` 低权重标识 `cssWhere`）、Monorepo `workspace:*` 共享包置顶的本地组件清单（`localComponents`，含入口文件、`props`、`propTypes`、`extends` 与 Vue `slots`）、项目响应式断点与布局壳层（`layoutAdaptation`，含 `@media` / Tailwind `screens` 断点与 `Layout` 壳层 `minWidth / maxWidth`）、CSS 变量数量与启动命令。

### 4. `export_assets.py` — 导出图标与位图资源

```bash
python "$SKILL/scripts/export_assets.py" \
  --design .design-restore/<fileKey>_<nodeId> \
  --out src/assets/figma
```

常用参数：`--ids 1:40,1:41`（仅导出指定节点）、`--no-fills`（跳过照片等位图填充）。

### 5. `measure.py` — 真实浏览器截图与属性级验收

```bash
# 测量默认视图
python "$SKILL/scripts/measure.py" \
  --design .design-restore/<fileKey>_<nodeId> \
  --url http://localhost:5173/your-route

# 测量交互态画板（按传入顺序依次执行填充、悬停、点击打开弹窗/切换 Tab 后再截图比对）
python "$SKILL/scripts/measure.py" \
  --design .design-restore/<fileKey>_<modalNodeId> \
  --url http://localhost:5173/your-route \
  --fill 'input[name="promo"]=VIP' \
  --click "#open-coupon-modal"
```

常用参数：
- `--batch <cases.json | '[...]'>`：多节点 / 多交互态批量测量。将批次内所有页面及各自的 `--responsive` 视口合并进 **1 次 Chromium 冷启动**（通过隔离的 `BrowserContext` 依次采集），大幅缩短多画板与多视口验收耗时
- `--node-id <1:23>`：仅测量已拉取整页设计中的某个内部子区块/弹窗子树（自动从整页 `reference.png` 裁切该子区块并限定属性/图形比对范围）
- `--responsive [1280x800,1920x1080]` + `--responsive-strategy <auto|fill|capped|stepped|scale|scroll>`：在源视口像素验收之外，自动在多档屏幕视口执行纯布局响应式验收（检查窄屏横向溢出、新增文字裁切、元素丢失以及宽屏是否写死画板宽未铺满或未居中，保存 `responsive-<width>.png` 截图）
- `--mask-nodes <1:10,1:11>`：遮罩真实后端接口返回的动态业务图片/视频/二维码节点像素（不稀释未遮罩 UI 区域的误差率，不跳过容器宽高与圆角属性检查；结论如实记入 `RESTORED_WITH_GAPS` 并保留未遮罩原始分 `visual.unmasked`）
- `--click <selector>` / `--hover <selector>` / `--fill <selector>=<text>`：截图前触发交互动作（均可重复传入，严格按命令行先后顺序执行，用于验收弹窗、抽屉、Tab、下拉菜单、Hover 及表单报错态）
- `--selector ".card"`：显式指定要截图的根元素选择器（默认查找 `[data-figma-node="<根节点ID>"]`，支持 `<body>` 顶层 Teleport/Portal 弹窗）
- `--viewport 1440x900`：指定浏览器视口宽高（默认按设计稿宽度自动推断）
- `--wait-for ".loaded"` / `--wait-ms 500`：等待异步内容出现或额外静置后再采集
- `--storage-state <auth.json>`：注入 Playwright 标准登录会话快照（同时恢复 `Cookie` 与 `localStorage`，通吃账号密码、扫码、SSO 等各类登录；若项目存在 `.design-restore/auth.json` 会自动加载，传 `none` 可显式禁用；首次可用 `npx playwright open <url> --save-storage=.design-restore/auth.json` 人工登录一次生成）
- `--header "Name: Value"`：附加自定义 HTTP 请求头（可重复传入，**仅发往与被测页面同源 `origin` 的请求**，不会泄漏给第三方图片/字体 CDN，也不会把凭证值写入 `report.json`）
- `--channel chrome`：复用本机已安装的 Google Chrome
- `--json`：在标准输出打印完整 `report.json`

### 6. `tasks.py` — 多子任务波次规划、批量并发预拉取与只读汇总（零门禁耦合）

```bash
# 登记拆分出的子任务（兼容纯 "标题=nodeId"；可选 @目录边界 与 ^前置任务ID 以启用波次并行规划）
python "$SKILL/scripts/tasks.py" set --url "https://www.figma.com/design/<fileKey>/<name>" \
  "公共导航壳层=96:21500@src/layouts,src/router" \
  "预约主页=96:21556@src/pages/appointment^T1" \
  "取消弹窗=96:21800@src/pages/appointment/CancelModal.tsx^T2" \
  "订单中心=96:22100@src/pages/orders^T1" \
  "异常空状态=MISSING"

# 同 fileKey 单次批量请求 /nodes 与 /images + 多线程并发下载全部 2x reference.png 并编译设计事实
python "$SKILL/scripts/tasks.py" prefetch --workers 4

# 中途追加或经用户确认跳过某项
python "$SKILL/scripts/tasks.py" add "筛选抽屉=96:21950@src/pages/appointment/FilterDrawer.tsx^T2"
python "$SKILL/scripts/tasks.py" skip T3 --reason "用户确认二期实现"

# 自动汇总实测分数、无冲突执行波次 waves、当前可并行波次 readyWave 与测量后源码改动提示（永远退出码 0）
python "$SKILL/scripts/tasks.py" summary
```

### 7. `clean_markers.py` — 清除源码中的节点标记

```bash
python "$SKILL/scripts/clean_markers.py"          # 预览将清理哪些文件与标记数量（不改文件）
python "$SKILL/scripts/clean_markers.py" --apply  # 执行清理
```

### 内置还原知识库（`references/`）

| 文档 | 内容 |
|---|---|
| [interaction-and-state.md](references/interaction-and-state.md) | 可交互 `PageView` 交付标准：语义控件无损像素重置、组件内 `useState`/`ref` 状态、结构化 Mock 与对外 `View Contract` Props |
| [requirement-mapping.md](references/requirement-mapping.md) | PRD ↔ 大型 Figma 两段式探索、历史稿剔除、缺失识别与子任务拆分表规范 |
| [reading-figma.md](references/reading-figma.md) | 如何解读 `outline.txt` / `design.json`、FIXED/HUG/FILL 尺寸模式、富文本 `segments` 与图片 `crop` |
| [component-selection.md](references/component-selection.md) | React / Vue 3 存量组件选型优先级、Figma 变体到组件 Props 的映射、主题覆盖顺序 |
| [layout-rules.md](references/layout-rules.md) | 画板宽度与业务壳层容器的关系、弹性流布局、Flex 子项收缩与溢出防坑清单 |
| [css-mapping.md](references/css-mapping.md) | Figma 图层属性到 CSS 的精确映射（内外描边、渐变投影、多层背景、单行/多行截断） |
| [design-fidelity.md](references/design-fidelity.md) | 还原完整性原则、矢量子树与装饰层合图策略、无 Auto Layout 画板的流式重构方法 |
| [icon-and-assets.md](references/icon-and-assets.md) | 图标库复用判定、原件导出与去重、禁止手绘 SVG 路径、组件自带图标替换方法 |
| [repair-round.md](references/repair-round.md) | 3 轮修复方法论、测量前页面状态固定、传导位移优先修复顺序、`delta` 与 `diff.png` 解读 |

---

## 验收结论与判定标准

| 结论 | 判定条件 | 含义 |
|---|---|---|
| **`RESTORED`** | 测量有效，`fidelity ≥ 0.90`，`changedPixelRatio ≤ 0.10`，且 `unmeasured` 为空 | 视觉还原达标，所有校验项均已完成实测 |
| **`RESTORED_WITH_GAPS`** | 两个视觉指标均达标，但存在未测量项（`unmeasured` 非空） | 视觉整体达标，但存在本机缺失设计字体、静态资源请求失败或部分节点未定位到 DOM 等缺口，需人工知悉 |
| **`NOT_RESTORED`** | 任一视觉指标未达标，或测量本身无效（如截图全白/全透明） | 存在明显视觉还原偏差，报告中会列出差异最大的区块与具体属性偏差 |

- **指标定义**：
  - `fidelity` = `1 - RMS(ΔR, ΔG, ΔB, ΔA) / 255`（RGBA 四通道均方根误差的补数）。
  - `changedPixelRatio` = 任一 RGB 通道差值 `> 8`（满量程 255）的像素占总像素比例。
  - `textMasked`：报告中同步附带将所有文字区域涂灰排除后的配对指标，方便区分差异来自布局/配色还是跨平台字体渲染。
  - 参考图与浏览器截图均固定在 **2x / DPR 2** 下原尺寸比对（尺寸不一致时仅在右下边缘补背景色对齐画布，绝不缩放重采样）。

---

## 常见问题排障

| 错误码 / 现象 | 原因 | 解决办法 |
|---|---|---|
| `FIGMA_TOKEN_MISSING` | 当前环境未读到 `FIGMA_ACCESS_TOKEN` | 在启动 AI 助手的终端设置环境变量后**重启助手会话** |
| `FIGMA_FORBIDDEN` | 令牌失效、无 `File content` 读取权限，或账号无权访问该设计稿 | 检查令牌有效期及对应 Figma 账号能否在浏览器打开该链接 |
| `FIGMA_TARGET_MISSING` / `FIGMA_NOT_FOUND` | `figma_fetch` 缺少 `node-id` 或节点已被删除 | 只有整文件链接时先运行 `figma_index.py` 查找画板 `nodeId` |
| `FIGMA_RATE_LIMITED` | 触发 Figma API 速率限制（自动重试后仍受限） | 稍等 1 分钟重跑；已拉取的响应保存在 `.design-restore/cache/` 中，不会重复请求 |
| `PILLOW_MISSING` / `PLAYWRIGHT_MISSING` / `BROWSER_LAUNCH_FAILED` | 缺少 Pillow、Playwright 或浏览器二进制 | 在 Skill 目录运行 `npm run setup`（或 `python3 scripts/doctor.py --install`）；有本机 Chrome 时会自动回退复用 |
| `QA_REFERENCE_TRANSPARENT` | 透明底参考图未检测到不透明宿主底色而回退为 `#ffffff`，暗色主题下可能误报高 Diff | 测量时显式传入 `--ref-bg "#rrggbb"` 指定真实页面底色 |
| 首次打开页面被新手引导/协议/活动弹窗遮挡 | 业务页存在偶现前置弹窗 | 测量时传入 `--dismiss "<selector>"`（可重复，支持 `text=...`，不存在时静默跳过） |
| `PAGE_UNREACHABLE` | 本地开发服务器未启动、端口不对或路由需要登录 | 先确认浏览器能正常打开传给 `--url` 的地址 |
| `ACTION_TARGET_NOT_FOUND` / `ACTION_TARGET_AMBIGUOUS` | `--click` / `--hover` / `--fill` 指定的触发元素未出现或匹配到了多个元素 | 检查前置动作顺序与触发元素选择器的唯一性 |
| `SELECTOR_NOT_FOUND` / `SELECTOR_AMBIGUOUS` | 页面中找不到根节点的 `data-figma-node`（或匹配到了多个元素） | 给实现根节点加上唯一的 `data-figma-node="<根ID>"`，或通过 `--selector` 显式传入选择器 |
| 数值达标但结论为 `RESTORED_WITH_GAPS`，提示 `design fonts not available` | 设计稿使用的字体（如 `Inter`、`SF Pro Text`）在页面或本机未安装，浏览器回退到了系统字体 | 在项目中引入对应 `@font-face` Web 字体，或确认字体差异可接受后按现状交付 |

---

## 数据安全与边界

- **凭据不落盘**：`FIGMA_ACCESS_TOKEN` 仅从进程环境变量读取，通过 `X-Figma-Token` 请求头发送，绝不写入 URL、缓存文件、日志或报告；任何标准输出与错误日志中的 `figd_*` 字样均自动脱敏为 `***`。
- **写入隔离**：所有文件写入强制校验路径位于目标项目根目录之内；拒绝 `..` 目录穿越与指向项目外的符号链接逃逸（`UNSAFE_PATH`），拒绝写入 `.git`、`node_modules`、`.env*` 及各类私钥证书文件（`PROTECTED_PATH`）。
- **零隐式篡改**：不自动执行 `npm install` 修改项目依赖，不主动改写项目业务配置。
- **出网范围**：仅在执行 `figma_index.py` / `figma_fetch.py` / `export_assets.py` 时访问 `api.figma.com` 及其签名资源地址，在执行 `measure.py` 时访问你指定的 `--url`。

## 已知限制

- 有对应 Figma 画板的交互态（弹窗、抽屉、Tab、Hover、报错态）均可通过 `--click` / `--hover` / `--fill` 触发并逐态量化验收；**没有独立 Figma 画板**的纯业务逻辑（如点击关闭弹窗消失、接口翻页请求）不做像素比对，仅记录运行期控制台与页面报错。
- Vue 2 未纳入测试与支持目标。

---

## 开发与自测

```bash
pip install -r requirements.txt
npm install && npx playwright install chromium
python -B -m unittest discover -s tests -v
```

## 许可证

MIT License，详见 [LICENSE](LICENSE)。

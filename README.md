# D2C · Design to Code

[![License: MIT](https://img.shields.io/badge/License-MIT-green.svg)](LICENSE)
![Python 3.9+](https://img.shields.io/badge/Python-3.9%2B-blue)
![Node.js 18+](https://img.shields.io/badge/Node.js-18%2B-339933)
![React | Vue 3](https://img.shields.io/badge/React%20%7C%20Vue%203-supported-61dafb)

[English](README.en.md) | **中文**

> 给 AI 编程助手用的 Figma 设计还原 Skill：在**你现有的** React / Vue 3 项目里，把设计稿写成可交互的真实组件，再用**真实浏览器测量**判断“到底还原了没有”。

**一句话说明**：你把 Figma 链接（可附带 PRD）发给 Claude Code / Codex 等 AI 助手，它会按这个 Skill 的流程：找到要做的画板 → 读取精确的设计数据 → 复用项目里已有的组件和 Token 写代码 → 打开浏览器截图并逐项比对 → 根据差异修复。最终是否“已还原”由脚本按固定阈值计算，**AI 不能自己宣布完成**。

---

## 目录

- [解决什么问题](#解决什么问题)
- [工作原理](#工作原理)
- [效果对比](#效果对比)
- [核心特性](#核心特性)
- [支持范围](#支持范围)
- [快速开始](#快速开始)
- [使用示例](#使用示例)
- [6 步工作流](#6-步工作流)
- [验收结论与判定标准](#验收结论与判定标准)
- [命令行工具参考](#命令行工具参考)
- [常见问题排障](#常见问题排障)
- [数据安全与边界](#数据安全与边界)
- [开发与自测](#开发与自测)

---

## 解决什么问题

用 AI 做“设计稿转代码”时，通常会遇到这四个问题：

| 常见问题 | D2C 的做法 |
|---|---|
| 给了整个 Figma 文件和一份 PRD，AI 不知道该做哪张画板 | 先生成整文件的画板目录，输出《需求 ↔ 节点映射表》，标出重名旧稿和缺失设计，确认后再动手 |
| 生成的代码不用项目已有的组件库、CSS 变量，全是新写的 `<div>` | 只读扫描项目，按 L1→L4 四级顺序优先复用已有组件和 Token |
| AI 看一眼截图就说“已完美还原” | 结论由 `measure.py` 按固定阈值计算，并列出具体哪个节点、哪个属性差多少 |
| 工具检查太严，换一个工程结构就卡住 | 除了路径与凭据安全，其他检查都**只报告、不阻断**，任何工程都能跑完整个流程 |

---

## 工作原理

整个过程分三个阶段：**看懂 → 动手 → 验收**。验收不通过就回到“动手”阶段定向修复，直到达标。

```mermaid
%%{init: {"flowchart": {"nodeSpacing": 20, "rankSpacing": 28, "padding": 6}, "themeVariables": {"fontSize": "13px"}}}%%
flowchart LR
    IN(["Figma 链接"]) --> S1["🔍 看懂<br/>确定范围 · 读设计 · 看项目"] --> S2["🛠️ 动手<br/>选组件 · 导资源 · 写代码"] --> S3["📏 验收<br/>浏览器截图 · 逐项比对"]
    S3 -- 达标 --> OK(["✅ 交付"])
    S3 -. "未达标 · 最多 3 轮" .-> S2

    classDef io fill:#1F2937,stroke:#1F2937,color:#FFFFFF
    class IN,OK io
    style S1 fill:#EEF4FF,stroke:#93B4FD,color:#1E3A8A
    style S2 fill:#ECFDF3,stroke:#86EFAC,color:#14532D
    style S3 fill:#FFF7ED,stroke:#FDBA74,color:#7C2D12
```

**脚本负责“量”，AI 负责“写”，是否达标由数字说了算。** 读取设计、扫描项目、浏览器测量和计算结论都由脚本完成；理解需求、选择组件、编写和修复代码由 AI 助手完成。各步骤的详细说明见 [6 步工作流](#6-步工作流)。

---

## 效果对比

真实业务案例（圣诞盲盒活动页 · 综合悬停态）：左为 Figma 设计稿，中为浏览器实测，右为差异热力图。本例还原度 **0.910**、0 结构与图形告警——模板金框放大、礼物胶囊展开、人像替换浮层全部对齐；残余像素差异来自未开盒卡片的闪粉噪点插值和设计稿定制字体未安装的渲染回退，均如实记录。

![效果对比：左 Figma 设计稿 | 中 浏览器实测 | 右 差异热力图](docs/showcase/t4-interactive-hover-final-compare.png)

---

## 核心特性

- **PRD 与大型 Figma 文件对照**：支持不带 `node-id` 的整文件链接。几秒内生成 Page / Section / Frame 目录和文案预览，自动对照 PRD 找出对应画板、重名旧稿和缺失设计。
- **多画板批量拉取与并行规划**：同一文件的多个画板合并成一次 API 请求，多线程下载 2x 参考图。节点数特别多的画板会自动拆批、分层拉取再拼接。根据各任务的落地目录（`@scope`）和依赖关系（`^T1`）自动规划可以并行执行的“波次”。
- **精确的设计数据（`outline.txt` + `skeleton.html`）**：过滤隐藏图层；对没有 Auto Layout 的自由画布，按视觉顺序重排并推断 Flex / Grid 布局；生成一份带完整 `data-figma-node` 标记和精确尺寸的 HTML 参考骨架。即使是不能看图的模型，也能依据它还原复杂布局。同时支持富文本分段样式、图片裁切和光晕模糊效果。
- **逐属性比对，不只给一个相似度分数**：读取浏览器的 `getComputedStyle` 实测值，和 Figma 设计值逐项比对（字号、颜色、圆角、位置、尺寸等），并输出 3×3 区域差异网格、结构问题预警和修复建议。纯文本模型也能定位问题。
- **结论不能伪造**：`RESTORED` / `RESTORED_WITH_GAPS` / `NOT_RESTORED` 的阈值写死在脚本里，无法通过参数放宽。每次测量都会生成三联对照图 `compare.png`（设计稿 | 实现 | 差异），以及和上一轮相比的变化（已解决 / 仍存在 / 新出现的问题）。
- **优先复用项目已有组件（L1→L4）**：自动识别 Monorepo 共享 UI 包、二次封装库和底层组件库，按以下顺序选择实现方式：
  - **L1**：组件变体直接对应设计（如 `<Button type="primary">`）
  - **L2**：组件 + 局部样式覆盖
  - **L3**：借用组件的行为（如弹窗开关、焦点管理），外观自定义
  - **L4**：非控件类容器才用原生元素实现
- **贴合宿主页面**：容器宽度优先对齐页面中的同级模块和项目已有的响应式规则。测量时会检查宽度和宿主不一致（`HOST_WIDTH_MISMATCH`）以及控件超出面板（`PANEL_OVERFLOW`）。
- **交付可交互的组件**：输入框可以输入，按钮可以点击，Tab 可以切换，并通过 Props 暴露回调。测量时会扫描并提示“看起来是按钮但其实是死 `<div>`”的控件。

---

## 支持范围

| 维度 | 支持情况 |
|---|---|
| **前端框架** | React、Vue 3（单包工程，或用 `--package` 指定 Monorepo 子包） |
| **UI 组件库识别** | Ant Design、Material UI、MUI Joy、Chakra UI、Arco Design、TDesign、Mantine、Radix Themes、Headless UI、shadcn/ui、Element Plus、Ant Design Vue、Naive UI、Vuetify、Vant、PrimeVue、Quasar；也支持不用 UI 库的项目 |
| **图标库识别** | Ant Design Icons、Material Icons、Element Plus Icons、Lucide、React Icons、Heroicons、Iconify、Tabler、Phosphor |
| **样式方案识别** | Tailwind CSS、UnoCSS、CSS Modules、Sass、Less、styled-components、Emotion、vanilla-extract |
| **AI 助手** | Claude Code、Codex CLI，以及其他支持 `SKILL.md` 规范、能执行终端命令的 AI 编程助手 |
| **运行环境** | Python 3.9+（只依赖 `Pillow`）、Node.js 18+、Playwright Chromium 或本机已安装的 Google Chrome |

---

## 快速开始

### 第 1 步：安装 Skill

```bash
git clone https://github.com/anxy352/d2c.git
```

> 也可以在 GitHub 页面点 **Code → Download ZIP** 下载，解压后把目录名改成 `d2c`。

把目录复制到 AI 助手的 Skills 目录：

```bash
# Claude Code（对所有项目生效）
mkdir -p ~/.claude/skills && cp -r d2c ~/.claude/skills/d2c

# Codex CLI（对所有项目生效）
mkdir -p ~/.codex/skills && cp -r d2c ~/.codex/skills/d2c

# 只对某个项目生效（以 Claude Code 为例）
mkdir -p <你的项目>/.claude/skills && cp -r d2c <你的项目>/.claude/skills/d2c
```

### 第 2 步：安装运行依赖（可以跳过）

**不需要手动操作**。第一次使用时，如果缺少依赖，AI 助手会自动在 Skill 目录里运行 `python3 scripts/doctor.py --install` 补齐，然后继续任务。

如果想提前装好：

```bash
cd ~/.claude/skills/d2c
npm run setup        # 检查并安装缺少的依赖，已安装的会跳过
```

这个命令会做以下事情，**所有内容都只装在 Skill 目录里，不会改动你的业务项目**：

- 创建 `<skill>/.venv` 并安装 Pillow（避免 macOS PEP 668 报错）。之后 `measure.py` 和 `export_assets.py` 会自动使用这个虚拟环境。
- 在 Skill 目录运行 `npm install` 安装 Playwright。
- 如果本机已经装了 Google Chrome，就跳过约 150MB 的 Chromium 下载，测量时直接用本机 Chrome。

> **提示**：只想检查不安装，运行 `python3 scripts/doctor.py`。即使有本机 Chrome 也想下载 Playwright Chromium，运行 `python3 scripts/doctor.py --install --force-chromium`。

### 第 3 步：配置 Figma 只读令牌

1. 打开 Figma → 左上角头像 → **Settings → Security → Personal access tokens** → **Generate new token**。
2. 权限只勾选 **File content: Read-only**，复制生成的 `figd_...` 令牌。
3. 在**启动 AI 助手的终端**里设置环境变量 `FIGMA_ACCESS_TOKEN`。

> [!WARNING]
> 不要把令牌粘贴到聊天窗口里，也不要写进项目文件。

**方式 A：macOS 钥匙串（推荐，令牌不会以明文保存在磁盘上）**

```bash
# 存入钥匙串（执行后按提示粘贴令牌，输入时不显示）
security add-generic-password -a "$USER" -s figma-access-token -w

# 让每个新终端自动读取
echo 'export FIGMA_ACCESS_TOKEN="$(security find-generic-password -a "$USER" -s figma-access-token -w 2>/dev/null)"' >> ~/.zshenv
```

**方式 B：普通环境变量（macOS / Linux）**

```bash
export FIGMA_ACCESS_TOKEN="figd_你的只读令牌"
```

**方式 C：Windows PowerShell**

```powershell
[Environment]::SetEnvironmentVariable("FIGMA_ACCESS_TOKEN", "figd_你的只读令牌", "User")
```

设置完成后，需要**重新打开终端和 AI 助手会话**才会生效。

### 第 4 步：不用令牌，1 分钟验证环境

用内置的优惠券卡片示例，确认本机环境和测量流程能正常工作：

```bash
mkdir -p /tmp/d2c-demo && cd /tmp/d2c-demo
SKILL=~/.claude/skills/d2c

# 1. 用离线 JSON 生成设计数据
python3 "$SKILL/scripts/figma_fetch.py" \
  --from-json "$SKILL/examples/coupon-card/figma-nodes.json" \
  --reference "$SKILL/examples/coupon-card/reference.png"

cat .d2c/EXAMPLEcoupon_1-1/outline.txt

# 2. 测量正确的实现 → 预期：conclusion: RESTORED (fidelity 1.000)
python3 "$SKILL/scripts/measure.py" \
  --design .d2c/EXAMPLEcoupon_1-1 \
  --url "file://$SKILL/examples/coupon-card/correct.html"

# 3. 测量有问题的实现 → 预期：conclusion: NOT_RESTORED，列出 5 处属性差异和 1 个缺失图标
python3 "$SKILL/scripts/measure.py" \
  --design .d2c/EXAMPLEcoupon_1-1 \
  --url "file://$SKILL/examples/coupon-card/buggy.html"
```

---

## 使用示例

在**目标前端项目的根目录**启动 AI 助手，然后直接用自然语言描述任务。

<details open>
<summary><b>场景 1：还原单张画板</b>（链接带 <code>node-id</code>）</summary>

在 Figma 里右键画板，选择 **Copy link to selection**，得到带 `node-id=...` 的链接：

> 按这个 Figma 设计稿在 `src/pages/appointment` 下实现预约详情页，挂到 `/appointment` 路由上，完成后跑浏览器测量验收：
> https://www.figma.com/design/xxxx/App?node-id=96-21556

</details>

<details>
<summary><b>场景 2：PRD + 整个 Figma 文件</b></summary>

只有整份 Figma 文件链接和一份需求文档时：

> 按 `docs/iteration-3-prd.md` 的一期需求，在这个 Figma 文件里找到对应的画板，先列一份“需求 ↔ Figma 节点映射与拆分表”（有重名稿或缺设计的先让我确认），确认后逐个还原并测量验收：
> https://www.figma.com/design/xxxx/App-Design-Master

</details>

<details>
<summary><b>场景 3：超长落地页分块还原</b></summary>

页面高度有几千像素、包含多个业务模块时：

> 这个落地页很长，请先用 `figma_index` 查看它的子区块并拆成几个子任务，逐块还原并测量达标后，再做一次整页测量：
> https://www.figma.com/design/xxxx/Landing?node-id=2-13683

</details>

<details>
<summary><b>场景 4：Monorepo 子包</b></summary>

> 在 `apps/web` 子包里按这个设计稿实现商品筛选栏，优先复用项目里已装的组件库和 CSS 变量：
> https://www.figma.com/design/xxxx/Shop?node-id=12-345

</details>

<details>
<summary><b>场景 5：检查已有页面的还原度并修复</b></summary>

> 本地服务已经跑在 `http://localhost:5173/checkout` 了，请对照这个 Figma 链接测量当前页面的还原度，列出差异并修到达标：
> https://www.figma.com/design/xxxx/Shop?node-id=45-678

</details>

<details>
<summary><b>场景 6：只读分析（不改代码）</b></summary>

> 只读分析，不要改项目代码：对照这段需求列表，检查这个 Figma 文件里哪些状态已经有设计稿、哪些缺失，并导出目标画板的颜色和字号清单：
> https://www.figma.com/design/xxxx/DesignSystem

</details>

---

## 6 步工作流

发起任务后，AI 助手会先用自身的任务清单工具（如 Claude Code 的 `TodoWrite`、Codex CLI 的 `update_plan`）列出执行计划。如果是多画板任务，还会展开成 `T1 / T2 / ...` 子任务。然后按 [SKILL.md](SKILL.md) 逐项推进：

| 步骤 | 做什么 | 用到的脚本 / 规则 |
|---|---|---|
| **1. 确定范围** | 单张画板直接进入第 2 步。PRD + 大文件或超长画板时，先生成画板目录，输出《需求 ↔ 节点映射与拆分表》，确认后登记任务并批量预拉取 | `figma_index.py`、`tasks.py`、[requirement-mapping.md](references/requirement-mapping.md) |
| **2. 读设计、看项目** | 生成设计数据（大纲、参考骨架、色板、2x 参考图）；只读识别项目框架、组件库、本地组件及其 Props、CSS 变量和布局规则 | `figma_fetch.py`、`detect_project.py` |
| **3. 选组件、导资源** | 先列出每个控件的 L1→L4 选型表；导出 SVG / PNG（相同文件自动去重），生成 `asset_manifest.txt` | `export_assets.py`、[component-selection.md](references/component-selection.md) |
| **4. 写代码** | 按 `skeleton.html` 确定结构和层级，按项目规则做自适应布局；交付可交互组件，给关键元素加 `data-figma-node="<节点ID>"` | [layout-rules.md](references/layout-rules.md)、[css-mapping.md](references/css-mapping.md)、[interaction-and-state.md](references/interaction-and-state.md) |
| **5. 浏览器测量** | 在 DPR 2 下截图，读取计算样式，输出结论、差异区块排名、逐属性差异和 `compare.png` | `measure.py` |
| **6. 修复与交付** | 按“上方位移 → 尺寸 → 颜色/字重/圆角 → 图标”的顺序修复，**最多 3 轮**；多任务用 `tasks.py summary` 汇总；按需清除 `data-figma-node` 标记 | `measure.py`、`tasks.py`、`clean_markers.py`、[repair-round.md](references/repair-round.md) |

### 产物目录 `.d2c/`

所有缓存和测量结果都保存在目标项目的 `.d2c/` 目录下。首次运行时会自动创建 `.d2c/.gitignore`，并把 `.d2c/` 写入本地的 `.git/info/exclude`。这样它**不会出现在 `git status` 里，也不会修改你的 `.gitignore`**。

```text
.d2c/
├── cache/                     # Figma API 响应缓存，重跑时不用重复请求
├── project.json               # 项目环境：框架、组件库、本地组件、CSS 变量、布局规则
├── tasks.json                 # 多任务拆分记录（可选，支持断点续跑）
├── log.jsonl                  # 历次测量记录
├── <fileKey>_index/           # figma_index.py：整文件 / 大区块目录
│   ├── index.txt              #   可读的 Page / Section / Frame 目录与文案预览
│   ├── index.json             #   结构化目录树
│   └── thumbnails/            #   候选画板缩略图（--thumbnails）
└── <fileKey>_<nodeId>/        # figma_fetch.py：单个设计节点
    ├── outline.txt            #   ★ 先读这个：每个节点一行，含位置、CSS、图片裁切、富文本分段
    ├── skeleton.html          #   ★ 参考骨架：完整结构、精确尺寸和 data-figma-node 标记
    ├── palette.json           #   颜色、字体、圆角、间距、阴影的使用频次（用来对齐项目 Token）
    ├── graphics.json          #   需要导出为文件的图标、插画和位图
    ├── assets.json            #   export_assets.py 的导出结果
    ├── asset_manifest.txt     #   本地文件 ↔ 设计节点对照表
    ├── design.json            #   完整设计数据
    ├── reference.png          #   Figma 导出的 2x 参考图
    └── measure/<timestamp>/   #   每次测量的结果
        ├── compare.png        #     三联对照图：设计稿 | 实现 | 差异
        ├── actual.png         #     浏览器 2x 截图
        ├── diff.png           #     差异热图（红色为变化的像素）
        └── report.json        #     完整测量报告，含与上一轮的对比
```

---

## 验收结论与判定标准

| 结论 | 条件 | 含义 |
|---|---|---|
| ✅ **`RESTORED`** | 测量有效，`fidelity ≥ 0.90` 且 `changedPixelRatio ≤ 0.10`，没有附加检查失败，也没有未测量项 | 已还原 |
| ⚠️ **`RESTORED_WITH_GAPS`** | 以上检查都通过，但有未测量项 | 整体达标，但有些地方没法验证，需要人工确认（见下方） |
| ❌ **`NOT_RESTORED`** | 任一视觉指标未达标、附加检查失败，或测量本身无效（如截图全白） | 未还原，报告会列出差异最大的区块和具体属性 |

**附加检查**（任何一项失败都会判为 `NOT_RESTORED`）：

- `HOST_WIDTH_MISMATCH`：容器宽度和宿主页面的同级模块不一致
- `PANEL_OVERFLOW`：子控件超出了面板边框
- 使用 `--responsive` 时，其他屏幕宽度下出现横向溢出、文字被截断、元素丢失，或大屏下宽度被写死没有铺满

**常见的未测量项**（会导致 `RESTORED_WITH_GAPS`）：

- 设计稿用的字体在页面或本机没有安装，或字体加载失败
- 图片、字体、样式表请求失败
- 部分设计节点在页面里找不到对应元素
- 用 `--mask-nodes` 遮罩了动态图片区域
- 页面按宿主容器宽度自适应拉伸，水平方向的像素差异只用来参考

**指标说明**：

- `fidelity` = `1 − RMS(ΔR, ΔG, ΔB, ΔA) / 255`，即 RGBA 四通道均方根误差的补数，越接近 1 越好。
- `changedPixelRatio` = 任一 RGB 通道差值 `> 8`（满量程 255）的像素所占比例。
- `textMasked`：把文字区域涂灰后再算一次同样的指标，用来区分差异是来自布局/配色，还是来自不同系统的字体渲染。
- 参考图和截图都固定在 **2x / DPR 2** 下按原尺寸比对。尺寸不一致时只在右侧和下方补背景色，**不会缩放**。

> [!IMPORTANT]
> 阈值固定在脚本里，不能通过参数放宽。`RESTORED_WITH_GAPS` 和 `NOT_RESTORED` 都不算“已完成还原”。

---

## 命令行工具参考

所有脚本都可以在终端直接运行（在目标项目根目录执行，`$SKILL` 表示 Skill 的安装目录）。

| 脚本 | 作用 |
|---|---|
| [`figma_index.py`](#figma_indexpy--整文件--大画板目录) | 整文件 / 大画板目录 |
| [`figma_fetch.py`](#figma_fetchpy--读取单个节点的设计数据) | 读取单个节点的设计数据 |
| [`detect_project.py`](#detect_projectpy--识别项目技术栈组件与-token) | 识别项目技术栈、组件与 Token |
| [`export_assets.py`](#export_assetspy--导出图标与图片) | 导出图标与图片 |
| [`measure.py`](#measurepy--浏览器截图与逐属性验收) | 浏览器截图与逐属性验收 |
| [`tasks.py`](#taskspy--多任务拆分预拉取与汇总) | 多任务拆分、预拉取与汇总 |
| [`clean_markers.py`](#clean_markerspy--清除节点标记) | 清除 `data-figma-node` 标记 |
| [`doctor.py`](#doctorpy--环境检查与依赖安装) | 环境检查与依赖安装 |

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

### `export_assets.py` — 导出图标与图片

```bash
python3 "$SKILL/scripts/export_assets.py" --design .d2c/<fileKey>_<nodeId> --out src/assets/figma
```

参数：`--ids 1:40,1:41`（只导出指定节点）、`--no-fills`（跳过照片等位图）。导出后会生成 `asset_manifest.txt`，并把本地路径写回 `skeleton.html`。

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
| `--json` | 在终端输出完整的 `report.json` |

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

### `clean_markers.py` — 清除节点标记

```bash
python3 "$SKILL/scripts/clean_markers.py"                            # 预览要清理的文件和数量，不修改文件
python3 "$SKILL/scripts/clean_markers.py" --apply                    # 删除源码里的 data-figma-node
python3 "$SKILL/scripts/clean_markers.py" --apply --clean-artifacts  # 同时删除 .d2c/ 目录
```

### `doctor.py` — 环境检查与依赖安装

```bash
python3 "$SKILL/scripts/doctor.py"                          # 只检查（全部就绪时退出码为 0，有缺失时为 1）
python3 "$SKILL/scripts/doctor.py" --install                # 安装缺少的依赖（等同于 npm run setup）
python3 "$SKILL/scripts/doctor.py" --install --force-chromium
python3 "$SKILL/scripts/doctor.py" --json
```

### 内置还原规则（`references/`）

AI 助手执行到对应步骤时会读取这些文档：

| 文档 | 内容 |
|---|---|
| [requirement-mapping.md](references/requirement-mapping.md) | PRD 与大型 Figma 文件的对照方法、旧稿排除、缺失设计识别、任务拆分表格式 |
| [reading-figma.md](references/reading-figma.md) | 如何读 `outline.txt` / `design.json`、FIXED/HUG/FILL 尺寸模式、富文本分段和图片裁切 |
| [component-selection.md](references/component-selection.md) | React / Vue 3 组件选型顺序、Figma 变体到组件 Props 的对应、主题覆盖顺序 |
| [layout-rules.md](references/layout-rules.md) | 画板宽度和页面容器的关系、流式布局、Flex 子项收缩和溢出的常见问题 |
| [css-mapping.md](references/css-mapping.md) | Figma 图层属性到 CSS 的对应（内外描边、渐变、阴影、多层背景、文字截断） |
| [design-fidelity.md](references/design-fidelity.md) | 还原的完整性要求、矢量和装饰层的合图策略、没有 Auto Layout 的画板如何改写为流式布局 |
| [icon-and-assets.md](references/icon-and-assets.md) | 何时复用图标库、原件导出和去重、禁止手绘 SVG 路径 |
| [interaction-and-state.md](references/interaction-and-state.md) | 可交互组件的标准：语义化控件、组件内状态、结构化 Mock 数据、对外 Props |
| [repair-round.md](references/repair-round.md) | 3 轮修复的方法、测量前如何固定页面状态、修复顺序、如何读 `delta` 和 `diff.png` |

---

## 常见问题排障

| 错误码 / 现象 | 原因 | 解决办法 |
|---|---|---|
| `FIGMA_TOKEN_MISSING` | 没有读取到 `FIGMA_ACCESS_TOKEN` | 在启动 AI 助手的终端里设置环境变量，然后**重启助手会话** |
| `FIGMA_FORBIDDEN` | 令牌失效、没有 File content 读取权限，或账号无权访问该文件 | 检查令牌是否过期，以及这个 Figma 账号能否在浏览器里打开该链接 |
| `FIGMA_TARGET_MISSING` / `FIGMA_NOT_FOUND` | 链接没有 `node-id`，或节点已被删除 | 只有整文件链接时，先运行 `figma_index.py` 找到画板的 `nodeId` |
| `FIGMA_RATE_LIMITED` | 自动重试后仍然触发 Figma API 限流 | 等 1 分钟再重跑；已拉取的数据缓存在 `.d2c/cache/`，不会重复请求 |
| `PILLOW_MISSING` / `PLAYWRIGHT_MISSING` / `BROWSER_LAUNCH_FAILED` | 缺少 Pillow、Playwright 或浏览器 | 在 Skill 目录运行 `npm run setup`；本机有 Chrome 时会自动使用 |
| `PAGE_UNREACHABLE` | 开发服务器没启动、端口不对，或页面需要登录 | 先确认浏览器能打开 `--url` 指定的地址；需要登录的页面见 `--storage-state` |
| `SELECTOR_NOT_FOUND` / `SELECTOR_AMBIGUOUS` | 页面中找不到带根节点 `data-figma-node` 的元素，或找到了多个 | 给根元素加唯一的 `data-figma-node="<根ID>"`，或用 `--selector` 指定 |
| `ACTION_TARGET_NOT_FOUND` / `ACTION_TARGET_AMBIGUOUS` | `--click` / `--hover` / `--fill` 指定的元素没有出现，或匹配到多个 | 检查交互的先后顺序和选择器是否唯一 |
| `STORAGE_STATE_NOT_FOUND` / `STORAGE_STATE_INVALID` | 登录状态文件不存在或格式不对 | 重新运行 `npx playwright open <url> --save-storage=.d2c/auth.json` |
| `UNSAFE_PATH` / `PROTECTED_PATH` | 写入路径在项目外，或属于受保护的位置 | 换成项目内的普通目录 |
| `QA_REFERENCE_TRANSPARENT` | 参考图背景透明，默认按白色比对，深色页面可能误报差异 | 用 `--ref-bg "#rrggbb"` 指定页面的实际底色 |
| 页面被新手引导、协议、活动弹窗挡住 | 页面打开时会弹出前置弹窗 | 用 `--dismiss "<selector>"` 自动关闭 |
| 数值达标但结论为 `RESTORED_WITH_GAPS`，提示 `design fonts not available` | 设计稿用的字体（如 `Inter`、`SF Pro Text`）没有安装，浏览器用了其他字体 | 在项目里引入对应的 Web 字体；如果字体差异可以接受，也可以按现状交付 |

---

## 数据安全与边界

- **令牌不落盘**：`FIGMA_ACCESS_TOKEN` 只从环境变量读取，通过 `X-Figma-Token` 请求头发送，不会写进 URL、缓存、日志或报告。输出中出现的 `figd_*` 都会被替换成 `***`。
- **写入限制在项目内**：所有写入都会检查路径必须在目标项目根目录之内。不允许 `..` 跳出目录，也不允许通过符号链接写到项目外（`UNSAFE_PATH`）；不允许写入 `.git`、`node_modules`、`.env*` 和私钥证书类文件（`PROTECTED_PATH`）。
- **不修改项目依赖**：运行依赖只装在 Skill 目录里（`.venv`、`node_modules`），不会在你的项目里执行 `npm install`。AI 助手需要新增项目依赖、改全局样式或主题配置时，会先询问你。
- **网络访问范围**：只有 `figma_index.py`、`figma_fetch.py`、`export_assets.py`、`tasks.py prefetch` 会访问 `api.figma.com` 及其图片资源地址；`measure.py` 只访问你指定的 `--url`。

## 已知限制

- 有对应 Figma 画板的交互状态（弹窗、抽屉、Tab、Hover、报错状态）可以用 `--click` / `--hover` / `--fill` 触发后逐个测量。**没有对应画板**的交互逻辑（如点击关闭弹窗、翻页请求）不做像素比对，只检查控件是否真的可以交互，并记录页面报错。
- 不支持 Vue 2。
- 字体渲染因操作系统而异。设计字体没有安装时，文字相关的差异会被标记为未测量项。

---

## 开发与自测

```bash
pip install -r requirements.txt
npm install && npx playwright install chromium
python3 -B -m unittest discover -s tests -v
```

仓库结构：

```text
d2c/
├── SKILL.md          # AI 助手读取的执行规范（入口）
├── scripts/          # 8 个命令行脚本 + lib/ 公共模块 + capture.mjs（Playwright 采集）
├── references/       # 9 篇还原规则文档，按步骤读取
├── examples/         # 离线示例：coupon-card（正确实现 / 有缺陷的实现 / 设计 JSON / 参考图）
└── tests/            # 单元测试
```

## 许可证

[MIT License](LICENSE)

---
name: d2c
description: Implement Figma designs in an existing React or Vue 3 project — covering PRD-to-Figma mapping, wave-parallel task splitting, component & asset selection, responsive fluid layout compilation, code implementation, and real-browser verification. Use when the user provides a Figma link (with or without a PRD/feature request) to plan, build, or audit UI. 根据 Figma 设计稿（及可选 PRD 需求文档）在现有 React / Vue 3 项目中完成节点映射拆分、组件选型、代码实现与真实浏览器量化验收。
---

# D2C

把 Figma 设计稿落地成目标项目里**可运行、可点击、带本地交互状态与对外 `View Contract` Props 的真实前端 `PageView` 组件**（**严禁交付只供截图的纯静态 `<div>/<span>` 画皮**），并用真实浏览器测量结果给出客观结论。**结论只能来自 `measure.py`**，你不能自己宣布“还原完成”。

所有命令都在**目标项目根目录**下执行；`<skill>` 指本 Skill 所在目录。产物统一写在项目的 `.d2c/`（已自动写入本地 `.git/info/exclude`，不污染 `.gitignore` 与 `git status`）。

## 准备（开箱即用 & 自动自举）

1. **自动安装运行时依赖（无需打断用户手动敲命令）**：首次运行或遇到 `PILLOW_MISSING` / `PLAYWRIGHT_MISSING` / `BROWSER_LAUNCH_FAILED` 时，**直接由你（Agent）自动执行** `python3 <skill>/scripts/doctor.py --install`（仅在 `<skill>` 目录内创建 `.venv` 装 Pillow 并执行 `npm install`，绝不修改目标业务项目；本机已有 Chrome 时自动跳过 150MB Chromium 下载），完成后自动续跑当前步骤。
   - `measure.py` 与 `export_assets.py` 会自动检测并无缝切换到 `<skill>/.venv`，日常直接 `python3 <skill>/scripts/...` 即可。
   - 用户也可在 `<skill>` 目录手动运行 `npm run setup`（一键体检并自动补齐缺失项；仅只读体检可跑 `python3 <skill>/scripts/doctor.py`）。
2. **Figma 访问令牌**：唯一需要用户自行配置一次的是只读令牌。用户先在 Figma「Settings → Security → Personal access tokens」创建只读令牌，然后**在用户自己的终端**运行 `python3 <skill>/scripts/doctor.py --set-token`：隐藏输入、联网校验后存入系统钥匙串，**无需重启会话**（宿主支持 `!` 前缀时也可在对话框中执行）。也可以 `export FIGMA_ACCESS_TOKEN=...`，但需要重启会话。脚本按 `FIGMA_ACCESS_TOKEN` → `FIGMA_TOKEN` → 系统钥匙串的顺序读取。**`--set-token` 需要交互终端，你（Agent）不要代为执行，也不要让用户把令牌粘贴到对话或文件里。**

缺任何一项时，脚本会返回结构化错误码和 `hint`，按提示处理即可。

## 执行纪律：先立任务清单（TodoList），再逐项推进

收到还原或体检任务（非纯问答）时，**在发起第 1 次脚本调用的同时**建立任务清单，并全程按状态逐项推进：

1. **优先使用宿主原生 Todo 工具**：调用当前环境内置的任务清单工具（如 `TodoWrite`、`update_plan`、`update_steps`、`todo_write` 等）；若当前环境没有任何任务清单工具，则在首条回复中输出 Markdown `- [ ]` 清单并在阶段切换时刷新。
2. **按任务形态选择初始清单模板**：
   - **单画板直通任务（5 项）**：`1. 读取 PRD（如有）、设计事实与项目环境并检查歧义` → `2. 规划业务组件、选型与资源命名` → `3. 分文件实现并核对组件引用与 data-figma-node` → `4. 启动页面运行 measure.py 测量` → `5. 定向修复（≤3 轮）并输出报告`。
   - **PRD + 大文件 / 超长画板分块任务（两阶段动态展开）**：
     - 初始清单：`1. 拉取 Figma 目录并输出需求映射拆分表` → `2. 批量预拉取设计并按波次还原与测量` → `3. 汇总整份需求验收报告`；
     - 第 1 项完成（如有歧义经用户确认）后，**立即动态更新清单**，将拆出的 `T1 <模块名>`、`T2 <模块名>`… 按 `tasks.py` 自动规划的波次（`Wave 1`、`Wave 2`…）展开为待办项，做完测完一波再推进下一波。
3. **推进与打卡约束**：
   - 保持当前正在执行的步骤为 `in_progress`；切换步骤时将上一步标为完成、下一步标为进行中（与下一步工具调用并行发出，不空耗对话轮次），并用一两句话说明刚完成的结果与下一步动作。
   - **未拿到 `measure.py` 真实测量输出前，不得将“浏览器测量”标为完成**（**即使需求要求“接口数据 mock”或使用独立预览路由，也必须接入导出的真实图片并运行 `measure.py`**；严禁以“mock 数据用了占位图，像素比对无意义”为借口跳过 `measure.py`，也严禁自写 Playwright 文本检查脚本冒充 `measure.py`）；全部待办完成后再输出最终交付报告。

## 工作流（6 步）

### 1. 范围映射与任务拆分

先判断输入的画板范围并按需下沉或拆分：

- **单节点直通**：用户已给出明确的单张画板/组件链接（含 `node-id`）且该画板就是本次完整边界 → 没有 PRD 时直接跳到**第 2 步**；同时提供了 PRD / 需求描述时，先按下方[需求理解与歧义检查](#需求理解与歧义检查)读完 PRD，无歧义再进入第 2 步。
- **整页场景画板中的局部模块 / 弹窗下沉（必做）**：若链接指向整页画板（如 `1440×1482` 首页或带整页遮罩的弹窗页），但需求只做其中某个局部业务卡片或弹窗本体，先用 `figma_index.py "<链接>" --depth 3`（或 `figma_fetch.py` 的 `suggestedSubBlocks`）下沉到该内部业务 Frame 的 `node-id`，后续读取、导出与测量均针对该子节点执行。
- **PRD / 多需求 + 整文件或大 Section 链接，或超长画板分块**：阅读 [requirement-mapping.md](references/requirement-mapping.md)，先运行轻量目录索引：

```bash
# 整文件画板目录（支持无 node-id 的链接，自动展开 Page 与 Section）
python <skill>/scripts/figma_index.py "<Figma 文件链接>"

# 对某个 Section 或超长画板下钻查看内部子区块；重名稿可用 --thumbnails id1,id2 拉 1x 缩略图判别
python <skill>/scripts/figma_index.py "<Figma 链接>?node-id=99-1" --depth 3
```

对照需求阅读 `index.txt`，输出**《需求 ↔ Figma 节点映射与拆分表》**（标明已确认节点、重名/新旧稿歧义项、设计缺失项、前置依赖与计划落地目录），并按下方[需求理解与歧义检查](#需求理解与歧义检查)检查 PRD。**存在歧义或设计缺失时先请用户确认**；确认后用 `tasks.py set` 将拆分任务单落盘（可选附带 `@<落地目录>` 与 `^<前置任务ID>` 以启用自动波次并行规划，只读对账本，不拦截任何脚本），随后运行 `tasks.py prefetch` **一次性批量并发预拉取**全部待做画板的设计事实与 2x 参考图：

```bash
python <skill>/scripts/tasks.py set --url "<Figma 文件链接>" \
  "公共导航壳层=10:1@src/layouts,src/router" \
  "预约主页=96:21556@src/pages/appointment^T1" \
  "取消弹窗=96:21800@src/pages/appointment/CancelModal.tsx^T2" \
  "网络异常空状态=MISSING"

# 同 fileKey 单次合批请求 API + 多线程并发下载 2x reference.png 并编译 skeleton.html
python <skill>/scripts/tasks.py prefetch
```

- **按波次并行或顺序推进**：运行 `python <skill>/scripts/tasks.py summary` 查看自动规划的 `waves` 与当前解锁波次 `readyWave`：
  - 当 `readyWave` 含 `≥ 2` 个无路径冲突的子任务（`parallelizable: true`）且当前宿主支持派发子代理（Subagent）时：主 Agent 先建好路由桩与共享类型，再**并行派发 Subagents**（严格约束每个 Subagent 只能读写自身 `@scope` 目录与独立的 `src/assets/<task-id>` 资源目录）；待本波次所有代码落盘稳定后（避免 Vite HMR 热更新闪屏互相干扰），再统一运行各任务的 `measure.py` 验收与 `≤ 3` 轮修复；
  - 若当前波次只有 1 个任务，或宿主不支持 Subagent，则按波次内任务顺序逐个执行第 2～6 步（`prefetch` 已提前生成的设计产物无需重复运行 `figma_fetch.py`）。

> **断点续跑**：如果用户要求“继续上次的多页面还原”，先运行 `python <skill>/scripts/tasks.py summary` 查看各子任务的实测状态、`readyWave` 与 `nextTask`，直接从当前未完成波次续接。

#### 需求理解与歧义检查

用户提供了 PRD / 需求描述时必做（单节点与多节点都适用）。PRD 是链接或文件时先打开读完，不能只看画板。

1. **提取需求**：本期范围与明确不做的条目、交互与跳转、校验与业务规则、数据字段与来源、默认态之外的状态（空状态、异常态、弹窗）。在已有页面上改动时，同时阅读目标页面入口、路由、状态与接口调用代码。
2. **判断歧义**，出现任一项即停下来问用户，确认前不改业务代码：
   - 画板有歧义（同名稿、新旧稿）、设计缺失，或画板很多而用户没指明做哪几张；
   - PRD 与设计稿冲突：文案、字段、流程步骤或状态数量不一致；
   - 关键交互或业务规则未定义或可有多种理解，且会影响实现（点击去向、提交结果、校验规则、权限）；
   - 数据来源不明（真实接口还是 mock、字段从哪来），且会影响组件结构或 Props；
   - 需求与目标页面现有逻辑冲突，需要决定替换还是保留。
3. **提问方式**：只列需要用户拍板的问题，每个问题给出推荐选项；同时附上已经做出的自行假设，便于用户一并纠正。
4. **无歧义时直接推进**：输出简短《需求理解》（本期范围 + 自行假设）后继续执行，不等待用户回复。
5. **不算歧义、自行决定的事项**：项目里有先例的组件选型、资源命名、间距与颜色到 token 的对应、设计稿已能确定的视觉细节。写进自行假设即可，不为这些停下。

### 2. 读设计与看项目

读取当前子任务的目标节点并识别项目环境（`detect_project.py` 每个项目跑一次即可）：

```bash
python <skill>/scripts/figma_fetch.py "<带 node-id 的 Figma 链接>"
python <skill>/scripts/detect_project.py            # monorepo 子包加: --package apps/web
```

`figma_fetch.py` 输出到 `.d2c/<fileKey>_<nodeId>/`：

| 文件 | 用途 |
|---|---|
| `outline.txt` | **先读这个**。每个节点一行（自由画布已按视觉从上到下、从左到右重排）：文字、相对根节点的 box、推断的 Flex / 2D Grid / 叠层 `position: absolute` CSS 声明、图片 `crop` 裁切偏移、富文本混排 `segments` |
| `component-plan.json` | 单画板和批量预取都会给出候选业务区块、重复项节点组和拆分建议。结合视觉分区及交互判断，补上散落在平铺画布里的业务模块 |
| `skeleton.html` | **确定性结构与尺寸参考蓝图**。完整包含视觉 DOM 顺序、主栏精确宽度、二维 `grid-template-columns`、浮层相对坐标、资源路径与 100% `data-figma-node` 标记；**无视觉能力或中小参数模型应直接以它为结构底稿**转译为 React / Vue 组件 |
| `palette.json` | 设计用到的颜色、文字样式、圆角、间距、阴影（按频次排序），用于对齐项目已有 token / CSS 变量 |
| `graphics.json` | 图标、插画、装饰合图与位图填充，含文件名建议 `suggestedName` 与待辨认标记 `needsNameReview`。大半径光晕走 CSS `filter: blur(...)` |
| `reference.png` | 2x 参考图，测量的比对目标 |
| `design.json` | 完整设计 IR；outline 不够时再查 |

字段解读规则：[reading-figma.md](references/reading-figma.md)。当节点数较多（>50）且 `figma_fetch.py` 输出了 `suggestedSubBlocks` 时，优先按子区块逐块实现与对齐。**只使用项目已安装的依赖**；确需新增依赖时先问用户。

### 3. 选型与导出资源

- **组件选型（编码前硬检查点）**
  1. 读取 `.d2c/project.json` 的 `uiLibraries` 和 `localComponents`。从项目指定库、已有封装和已安装的基础库中查找控件，优先参考 `usedComponents` 在兄弟页面的用法，结合 `exports`、`controlExports`（全部控件类导出）和当前安装版本的类型声明确认 API。
  2. **先确认复用，再划分业务组件**。单画板也要读 `component-plan.json`，按 [业务组件拆分](references/component-selection.md#业务组件拆分) 列出「职责 → 复用或新建的文件 → 输入、事件与状态归属」。综合页面的独立业务区、可复用卡片和有独立状态的模块必须落到实际子组件文件。简单原子组件可保留单文件。
  3. **写代码前列出逐控件选型表**（`控件/壳体 → 项目组件及变体 → L1/L2/L3/L4 → 降级原因`）。对照 `outline.txt`、参考图与交互语义，既查 `INSTANCE` 的主组件，也查普通 Frame / Text 组成的按钮、输入框、选择类控件、开关、数量调节和浮层等。按 [component-selection.md](references/component-selection.md) 逐级复用。缺少实例、默认外观有差异或担心单位换算均不足以直接走 L4。
  4. **明确分工**：`skeleton.html` 仅用于锚定**布局结构、分栏尺寸、层叠顺序与 `data-figma-node`**，**绝不照抄它的原生 `<div>/<button>` 去替代项目组件库**。
- **布局适配规则确认（编码前硬检查点，详见 [layout-rules.md](references/layout-rules.md)）**：
  1. **优先遵循当前项目规则**：读取宿主页同级兄弟模块或 `detect_project.py` 的 `layoutAdaptation.detectedStrategy`（全屏 `fill` / 居中 `capped` / 分段 `stepped`），默认严格沿用；
  2. **项目无规则且设计稿看不出 Auto Layout 适配规则（`rootAutoLayout: false`）时**：**动笔前必须先向用户确认**采用全屏铺满、居中限宽还是多端响应式（整页链接建议顺手用 `figma_index.py` 确认同文件是否有移动版画板），严禁不问用户就写死 `width: 1440px` 固定画布。
- **先判断实现方式，再命名导出**。普通色块、实心圆和简单分隔线按骨架 CSS 实现，保留节点标记。已装图标库有完全相同的图标时直接复用。其余按 [图标与图片资源](references/icon-and-assets.md) 核对 `graphics.json`、`outline.txt` 和参考图。对于 `needsNameReview`、同名不同用途或含义不准的项，**由你在首次导出前**写入设计目录的 `asset-names.json`，如 `{"152:10978":"icon-search","152:11046":"gallery-main"}`。命名描述用途、主体和必要变体，不能只给导入变量起名，文件仍叫 Frame、Ellipse 或带节点 ID。

```bash
python <skill>/scripts/export_assets.py --design .d2c/<dir> --out src/assets/<name>
```

**先检查导出状态，再接入资源**。`PARTIAL`（退出码 1）时读取 `failed` 和 `nameReview`，修复后补导。可用 `--ids` 补导指定图形，其他映射会保留。无法解决的项列为交付缺口，不猜品牌或功能。仅在 `OK`（退出码 0）时按完整清单接入，写代码前完整读取 `asset_manifest.txt` 和回填路径的 `skeleton.html`。

### 4. 编码实现

- **先实现或复用子组件，再由页面组装**。页面只保留外层布局、跨区状态和事件协调。子组件承接自己的视图、局部交互与样式，重复项用一个组件配合数据循环渲染。禁止把整页模板、业务逻辑和全部 CSS 堆在一个 Vue SFC 或 React 文件中，也不能只拆数据、资源表或样式文件充数。
- **接口数据 Mock ≠ 视觉素材占位（铁律）**：用户要求“接口数据先 mock”时，指的是用本地静态对象/数组模拟后端接口返回结构——**Mock 数据里的封面图、商品/头像缩略图、卡片纹理底图、主视觉插画、按钮外溢角标/装饰叠层，必须全部 `import` 引用 `asset_manifest.txt` 中导出的真实 PNG/SVG 文件**！**严禁**以 mock 为借口使用系统 Emoji（如 `🚗`、`⭐`、`🖼️`）、空 `coverUrl`、纯色灰框代替设计稿中已有的位图或矢量文件。
- **初始默认态 1:1 对齐，但控件必须真实可交互（铁律，详见 [interaction-and-state.md](references/interaction-and-state.md)）**：
  - **首屏初始值 = 设计稿默认画面**：初始挂载状态必须与当前目标 Figma 画板 **1:1 对应**——禁止把未触发的后续交互面板（如生成后结果区、展开的下拉菜单、弹窗）平铺堆叠到首屏默认画面里；独立调试切换栏必须放在 `data-figma-node` 被测根容器外部。
  - **即使只有默认态画板，也要交付可交互的 `PageView`**。按第 3 步选型使用项目的受控输入组件（`placeholder`）和操作按钮，保留指针、悬停与焦点反馈。跳转用路由链接或 `<a>`。Tab、分类、卡片单选和下拉展开用 `useState` / `ref` 接通状态。列表用结构化 Mock 数组驱动，通过可选 Props 暴露回调（如 `onSubmit?`、`onTabChange?`、`onViewAll?`）。禁止用静态文字或无事件的 `<div>/<span>` 代替控件。
- **以 `skeleton.html` 锚定结构、层序与图片滤镜，按项目规则做自适应流式转译**：对照 `skeleton.html` 与 `outline.txt` 保持正确的主容器比例、二维网格列数、孤立面板底框包裹关系、底图/文本 `z-index` 层叠顺序以及内层 `<img>` 填充级 `opacity` / `filter: saturate(...)`；**对页面或嵌入区块（非弹窗），严格按 [layout-rules.md](references/layout-rules.md) 先对齐宿主页同级兄弟模块宽度与 `detect_project.py` 探测的 `layoutAdaptation.detectedStrategy`（项目无明确规则时先询问用户，严禁把 Figma 画板宽写死成容器 `width` 或 `max-width`）**，将自由画布的通栏背景转译为 `inset: 0`、多面板主行转译为比例 `flex: <w> 1 0%; min-width: 0`、满行等宽网格转译为 `repeat(N, minmax(0, 1fr))`、靠右挂件转译为 `right: <px>`、面板内宽按钮与小图标行加上 `flex: 1` / `flex-wrap: wrap` 防溢出。定制按钮优先使用项目变体与局部样式；变体不够时回退底层库的无填充/文字变体加局部覆盖，外溢装饰挂在外层定位容器上，详见[选型规则](references/component-selection.md)。规则：[layout-rules.md](references/layout-rules.md)、[css-mapping.md](references/css-mapping.md)、[design-fidelity.md](references/design-fidelity.md)。
- 颜色、字号、圆角优先映射到 `palette.json` 对应的项目 token / CSS 变量；遇到 `outline.txt` 中的 `crop={...}` 或 `segments=[...]` 直接按提示落地图片裁切与内联分段样式。
- **按 `skeleton.html` 给关键元素加齐 `data-figma-node="<节点ID>"`**（根节点、左右主分栏、网格容器、卡片、按钮与文字节点都要加），确保 `measure.py` 能直接测出分栏宽度与位移偏差：

```tsx
<section className="coupon" data-figma-node="1:1">
  <h3 data-figma-node="1:2">限时优惠券</h3>
  <Button type="primary" data-figma-node="1:5">领取</Button>
</section>
```

- 只修改完成任务所需的文件。要改依赖、全局样式、主题配置或共享基础组件时，先问用户。

### 5. 浏览器测量

测量前对页面、重复模块、含交互控件的组件或超过 350 行的文件运行 `python <skill>/scripts/check_components.py --design .d2c/<dir> --entry <页面入口文件>`。按[拆分复核](references/component-selection.md#拆分复核)处理 `COMPONENT_SPLIT_REVIEW` 和 `COMPONENT_SIZE_REVIEW`。遇到 `COMPONENT_REUSE_REVIEW`，按 `reuseCandidates` 的顺序对照[复用复核](references/component-selection.md#复用复核)逐处改用合适的组件或说明保留原生的依据。选型变更后重新检查，再用项目启动命令运行页面并执行 `measure.py`。

```bash
# 默认静态视图
python <skill>/scripts/measure.py --design .d2c/<dir> --url http://localhost:5173/<page>

# 只测量已拉取整页画板中的某个局部业务区块或弹窗本体（自动从整页 reference.png 裁切该子树并定位对应 DOM）
python <skill>/scripts/measure.py --design .d2c/<full_page_dir> --node-id 2591:1577 --url http://localhost:5173/<page>

# 页面级还原（非弹窗）：同时做多屏宽响应式布局验收（默认桌面加测 1280x800 与 1920x1080，检查不溢出、不截断、大屏不死锁画板宽）
python <skill>/scripts/measure.py --design .d2c/<dir> --url http://localhost:5173/<page> --responsive

# 交互状态画板（弹窗、抽屉、Tab 切换、下拉菜单、Hover、表单校验态）：按传入顺序先触发交互再截图
python <skill>/scripts/measure.py --design .d2c/<modal_dir> --url http://localhost:5173/<page> \
  --fill 'input[name="q"]=优惠券' --click "#open-modal-btn"

# 多交互态或同一波次多画板批量测量（共享 1 次 Chromium 启动一次性采完所有节点与响应式视口）
python <skill>/scripts/measure.py --batch '[{"design":".d2c/<d1>","url":"http://localhost:5173/a","responsive":true},{"design":".d2c/<d2>","url":"http://localhost:5173/a","click":"#open-modal"}]'
```

- **多交互态必须逐个测量**：凡是 Figma 里有独立画板或组件变体的交互态（Modal/Drawer 弹窗、非默认 Tab、Hover 态、空状态、错误提示态），**每个状态都必须在 TodoList 中列为独立测量项**，用 `--click`、`--hover`、`--fill <selector>=<text>`（均可重复传入，按命令行顺序依次执行）触发到该状态后逐个跑 `measure.py`，禁止只测首屏默认态就宣布整体完成。
- 若弹窗挂载到 `<body>` 顶层（Teleport / Portal），只要弹窗根容器带 `data-figma-node="<弹窗画板ID>"`（或传 `--selector`），`measure.py` 即可直接在顶层定位并单独截取弹窗比对。
- 没有独立 Figma 画板的组件内交互（如 Tab 切换选中态、输入框打字、点关闭弹窗消失）虽不做额外截图像素比对，但**必须真实可用**（`measure.py` 会自动扫描并告警死 `<div>/<span>` 静态控件 `INTERACTION WARNING`），在报告的“交互与契约”中列出即可。
- 设计是桌面页局部组件时用 `--viewport 1440x900` 指定视口；**整页级还原（非 Modal/Popover 弹层）测量时应加上 `--responsive`（可选 `--responsive-strategy fill|capped|scroll`）验证窄屏不横向撑破、宽屏不写死画板宽**；异步渲染用 `--wait-for <selector>` / `--wait-ms 500`。
- **需要登录态的页面**：若路由受登录保护，请用户在终端运行一次 `npx playwright open http://localhost:5173 --save-storage=.d2c/auth.json` 手动登录保存会话（`measure.py` 会自动加载 `.d2c/auth.json` 中的 `Cookie` 与 `localStorage`，也可显式传 `--storage-state <path>`），或对测试环境网关传 `--header "Name: Value"`（仅发往同源请求，可重复；**严禁让用户把密码或 Token 粘贴到对话中**）。
- **真实接口动态图片遮罩**：若页面接入了**真实后端接口返回的动态媒体**（如实时商品主图、直播/视频帧、动态二维码），与 Figma 静态占位图画面必然不同时，可传 `--mask-nodes <图片节点ID1>,<节点ID2>` 将其像素框从像素比对与 `diff.png` 中排除（容器 DOM 宽高/圆角仍会校验，结论如实记为 `RESTORED_WITH_GAPS`）；**严禁**对设计稿自带静态素材或因漏导出资源/布局写错的区域使用 `--mask-nodes`。
- 输出包含：结论与两个指标、`HOST_WIDTH_MISMATCH` / `PANEL_OVERFLOW` / `ASSET_UNUSED` / `INTERACTION WARNING` 巡检告警、差异最大区块排名、逐节点属性差异清单（≥16px 容器宽高错位自动置顶）、3×3 空间差异网格（`spatial diff (3x3)`）、自动修复处方（`prescriptions`）、动态看图焦点清单（`visual focus`）以及三联对照图 `compare.png`（左 `Reference` | 中 `Actual` | 右 `Diff`）。**支持看图的多模态模型只需打开 `compare.png` 这一张图**并对照 `visual focus` 逐项核查（无需分开读 3 张图）；纯文本模型按 `STRUCTURAL WARNING`、`spatial diff (3x3)` 与 `prescriptions` 优先修宿主对齐、面板溢出、图片资源、容器宽高和网格，再调字号细节。

### 6. 修复与交付

- **定向修复（最多 3 轮）**：按 [repair-round.md](references/repair-round.md)，先修上方传导位移（高度、行高、间距），再修尺寸，再修颜色/字重/圆角，最后核对图形。每轮集中改完测一次看 `delta`；3 轮后仍未达到 `RESTORED` 则停止修改，如实报告。
- **多任务对账、报告与收尾清理**：若是多子任务场景，交付前先执行 `python <skill>/scripts/tasks.py summary`——若发现仍有未跳过的子任务处于 `PENDING` 或 `UNMEASURED`，或备注提示测量后源码有改动（`stale`，例如后续子任务微调了该目录代码），先补完它的还原或重跑一次 `measure.py` 刷新报告；全部实测完毕后将 `tasks.py summary` 输出的机器汇总表附在交付报告开头。
  - **收尾清理策略**：测量刚结束时默认保留 `data-figma-node`（方便用户继续微调重测）与 `.d2c/`（已自动写入本地 `.git/info/exclude`，不会进入 Git 提交），并在报告末尾固定输出「收尾提示」；用户回复“清理标记”时执行 `python <skill>/scripts/clean_markers.py --apply`，回复“全部清理”时执行 `python <skill>/scripts/clean_markers.py --apply --clean-artifacts`（若用户在首条需求里已明确要求“验收完直接清理标记”，则在最后一轮 `measure.py` 完成后自动执行 `clean_markers.py --apply`）。

## 结论的含义

| 结论 | 条件 |
|---|---|
| `RESTORED` | 测量有效，fidelity ≥ 0.90，changed pixels ≤ 0.10，且没有未测量项 |
| `RESTORED_WITH_GAPS` | 数值与结构/样式校验达标，但有未测量项（如设计字体未安装、部分节点未定位、按流式宿主容器宽度自适应拉伸豁免水平像素比对、或用 `--mask-nodes` 遮罩了动态媒体） |
| `NOT_RESTORED` | 数值未达标、与宿主页兄弟宽度错位（`HOST_WIDTH_MISMATCH`）、子控件戳破面板边框（`PANEL_OVERFLOW`）、响应式检查失败，或测量无效 |

阈值固定在脚本里，不能通过参数放宽。不要把 `RESTORED_WITH_GAPS` 或 `NOT_RESTORED` 说成“已完成还原”。

## 报告格式

```text
结论：<conclusion>    fidelity <x> / changed pixels <y>    （<n> 轮修复）
修改的文件：<列表>
使用的组件 / 资源：<简述>
业务组件拆分：<入口与子组件文件、重复项复用情况、未拆分原因和未确认的资源名>
组件选型：<按最终源码列出实际使用的库/本地组件、所在文件、L1～L4 与降级依据。保留原生或未能核实的控件单列，不能把探测结果或计划写成实际复用>
交互与契约：<已接通的组件内状态（如 Tab 切换/受控输入/下拉）与对外暴露的 View Contract Props>
需求覆盖：<逐条 PRD 需求 → 实现位置 → 验证方式（measure.py / 手动操作 / 未验证）；没有 PRD 写"无">
自行假设：<未经用户确认、由你自行决定的事项，没有则写"无">
剩余差异：<属性差异或问题，没有则写"无">
未测量：<unmeasured，没有则写"无">
对比图：<compare.png / diff.png 路径>
收尾提示：当前保留了 `data-figma-node`（方便继续微调重测）与 `.d2c/`（已自动加入本地 `.git/info/exclude`，不会进入 Git）。确认定稿准备提交代码时，直接回复“清理标记”或“全部清理”即可自动清除。
```

## 只读请求

用户只想盘点 PRD 在 Figma 里的覆盖度或查询设计细节时，执行第 1 步（`figma_index.py`）或第 2 步（`figma_fetch.py`）并回答即可，不要修改项目代码。

## 常见错误码

| 错误码 | 处理 |
|---|---|
| `FIGMA_TOKEN_MISSING` | 请用户在自己的终端运行 `python3 <skill>/scripts/doctor.py --set-token` 后告诉你继续，然后直接重跑当前步骤（无需重启会话） |
| `FIGMA_FORBIDDEN` | 令牌失效或无权访问该文件；请用户检查文件权限，或重新运行 `--set-token` 更换令牌 |
| `FIGMA_NOT_FOUND` | 链接里的 file key 或 node-id 不对 |
| `FIGMA_RATE_LIMITED` | 稍等再试；已读取的数据有缓存，重跑很便宜 |
| `UNSAFE_PATH` / `PROTECTED_PATH` | 写入目标在项目外或是受保护位置，换一个项目内的目录 |
| `PILLOW_MISSING` / `PLAYWRIGHT_MISSING` / `BROWSER_LAUNCH_FAILED` | 缺少 Pillow、Playwright 或浏览器；**自动执行** `python3 <skill>/scripts/doctor.py --install` 并在完成后重跑当前步骤（有本机 Chrome 时会自动回退复用） |
| `PAGE_UNREACHABLE` | 先启动开发服务器并确认 URL |
| `ACTION_TARGET_NOT_FOUND` / `ACTION_TARGET_AMBIGUOUS` | `--click` / `--hover` / `--fill` 的触发元素未渲染或匹配了多个元素，修正选择器顺序与唯一性 |
| `SELECTOR_NOT_FOUND` / `SELECTOR_AMBIGUOUS` | 给根元素加唯一的 `data-figma-node`，或用 `--selector` |
| `STORAGE_STATE_NOT_FOUND` / `STORAGE_STATE_INVALID` | `--storage-state` 会话文件不存在或格式不对；用 `npx playwright open <url> --save-storage=.d2c/auth.json` 重新保存 |

[返回 README](../README.md) · [English](workflow.en.md)

# 从设计稿到验收报告

## 6 步工作流

发起任务后，AI 助手会先用自身的任务清单工具（如 Claude Code 的 `TodoWrite`、Codex CLI 的 `update_plan`）列出执行计划。如果是多画板任务，还会展开成 `T1 / T2 / ...` 子任务。然后按 [SKILL.md](../SKILL.md) 逐项推进：

| 步骤 | 做什么 | 用到的脚本 / 规则 |
|---|---|---|
| **1. 确定范围** | 带 PRD 时先读完需求并检查歧义，有歧义先问你，没有就直接继续。单张画板进入第 2 步；PRD + 大文件或超长画板时，先生成画板目录，输出《需求 ↔ 节点映射与拆分表》，再登记任务并批量预拉取 | `figma_index.py`、`tasks.py`、[requirement-mapping.md](../references/requirement-mapping.md) |
| **2. 读设计、看项目** | 生成设计数据（大纲、参考骨架、色板、业务区块候选、2x 参考图）；只读识别项目框架、组件库、本地组件及其 Props、CSS 变量和布局规则 | `figma_fetch.py`、`detect_project.py` |
| **3. 选组件、导资源** | 先划分业务组件，再列出每个控件的 L1→L4 选型表；给含义不明的图层写好 `asset-names.json`，再导出 SVG / PNG（相同文件自动去重），生成 `asset_manifest.txt` | `export_assets.py`、[component-selection.md](../references/component-selection.md)、[icon-and-assets.md](../references/icon-and-assets.md) |
| **4. 写代码** | 按 `skeleton.html` 确定结构和层级，按项目规则做自适应布局；交付可交互组件，给关键元素加 `data-figma-node="<节点ID>"` | [layout-rules.md](../references/layout-rules.md)、[css-mapping.md](../references/css-mapping.md)、[interaction-and-state.md](../references/interaction-and-state.md) |
| **5. 浏览器测量** | 先用 `check_components.py` 检查组件拆分和复用；再在 DPR 2 下截图，读取计算样式，输出结论、差异区块排名、逐属性差异和 `compare.png` | `check_components.py`、`measure.py` |
| **6. 修复与交付** | 按“上方位移 → 尺寸 → 颜色/字重/圆角 → 图标”的顺序修复，**最多 3 轮**；多任务用 `tasks.py summary` 汇总；报告附上需求覆盖（每条需求的实现位置和验证方式）与自行假设；按需清除 `data-figma-node` 标记 | `measure.py`、`tasks.py`、`clean_markers.py`、[repair-round.md](../references/repair-round.md) |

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
    ├── component-plan.json    #   候选业务区块、重复项节点组和拆分建议
    ├── graphics.json          #   需要导出为文件的图标、插画和位图，含建议文件名和待确认标记
    ├── asset-names.json       #   可选：AI 为含义不明的图层指定的资源名（节点 ID → 文件名）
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

## 效果对比

真实业务案例（圣诞盲盒活动页 · 综合悬停态）：左为 Figma 设计稿，中为浏览器实测，右为差异热力图。本例还原度 **0.910**、0 结构与图形告警——模板金框放大、礼物胶囊展开、人像替换浮层全部对齐；残余像素差异来自未开盒卡片的闪粉噪点插值和设计稿定制字体未安装的渲染回退，均如实记录。

![效果对比：左 Figma 设计稿 | 中 浏览器实测 | 右 差异热力图](showcase/t4-interactive-hover-final-compare.png)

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
- **业务组件拆分与复用检查**：根据 `component-plan.json` 给出的候选区块和重复项，把独立业务区和重复卡片落到子组件文件。编码后 `check_components.py` 只读检查是否拆分、是否有超过 350 行的文件，以及原生表单 / 浮层元素是否有可复用的项目组件（项目一贯用原生写法的类别不提示）。
- **资源语义命名**：导出的图标和图片按用途命名，不再是 `Frame 12.png`。含义不明的图层标为待确认，由 AI 在 `asset-names.json` 里指定名称；部分导出失败时可以用 `--ids` 只补导这几项。
- **贴合宿主页面**：容器宽度优先对齐页面中的同级模块和项目已有的响应式规则。测量时会检查宽度和宿主不一致（`HOST_WIDTH_MISMATCH`）以及控件超出面板（`PANEL_OVERFLOW`）。
- **交付可交互的组件**：输入框可以输入，按钮可以点击，Tab 可以切换，并通过 Props 暴露回调。测量时会扫描并提示“看起来是按钮但其实是死 `<div>`”的控件。

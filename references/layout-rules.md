# 页面布局与自由画布自适应规则

> 什么时候读：开始写页面或区块骨架（根容器、分栏面板、卡片栅格、断点）之前，尤其是嵌入现有业务宿主页、或 Figma 设计稿为未开 Auto Layout 的自由画布（Freeform）时。

## 1. 整体布局适配规则（两级判定 + 未知必问）

Figma 画板宽度（如 `1320px` / `1440px` / `1920px`）只是**设计基准视口**，**绝不是**业务容器的固定 `width` 或 `max-width`。动笔写代码前，必须严格按以下**两级顺序**确定布局适配规则（Modal / Drawer / Popover 固定尺寸浮层除外）：

### 第一级：优先遵循当前项目的布局适配规则（默认）
- **嵌入已有宿主页时**：先读挂载页的父容器与上下同级兄弟模块。同级兄弟是全屏流式铺满（`width: 100%`）时，新模块根容器必须同样 `width: 100%; min-width: 0` 与兄弟对齐——**严禁**私自套 `max-width: <画板宽>; margin: 0 auto`（`measure.py` 会报错 `HOST_WIDTH_MISMATCH`）。
- **新建独立页面时**：遵循 `.design-restore/layout-adaptation.json` 或 `detect_project.py` 探测出的 `layoutAdaptation.detectedStrategy`：
  - `fill`（全屏流式，如侧栏/顶栏壳层 + `flex: 1` / `width: 100%` 主区）：页面根写 `width: 100%; min-width: 0`，随可用宽度铺满；
  - `capped`（居中限宽，如项目既有 Layout 声明 `max-width: <项目上限>px; margin: 0 auto`）：复用项目已有的 `detectedMaxWidth`，不要私造设计稿画板宽；
  - `stepped`（项目已有 `@media` 分段栅格）：复用项目既有断点与容器样式；
  - `scroll`（窄屏保底档）：小屏保持项目壳层 `min-width` 横向滚动，内部不挤压变形；
  - `scale`（数据大屏/固定比例海报）：按视口等比缩放。

### 第二级：项目无明确布局规则，且设计稿也看不出 Auto Layout 适配规则 → 必须先向用户确认
- 当 `detect_project.py` 的 `layoutAdaptation.detectedStrategy` 为 `null`（且非嵌入已有流式宿主页）时：
  1. 先看设计稿本身是否明确设置了 Auto Layout 伸缩规则（`figma_fetch.py` 输出的 `rootAutoLayout: true` 且主内容区带有明确的 `FILL` / `maxWidth` / 居中约束）；
  2. **若设计稿中也看不出 Auto Layout 布局规则（如 `rootAutoLayout: false` 的自由画布或纯固定尺寸画板）**：**动笔前必须停下来向用户确认**想要哪种布局适配规则：
     - **全屏流式铺满（`fill`）**；
     - **居中限宽（`capped`，并确认最大宽度）**；
     - **多端响应式断点**（可顺手确认同一 Figma 文件是否还有移动端画板如 390px 需要一并还原）。
  3. **严禁不问用户就擅自把 Figma 画板宽写死成固定画布（如 `width: 1440px`）**。

## 2. 自由布局（Freeform）Figma 转自适应流式 CSS

设计师未开 Auto Layout 的自由画布（甚至面板底框是孤立 `RECTANGLE`、没和内部控件打组），`figma_fetch.py` 已在 `skeleton.html` 与 `outline.txt` 中自动完成空间包含分组、2D 行带分解与自适应换算。写业务代码时必须遵守以下 5 条转译规则：

| Figma 自由画布常见形态 | 自适应业务 CSS 写法（与 `skeleton.html` 一致） | 严禁的错误写法 |
|---|---|---|
| 通栏大背景底板（覆盖画板 ≥90%） | `position: absolute; inset: 0; width: 100%; height: 100%` | `width: 1320px`（宽屏右侧漏白边） |
| 孤立面板底框（无 children 的背景 `RECTANGLE`） | 作为真实父容器 `<div>` 包裹其矩形内的标题、圆图标行、上传框与主按钮，加 `padding` 与 `box-sizing: border-box` | 把底框写成空背景层，让按钮脱离面板右边框裸奔 |
| 左右双面板/多面板主行（如 `512px + 740px`） | 父行 `display: flex; width: 100%; gap: 20px`；左栏 `flex: 512 1 0%; min-width: 0`，右栏 `flex: 740 1 0%; min-width: 0` | 写死 `width: 512px` + `width: 740px` 或 `position: absolute; left: 556px` |
| 满行等宽卡片网格（如 5×2 内容卡片矩阵） | `display: grid; width: 100%; grid-template-columns: repeat(5, minmax(0, 1fr))`；卡片 `width: 100%; min-width: 0` | `repeat(5, 130px)`（宽屏留空、窄屏撑破） |
| 靠右装饰插画/挂件（如右上角主视觉装饰） | `position: absolute; right: 30px; top: 4px`（右锚定随容器右边缘贴合） | `left: 1040px`（宽屏悬在半空、窄屏溢出） |

## 3. 面板内部防溢出铁律（杜绝 `PANEL_OVERFLOW`）

自由画布转成弹性分栏后，面板宽度会随宿主屏幕伸缩，面板内部控件**必须受父面板边界约束**：

- **底部“窄选择器 + 宽生成按钮”组合行**：左选择器保持 `width: <设计px>; flex-shrink: 0`，右侧主按钮必须写 `flex: 1 1 0%; min-width: 0; max-width: 100%`（单行通栏大按钮写 `width: 100%; box-sizing: border-box`），绝不能写死 `width: 472px` 戳穿左面板右边框。
- **多枚小圆图标 / 标签胶囊行**（如分类筛选胶囊行）：必须加 `display: flex; flex-wrap: wrap; gap: ...`（或设计明确为轮播时加 `overflow-x: auto; min-width: 0`），防止窄屏下一字排开冲出面板边框。
- **所有 Flex / Grid 子项必带 `min-width: 0`**：宽度与 `flex` 比例必须写在**真正参与父级 flex 分配的那一层 DOM** 上。

```css
.panel-row { display: flex; width: 100%; gap: 20px; }
.left-panel { flex: 512 1 0%; min-width: 0; padding: 20px; box-sizing: border-box; }
.right-panel { flex: 740 1 0%; min-width: 0; padding: 20px; box-sizing: border-box; }
.filter-chips { display: flex; flex-wrap: wrap; gap: 10px; }
.action-bar { display: flex; align-items: center; gap: 12px; width: 100%; }
.model-select { width: 132px; flex-shrink: 0; }
.generate-btn { flex: 1 1 0%; min-width: 0; }
```

## 4. 宿主对齐与多屏宽浏览器验证（`measure.py`）

- **宿主页与面板溢出自动巡检**（每次 `measure.py` 默认开启）：
  - `HOST_WIDTH_MISMATCH`：被测模块比同一宿主父容器内的兄弟模块窄 `≥ 80px`（误把画板宽当 `max-width`）时直接判 `NOT_RESTORED`；
  - `PANEL_OVERFLOW`：流内按钮/圆图标行超出带背景或边框的面板容器左右边界 `> 4px` 时直接判 `NOT_RESTORED`；
  - **流式宿主宽度自适应**：当组件按 `width: 100%` 合法填满宿主容器（如带 `200px` 侧边栏的 `1920px` 页面内容区 `1672px`）、与同级兄弟对齐且无 `PANEL_OVERFLOW` 及样式/文案缺失时，`measure.py` 自动豁免水平拉伸像素错位并记入 `unmeasured`（结论为 `RESTORED_WITH_GAPS`）。
- **多屏宽响应式巡检（`--responsive`）**：

```bash
# 按项目探测策略（project.json -> layoutAdaptation）在 1280x800 与 1920x1080 加测布局健康度
python scripts/measure.py --design .design-restore/<dir> --url http://localhost:5173/page --responsive

# 若项目采用定宽居中或自定义多档规范，可显式传 --responsive-strategy capped 或配置 .design-restore/layout-adaptation.json
python scripts/measure.py --design .design-restore/<dir> --url http://localhost:5173/page \
  --responsive 1280x800,1920x1080 --responsive-strategy fill
```

## 5. 开工前 4 行确认清单

```markdown
- 宿主与项目策略：嵌入宿主页同级宽度 ___ / detect_project detectedStrategy ___（依据文件 ___；无规则先问用户）
- 分栏与网格：主容器 `width: 100%; min-width: 0`；多面板比例 `flex: <w> 1 0%`；等宽网格 `repeat(N, minmax(0, 1fr))`
- 面板内防溢出：孤立底框已包裹子控件；小图标行 `flex-wrap: wrap`；宽操作按钮 `flex: 1 1 0%; min-width: 0`
- 浮层锚点：通栏背景 `inset: 0`；右上/右下装饰挂件 `right: <px>`；`clipsContent: false` 容器不加 `overflow: hidden`
```

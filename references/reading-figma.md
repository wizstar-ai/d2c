# 读取 Figma 设计数据

> 什么时候读：执行完 `python scripts/figma_fetch.py <figma-url>`、准备开始理解设计稿并写代码之前。

## 1. 产物与用途

`figma_fetch.py` 输出到 `.design-to-code/<fileKey>_<nodeId>/`：

| 文件 | 用途 | 不要用它做什么 |
|---|---|---|
| `design.json` | 唯一的事实来源：布局、尺寸模式、字体、填充、描边、效果、组件信息 | — |
| `outline.txt` | 快速浏览整棵树（自由画布已按视觉顺序重排并推断 Flex / 2D Grid），一行一个节点 | 不要把普通流式内容的 `box` 抄成绝对定位 |
| `skeleton.html` | 确定性 HTML+CSS 结构与尺寸蓝图（含完整 `data-figma-node`、分栏宽度、网格列数与浮层相对坐标）；`export_assets.py` 运行后会自动填入本地图片路径 | 不要直接把它当最终生产代码提交，应转译为项目 React / Vue 组件与 Token |
| `reference.png` | 2x 参考截图：看整体结构、裁切、遮挡、层叠关系 | 不要用它猜颜色、字号、间距 |
| `graphics.json` | 应整体导出成图片的图形根节点清单（大半径环境光晕已排除，改走 CSS `filter: blur`） | 不要把清单里的节点拆成 div 还原 |

阅读顺序：支持看图的模型先看 `reference.png` 建立整体印象；无视觉或小参数模型**直接对照 `skeleton.html` 与 `outline.txt`** 掌握精确分栏宽度、二维网格与 DOM 顺序 → 写每个区块时核对 `design.json` 子树字段。

## 2. outline.txt 怎么读

```
#12:34 FRAME "Card" box=[24,96,360,200] { display:flex; flex-direction:column; gap:12px; padding:16px }
#12:35 TEXT "Title" text="本月概览" box=[40,112,120,24] { font-size:16px; font-weight:600 }
#12:40 INSTANCE "Icon/arrow-right" box=[352,114,16,16] graphic
```

- `#节点ID` 就是写代码时 `data-figma-node="12:34"` 的值。
- `box=[x,y,w,h]` 相对根节点，只用于核对“这个元素大概在哪、有多大”。
- `graphic` 表示该节点属于图形根，走图标/资源导出；`image` 表示带图片填充：
  - 若设计稿用了 Crop 裁切，会附带 `crop={ position: absolute; left; top; width; height }`（外层设 `position: relative; overflow: hidden` 套用）；
  - 若设计稿对图片设了填充级半透明或调色滤镜（如去饱和度水印），会直接在 CSS 或 `imageStyle={ opacity: 0.3; filter: saturate(0.55) }` 中给出（`skeleton.html` 已自动写进内层 `<img style="...">`），**必须原样带上**，因为导出的 PNG 是未调色原图。
- `segments=[...]` 出现在同一文本框内有多种字号、字重或颜色混排时，列出每段文字相对外层的差异样式，应拆成内联 `<span>` / `<a>` 分别着色。
- 花括号里是已换算的 CSS 声明，可直接参考，但尺寸模式（FILL/HUG）要以 `design.json` 为准。

## 3. design.json 关键字段

### layout（容器与子项）

- `display` / `direction`：有 Auto Layout 时为 flex 行/列；没有 Auto Layout 的 Frame 只有坐标，见第 4 节。
- `gap`、`padding`、`justify`、`align`：直接对应 `gap`、`padding`、`justify-content`、`align-items`。
- `sizing.horizontal` / `sizing.vertical`：`{mode, value}`，这是最高频的失准来源，逐节点检查：
  - `FIXED` → 写 `width/height: <value>px`
  - `HUG` → 不写尺寸，由内容撑开
  - `FILL` → 主轴方向写 `flex: 1 1 0; min-width: 0`，交叉轴写 `align-self: stretch`，**不是** `width: 100%`
- `position`：节点脱离父级流时才出现，用于浮层、角标、背景层；不要把普通内容都改成绝对定位。

### 其他样式

- `typography`：字体、字重、字号、行高（用 px）、字间距、对齐、大小写、装饰、截断行数。
- `fills`：可能是多层；区分纯色、渐变、图片。节点 `opacity`、颜色 alpha、填充层 opacity 是三个独立值，不要合并成一个。
- `border`、`effects`：描边（含对齐方式、四边粗细）、阴影、模糊。
- `component`：`componentId`、`variantProperties`（如 `{"Type":"Primary","Size":"Large"}`）、`componentProperties`（开关、文案覆盖），用于组件选型，见 component-selection.md。

### tags

| tag | 含义 | 处理 |
|---|---|---|
| `keep-text` | 必须是真实文本 | 用 DOM 文本 + CSS，不合进图片 |
| `likely-decorative` | 无文字的纯装饰层（光晕、纹理、渐变块） | 优先整块导出为背景图 |
| `component-instance` | Figma 组件实例 | 先按组件选型规则找项目已有组件 |
| `mask-container` | 遮罩容器 | 整块导出或用 `overflow:hidden` + 圆角，不要逐层模拟遮罩 |

`asset.vectorOnlySubtree=true`：子树全是矢量，就是一张图标/插画，整体导出一张 SVG。

## 4. 没有 Auto Layout 的 Frame

设计师在自由画布中经常未开启 Auto Layout，且图层顺序可能与视觉从上到下顺序相反。`figma_fetch.py` 已内置自由布局分类器，在 `outline.txt` 和 `skeleton.html` 中自动完成了视觉重排与布局推断，不要把所有子节点一律手写成 `position:absolute; left; top`：

- **内容流与二维网格**（有文字、组件实例、等尺寸卡片矩阵）：脚本已按视觉坐标重排顺序，并自动推断出横向/纵向 Flex 流或二维网格（如 `display: grid; grid-template-columns: repeat(5, 133px); gap: ...`），直接采用推断出的 Flex / Grid 与主容器固定宽度即可。
- **背景层**（铺满父容器 ≥90%、无文字）：`position:absolute; inset:0`，放在内容下面。
- **装饰层**（大模糊环境光晕、超出父容器、纯矢量组）：保持 `outline.txt` / `skeleton.html` 给出的父级相对 `position: absolute; left; top`（大模糊光晕走 CSS `filter: blur(...)`，复合插画走 PNG 合图）。
- **叠加层**（与兄弟元素明显重叠，如按钮顶部的外溢角标/装饰贴图、徽章、悬浮按钮）：保留 `position: absolute` 及精确相对偏移，父容器设 `position: relative`。

间距用坐标算：`子.y - 父.y - 父.paddingTop`，不凭截图目测。

## 5. 可见性与完整性

- `design.json` 里不存在的节点（设计稿里 `visible:false` 或组件属性关闭的图标/文案）不渲染。
- 整棵子树 opacity 为 0 的默认态节点不需要渲染，但 hover 等状态可能需要。
- 设计里存在的每个可见节点都要在实现中有对应：布局、文字、颜色、图片、图标逐类过一遍。深层图标（实例 → 布尔运算 → 矢量）最容易被漏，对照 `graphics.json` 逐个确认。
- 文案一律取 `design.json` 中的原文，不编造、不留 lorem ipsum。

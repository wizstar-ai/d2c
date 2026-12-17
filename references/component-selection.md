# 组件选型

> 编码前先找可复用的业务组件，再为各区块内的交互控件选型。编码后按[拆分复核](#拆分复核)检查实际实现。

## 1. 编码前的组件规划与选型

### 核对项目与设计事实

1. 读取 `detect_project.py` 输出的 `.d2c/project.json`。用 `uiLibraries` 的 `usedComponents` 找到项目已有用法，再结合 `exports`（摘要）、`controlExports`（全部控件类导出）、`localComponents` 及当前安装版本的类型声明核对 Props、事件和样式接口。不同库的同名组件 API 往往不同（变体、填充方式、尺寸属性名各异），以已装版本的类型声明和兄弟页面写法为准。同时装有面向不同平台的库时，沿用兄弟页面所用的那个。
2. 读 `outline.txt` / `skeleton.html` 里每个 `INSTANCE` 的 `main="<主组件集名>"` 与 `variant={...}`：**按主组件真名识别控件，不看设计师随手改过的图层名**（如图层叫 `Seedance2.0`，`main="Select"` 才是它的身份；`Drawer` / `Modal` 等浮层外壳属于 L3 复合行为壳，严禁当成“普通 Frame 容器”跳过）。
3. 普通 Frame / Text 也要对照参考图、文案和操作目的，按交互语义识别控件：执行操作查按钮；文字输入查输入框或文本域；数量增减查数字输入或步进器；一组互斥选项查选择器、单选、分段控制或标签页；开关、日期、上传和浮层分别查对应组件。单纯跳转使用路由链接或 `<a>`。

### 业务组件拆分

一次任务可以只对应一个画板，画板内仍然可以有多个业务组件。编码前把 `component-plan.json` 的 `sections` 和 `repeatedGroups` 与参考图、`outline.txt`、现有路由及兄弟页面一起核对。先找已有组件和跨页相同区域，再确定本页私有组件。按职责合并细碎 Frame，补上未成组的图文区。候选列表仅提供线索，不能逐 Frame 机械拆文件，`splitRecommended: false` 也可能漏掉平铺的业务区。

例如商品详情页可按下表组织。以目标项目现有目录和命名为准。

| 职责 | 文件或复用点 | 输入、事件与状态 |
|---|---|---|
| 页面组装 | `ProductPage.vue` 或 `ProductPage.tsx` | 复用站点头尾，协调商品数据、规格和加购回调 |
| 主图与缩略图 | `ProductGallery` | 接收图片数组，内部管理当前预览 |
| 购买区 | `PurchasePanel` | 接收商品与可选规格，回传选择和加购数量 |
| 评价与重复卡片 | `ReviewsSection`、`ReviewCard` | 列表管理排序与展开，单条通过 Props 接收数据和各自的节点 ID |

### 逐控件选型

业务组件确定代码归属。即便新建了业务组件，内部的交互控件仍须逐个选型。例如 `PurchasePanel` 负责规格与加购状态，数量步进器和加购按钮分别按下列规则查找可复用控件。

- **真交互控件与交互壳**（`Drawer`/`Modal` 外壳、输入框、标签页、主次操作按钮、胶囊筛选钮、图标/关闭按钮、步进器/数字输入框、开关、徽标、提示条、下拉选择器）：必须走下表 **L1 → L2 → L3** 组件库逐级回退链路，不得轻易退回裸 `<button>` / `<input>` / 裸 `<div>` 抽屉。
- **非按钮视觉卡片 / 画布容器**（大幅图文/商品海报卡、多列内容网格卡、虚线拖拽上传画布、媒体画面点击热区）：本质不是 `Button` 控件，按业务子组件或语义容器（L4）实现，禁止把整张海报卡硬塞进 `<Button>`。

查找与回退顺序：`AGENTS.md`/`CLAUDE.md` 指定组件库 & 项目 `design-system` / `workspace-wrapper` → `localComponents`（本地共享组件）→ 已装底层 `base-library`（antd、MUI、Element Plus 等）→ 原生语义元素（仅限 L4 边界）。**不擅自新增依赖**，需要新库先问用户。

**编码前必须逐控件输出 L1→L4 选型表**（`控件/壳体 → 项目组件及变体 → L1/L2/L3/L4 → 降级原因`）。可合并同用途、同实现的控件。`skeleton.html` 只锚定布局、尺寸与 `data-figma-node`，禁止按整页视觉风格统一选择 L4。

## 2. 四级复用阶梯（双层库逐级回退，不跳级）

| 级别 | 何时采用 | 做法 |
|---|---|---|
| **L1 变体直配** | 设计变体落在组件 `propTypes` 枚举内，或 Prop 接受自由取值（`string` / `number` / 透传颜色） | 直接传 Props；设计变体名 ≠ 代码值（如 `State=Default` 常对应“不传 status”） |
| **L2 局部换肤 / 轻量变体** | 组件由 Token / CSS 变量驱动，或项目封装库的 `variant="text"` / `ghost` 已豁免固定宽高限制 | 局部主题作用域/变量覆盖；无背景框的轻量文字或图标按钮直接复用项目封装库 `text` 变体 |
| **L3 行为壳 / 底层库无皮底座** | 外观高度定制（定制渐变、毛玻璃、窄尺寸胶囊、外溢角标/挂件装饰），项目二次封装组件写死了 `min-width` 或固定高度档位 | **复合交互**外层复用 `Dropdown` / `Popover` / `Select` / `Upload` / `Modal` / `Drawer` / `Tooltip`；**定制按钮**回退已装底层基础库轻量底座（如 antd `<Button type="text" autoInsertSpace={false}>`、Element Plus `<el-button text>`、MUI `<ButtonBase>`），外溢角标/装饰挂在外层 `position: relative` 包装容器上 |
| **L4 原生实现** | 纯展示或特殊热区，或经核实已有组件无法承载该控件（见下节） | 用语义元素与局部 CSS，保留必要交互 |

关键判断：

- **严禁把“不能套默认品牌色 `type="primary"`”等同于“必须退回裸 `<button>`”**：当项目二次封装 `Button` 的预设 `min-width` 或固定高度档位与设计稿尺寸/布局模式不符时，只要工程装了 `antd` v5（`cssWhere: true`）、MUI、Element Plus 等底层库，就必须先退回 **L3 底层库轻量 `Button` 底座**并按设计稿实际宽度/比例还原，保留键盘触发、`disabled`、`loading` 防重入与焦点语义。
- **外观手写 ≠ 行为手写**：胶囊下拉、`+` 上传、规则浮层等控件，触发器用 L2/L3 `Button` 还原外观，浮层定位、文件选择与点击外部关闭交给 L3 行为壳。
- **L3 复合壳「去壳清单」**：
  1. 设计稿有外挂关闭按钮（见 `attachedSiblings`）时，关掉默认关闭按钮（`closable={false}`），按设计坐标用 L3 `Button` 自绘关闭钮；
  2. 内部有超出容器边缘的装饰（如负偏移外溢插画或角标）时，将壳层设为 `overflow: visible; padding: 0; background: transparent; box-shadow: none`（若通用 `Modal` 仍裁切外溢层，再用 `createPortal` 定制弹窗壳并补齐 `ESC` / 遮罩关闭 / `aria-modal`）。

## 3. 仅限走 L4 的边界（严格收紧）

仅在以下情况走 L4（走 L4 的交互元素仍须满足 [interaction-and-state.md](interaction-and-state.md) 可交互要求）：

- **非控件视觉容器与纯展示块**：图文/商品海报卡片、拖拽上传虚线画布、媒体进度热轨、统计数字、背景光晕；
- **无合适组件或存在具体限制**。项目未提供对应能力，或确认 L1～L3 都无法满足交互或布局要求（如固定内部尺寸必须用 `!important` 才能覆盖）。记录查过的组件和限制。默认样式不同或没有 `INSTANCE` 不构成理由。
- **单位与缩放体系不是 L4 理由**。px→vw/rem 等 PostCSS 插件通常排除 `node_modules`，但写在项目样式文件里的覆盖仍会被转换。组件尺寸优先用 Props、库提供的 CSS 变量或局部覆盖调整，并按兄弟页面已有写法保持同一套单位。只有组件内部写死且无法通过以上方式调整的尺寸，才记录为具体限制。

## 4. 从 Figma 实例确定 Props

1. **看主组件和变体，不看实例名**：按 `componentSetName` + `variantProperties`（Type/Size/State）识别控件身份与结构（分段控制器、标签页、单选组、折叠面板结构对上才用）。
2. **逐个实例定 Props 并关掉多余默认项**：组件默认带的图标、清除按钮、计数、上传默认列表都要显式关掉。

| 设计变体 | antd | Element Plus |
|---|---|---|
| Button Type=Primary, Size=Small | `<Button type="primary" size="small">` | `<el-button type="primary" size="small">` |
| 定制渐变 / 毛玻璃 / 窄胶囊按钮 (L3) | `<Button type="text" autoInsertSpace={false}>` | `<el-button text>` |
| Input State=Error / Select Borderless | `<Input status="error">` / `<Select variant="borderless">` | `el-form-item error` / `--el-select-*` |

## 5. 覆盖样式的顺序与「零 `!important` 去皮清单」

1. **组件 Props 优先** → **区块局部主题作用域** → **CSS Modules 局部样式**（禁写全局污染选择器、**禁写 `!important`**、禁改 `node_modules` 或共享 UI 包源码）。
2. **底层 `Button`（如 `antd` v5 `:where()`）像素级零退化去皮三要素**：
   - **选轻量底座**：传 `type="text" autoInsertSpace={false}`（去默认主题色、阴影与双汉字自动空格）；
   - **双类名 `&&` 提权、清零默认盒模型并按设计稿设宽高**：用 `&&`（权重 `(0,2,0)`）及 `&&:not(:disabled):not(:global(.ant-btn-disabled)):hover`（权重 `(0,4,0)`）覆盖背景/渐变，显式重置 `min-width: 0; border: 0; box-shadow: none`，再按设计稿布局模式设宽度（`FILL` 自适应 / `HUG` 贴合内容 / `FIXED` 取设计稿宽度；左对齐菜单项加 `justify-content: flex-start; border-radius: 0`）；
   - **保护直接子 `<span>` 的 `display`**：`antd` 存在 `.ant-btn > span { display: inline-block }`（权重 `(0,1,1)`），按钮下的直接子 `<span className={styles.inner}>` 必须用 `&& { display: flex }` 提权，防止内部 `gap` 失效。

```tsx
// React + antd v5：L3 Dropdown 行为壳 + L3 底层 Button 胶囊触发器（CSS Modules 用 && 零 !important 接管样式）
<ConfigProvider theme={{ algorithm: theme.darkAlgorithm, token: { colorPrimary: '#049dff', borderRadius: 16 } }}>
  <Dropdown menu={{ items: models, onClick }} trigger={['click']}>
    <Button type="text" autoInsertSpace={false} className={styles.modelPill} data-figma-node="80:2">Seedance2.0</Button>
  </Dropdown>
</ConfigProvider>
```

```vue
<!-- Vue 3 + Element Plus：变量只作用于本区块 -->
<div class="prompt-bar"><el-select v-model="model" data-figma-node="80:2" /></div>
<style scoped>.prompt-bar { --el-color-primary: #049dff; --el-border-radius-base: 16px; }</style>
```

## 6. 组件实现、宽度与状态

- 有独立职责、局部状态或复用价值的区域各自实现并实际引入。Vue 3 用独立 `.vue` 与 props/emits，React 用独立 `.tsx` 或 `.jsx` 与回调。局部样式跟随组件，页面保留外层布局和共享变量。简单标题、图标、间距包装层和单职责小卡片不为凑数建文件。
- 列表用稳定业务 key 的 `v-for` 或 `.map()`。把每项的真实标记传给对应 DOM，避免多个实例复用第一项的 `data-figma-node`。保留原有布局层级、插槽、交互与可访问性，避免额外包裹打破 Flex/Grid。
- **宽度严格服从设计稿布局模式，不保留组件库死值、也不把弹性按钮写死固定像素**：`FILL` 用 `width: 100%` 或 `flex: 1` 自适应伸缩，`HUG` 贴合内容不撑满，`FIXED` 按设计稿精确尺寸且不被拉伸；Select、Input、Button 等自带的默认 `min-width` / `height` 与设计稿不一致时，必须先重置（如 `min-width: 0`）再按设计稿布局规则设置。
- 只实现设计稿与业务需要的状态（加载、空、错误、禁用、选中）；设计给了 hover/active 变体按变体数值写。

## 7. 实现复核与交付

### 拆分复核

- 按计划核对文件、实际渲染位置和事件链。只抽出 `assets.ts`、Mock、CSS 或在同一文件中定义多个大区块仍需继续拆分。`check_components.py` 沿实际使用的静态相对导入检查入口和子组件，别名、动态加载和自动注册需手动核对。最后执行项目构建或类型检查，再测量组合后的页面及相关状态。
- `COMPONENT_SPLIT_REVIEW` 提示未发现组件，或同一个文件仍承载多个候选区块。结合 `sectionsToReview`、状态和重复项复核，避免只抽出页头或把整页移入一个子组件。候选区块可能只是评分行、按钮组，按业务职责归并。
- `COMPONENT_SIZE_REVIEW` 在 `longFiles` 列出超过 350 行的实际文件（含模板、逻辑和样式）。遵循项目规范，多职责则拆分，单职责保留并说明。避免为凑行数压缩代码、搬走整页 CSS 或生成空壳。

### 复用复核

- `check_components.py` 在同一批文件中核对显式导入与 JSX / Vue 标签。`uiLibraries` 是探测到的库，`usedLibraryComponents` 只列同时有导入和标签的组件。若 `uiLibraries` 为 `null`，补跑 `detect_project.py` 再检查。
- 原生表单与浮层元素按交互语义归类，`nativeControls` / `nativeLocations` 的键为类别：`action`、`text`、`textarea`、`number`、`select`、`checkbox`、`radio`、`switch`、`range`、`date`、`file`、`tabs`、`choice`（带选中态或 `aria-pressed` 的按钮组）、`dialog`。带点击事件的 `div` 等非表单元素不在复核范围内。
- `reuseCandidates` 按选型顺序排列：规则指定库与项目库 → workspace / 本地组件 → 未被规则点名的底层库。`usedInProject` 表示兄弟页面在用。`ambiguousCategories` 表示同级的多个库都能提供该类控件，按兄弟页面和目标平台选一个。出现候选，或库的控件清单不完整而无法判断时，提示 `COMPONENT_REUSE_REVIEW`。逐处核对，能复用就调整，保留原生则说明依据（例如整张视觉卡片不是控件）。
- `project.json` 的 `controlUsage` 统计项目中按类别使用组件和原生写法的文件数。某类别从未用组件且原生写法达到 3 个文件时，视为项目约定，列入 `projectConvention`，不再提示。若这些文件包含本次新写的页面，需人工确认约定是否成立。
- 静态匹配不能确定运行时渲染或 L1～L4 等级。自动注册、路径别名、动态加载和封装组件需手动核对。提示不影响视觉结论。

### 交付时说明选型

按最终代码逐类记录组件、所在文件、级别和降级原因。核对导入与实际渲染位置，分开列出原生保留项和未核实项。仅探测到依赖或只写了 import，不能算作复用。

```text
组件选型：表单输入与提交（SignupForm）用项目 Input、Button，L2 局部调整圆角和字号。规格单选（SpecPicker）用库的选择器组件，L2 覆盖选中态。图文海报（Banner）保留 L4 展示容器，跳转使用路由链接。
```

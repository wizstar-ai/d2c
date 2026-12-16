# 组件选型

> 什么时候读：开始编码前，需要决定每个交互元素用项目共享组件库、底层基础 UI 库，还是原生语义容器实现时。

## 1. 先拿事实并区分「真控件」与「非控件容器」

1. 运行 `python scripts/detect_project.py <项目根>`，读取按优先级排好序的 `uiLibraries`（**无白名单限制**，自动识别所有企业私服/第三方 `design-system`、Monorepo `workspace-wrapper` 与底层 `base-library`，并直接给出 `mentionedInRules`、`importCount`、`usedComponents` 与从 `node_modules/<pkg>` `.d.ts` 提取的 `exports` 组件清单）以及 `localComponents`（含入口、`props`、`propTypes`、`extends`、Vue `slots`）。
2. 读 `outline.txt` / `skeleton.html` 里每个 `INSTANCE` 的 `main="<主组件集名>"` 与 `variant={...}`：**按主组件真名识别控件，不看设计师随手改过的图层名**（如图层叫 `Seedance2.0`，`main="Select"` 才是它的身份；`Drawer` / `Modal` 等浮层外壳属于 L3 复合行为壳，严禁当成“普通 Frame 容器”跳过）。
3. **编码前必须逐控件输出 L1→L4 选型表**（`控件/壳体 -> 目标库组件 -> L1/L2/L3/L4 -> 降级理由`），**禁止整页一次性判定为 L4 原生**。`skeleton.html` 只用来锚定布局、尺寸与 `data-figma-node`，不能用它的原生标签替代项目组件库。
4. **先做职责二分，避免双向误用**：
   - **真交互控件与交互壳**（`Drawer`/`Modal` 外壳、主次操作按钮、胶囊筛选钮、图标/关闭按钮、步进器/数字输入框、开关、徽标、提示条、下拉选择器）：必须走下表 **L1 → L2 → L3** 组件库逐级回退链路，不得轻易退回裸 `<button>` / `<input>` / 裸 `<div>` 抽屉。
   - **非按钮视觉卡片 / 画布容器**（大幅图文/商品海报卡、多列内容网格卡、虚线拖拽上传画布、媒体画面点击热区）：本质不是 `Button` 控件，按业务子组件或语义容器（L4）实现，禁止把整张海报卡硬塞进 `<Button>`。

查找与回退顺序：`AGENTS.md`/`CLAUDE.md` 指定组件库 & 项目 `design-system` / `workspace-wrapper` → `localComponents`（本地共享组件）→ 已装底层 `base-library`（antd、MUI、Element Plus 等）→ 原生语义元素（仅限 L4 边界）。**不擅自新增依赖**，需要新库先问用户。

## 2. 四级复用阶梯（双层库逐级回退，不跳级）

| 级别 | 何时采用 | 做法 |
|---|---|---|
| **L1 变体直配** | 设计变体落在组件 `propTypes` 枚举内，或 Prop 接受自由取值（`string` / `number` / 透传颜色） | 直接传 Props；设计变体名 ≠ 代码值（如 `State=Default` 常对应“不传 status”） |
| **L2 局部换肤 / 轻量变体** | 组件由 Token / CSS 变量驱动，或项目封装库的 `variant="text"` / `ghost` 已豁免固定宽高限制 | 局部主题作用域/变量覆盖；无背景框的轻量文字或图标按钮直接复用项目封装库 `text` 变体 |
| **L3 行为壳 / 底层库无皮底座** | 外观高度定制（定制渐变、毛玻璃、窄尺寸胶囊、外溢角标/挂件装饰），项目二次封装组件写死了 `min-width` 或固定高度档位 | **复合交互**外层复用 `Dropdown` / `Popover` / `Select` / `Upload` / `Modal` / `Drawer` / `Tooltip`；**定制按钮**回退已装底层基础库轻量底座（如 antd `<Button type="text" autoInsertSpace={false}>`、Element Plus `<el-button text>`、MUI `<ButtonBase>`），外溢角标/装饰挂在外层 `position: relative` 包装容器上 |
| **L4 原生实现** | 非按钮的海报卡片/画布热区/纯展示块，或工程无基础 UI 库，或底层库样式写死且**必须靠 `!important` 硬压** | 原生语义元素（卡片/画布热区 `<button>` / `<input>` / `<textarea>` / `<a>`）+ 精确 CSS |

关键判断：

- **严禁把“不能套默认品牌色 `type="primary"`”等同于“必须退回裸 `<button>`”**：当项目二次封装 `Button` 的预设 `min-width` 或固定高度档位与设计稿尺寸/布局模式不符时，只要工程装了 `antd` v5（`cssWhere: true`）、MUI、Element Plus 等底层库，就必须先退回 **L3 底层库轻量 `Button` 底座**并按设计稿实际宽度/比例还原，保留键盘触发、`disabled`、`loading` 防重入与焦点语义。
- **外观手写 ≠ 行为手写**：胶囊下拉、`+` 上传、规则浮层等控件，触发器用 L2/L3 `Button` 还原外观，浮层定位、文件选择与点击外部关闭交给 L3 行为壳。
- **L3 复合壳「去壳清单」**：
  1. 设计稿有外挂关闭按钮（见 `attachedSiblings`）时，关掉默认关闭按钮（`closable={false}`），按设计坐标用 L3 `Button` 自绘关闭钮；
  2. 内部有超出容器边缘的装饰（如负偏移外溢插画或角标）时，将壳层设为 `overflow: visible; padding: 0; background: transparent; box-shadow: none`（若通用 `Modal` 仍裁切外溢层，再用 `createPortal` 定制弹窗壳并补齐 `ESC` / 遮罩关闭 / `aria-modal`）。

## 3. 仅限走 L4 的边界（严格收紧）

仅在以下情况走 L4（走 L4 的交互元素仍须满足 [interaction-and-state.md](interaction-and-state.md) 可交互要求）：

- **非控件视觉容器与纯展示块**：图文/商品海报卡片、拖拽上传虚线画布、媒体进度热轨、统计数字、背景光晕；
- **无底层库或高权重死锁**：工程未安装任何 UI 库，或底层 UI 库非 `:where()` 低权重且内部 DOM / 尺寸锁死，不写 `!important` 无法 1:1 还原。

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

## 6. 宽度与状态

- **宽度严格服从设计稿布局模式，不保留组件库死值、也不把弹性按钮写死固定像素**：`FILL` 用 `width: 100%` 或 `flex: 1` 自适应伸缩，`HUG` 贴合内容不撑满，`FIXED` 按设计稿精确尺寸且不被拉伸；Select、Input、Button 等自带的默认 `min-width` / `height` 与设计稿不一致时，必须先重置（如 `min-width: 0`）再按设计稿布局规则设置。
- 只实现设计稿与业务需要的状态（加载、空、错误、禁用、选中）；设计给了 hover/active 变体按变体数值写。

## 7. 交付时说明选型

报告里按控件类别写一行：用了哪个组件、属于 L1/L2/L3/L4 哪一级、为什么不用上一级（走 L4 须说明为何底层库也无法承载）：

```text
组件选型：说明浮层与轻量文字钮 L2（项目共享库 Popover + Button variant="text"）；定制渐变主按钮与图标胶囊钮 L3（项目封装 Button 预设的 min-width/height 档位与设计稿尺寸不符，回退底层 antd Button type="text" 重置 min-width: 0 后按设计稿宽度/比例零 !important 覆盖 + 外层 relative 承载外溢角标）；图文海报卡片 L4（非按钮卡片容器）
```

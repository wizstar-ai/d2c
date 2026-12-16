# Figma → CSS 映射

> 什么时候读：手写 CSS / Less / 样式对象时，需要把 `design.json` 的字段换算成 CSS，或核对 `outline.txt` 里的 CSS 声明是否正确。

表中标为“近似”的转换无法做到完全一致，写完后要以 `measure.py` 的实测结果为准。

## 1. Auto Layout → Flex（容器）

| Figma | CSS |
|---|---|
| HORIZONTAL / VERTICAL | `display:flex; flex-direction:row / column` |
| 主轴 MIN / CENTER / MAX / SPACE_BETWEEN | `justify-content: flex-start / center / flex-end / space-between` |
| 交叉轴 MIN / CENTER / MAX / BASELINE | `align-items: flex-start / center / flex-end / baseline` |
| WRAP | `flex-wrap: wrap`；间距用 `column-gap` + `row-gap` |
| itemSpacing | `gap: Npx`（非换行） |
| padding 四向 | `padding: T R B L`（px） |
| clipsContent | `overflow: hidden` |

## 2. 子项与尺寸模式

| Figma | CSS（写在子项上） |
|---|---|
| FIXED | `width/height: Npx`；在 flex 中再加 `flex-shrink: 0` |
| HUG | 不写尺寸 |
| FILL（主轴） | `flex: 1 1 0; min-width: 0`（⚠️ 不是 `width:100%`） |
| FILL（交叉轴） | `align-self: stretch` |
| min/max 宽高 | 原样输出 `min-width` / `max-width` 等 |
| 绝对定位子项 | `position:absolute`，父容器 `position:relative` |

## 3. 约束定位（父容器没有 Auto Layout，且该元素确实需要绝对定位）

| 水平约束 | CSS |
|---|---|
| LEFT | `left: {x}px` |
| RIGHT | `right: {pw - x - w}px` |
| CENTER | `left: 50%; transform: translateX(-50%)` |
| LEFT_RIGHT | `left: {x}px; right: {pw - x - w}px` |
| SCALE | `left: {x/pw*100}%; width: {w/pw*100}%` |

垂直方向同理。有旋转时合并：`transform: translateX(-50%) rotate(Ndeg)`。

## 4. 圆角、透明度、混合

- 统一圆角 `border-radius: Npx`；四角独立时写满四个值 `border-radius: 8px 8px 0 0`，某角为 0 也要写。
- `cornerSmoothing`（平滑圆角）CSS 无对应，忽略。
- 节点 `opacity` → `opacity`；填充层 opacity → 颜色 alpha（`rgba`）。两者独立，不要相乘后只写一个。
- `MULTIPLY / SCREEN / OVERLAY / DARKEN …` → 同名 `mix-blend-mode`；`PASS_THROUGH` 不写。

## 5. 填充

多层 fills 按**倒序**拼成 CSS `background` 多值（Figma 列表最后一项在最上层）；不可见的层跳过。

- 纯色：`r/g/b` 为 0–1 → `Math.round(v*255)`；有 alpha 写 `rgba()`。
- 线性渐变：按节点宽高把渐变端点换成像素向量 `dx=(end.x-start.x)*W`、`dy=(end.y-start.y)*H`，角度 `atan2(dx,-dy)` 转度数；色标位置要投影到 CSS 渐变线上，不能直接 `position*100%`。
- 径向：`radial-gradient(ellipse rx% ry% at cx% cy%, …)`；角向：`conic-gradient(from Adeg at cx% cy%, …)`。菱形渐变 CSS 无对应，导出图片。
- 图片填充：FILL → `background-size:cover; background-position:center`；FIT → `contain` + `no-repeat`；TILE → `repeat`；STRETCH → `100% 100%`。

```css
.banner {
  background:
    linear-gradient(180deg, rgba(255,255,255,0) 0%, #FFFFFF 100%),
    url(./assets/banner-bg.png) center / cover no-repeat;
}
```

## 6. 描边

| 场景 | CSS |
|---|---|
| INSIDE | `border: Npx solid color; box-sizing: border-box` |
| CENTER | `border`（近似，实测核对） |
| OUTSIDE | `outline` 或 `box-shadow: 0 0 0 Npx color`（不占盒模型） |
| 四边粗细不同 | `border-top-width` 等分别写 |
| 虚线 | `border-style: dashed`（近似） |

⚠️ 描边写成 `border` 但没设 `box-sizing: border-box` 会把元素撑大，并让下方所有元素整体下移——修复轮里“整片相邻行都有差异”的常见根因。

## 7. 效果

| 类型 | CSS |
|---|---|
| DROP_SHADOW | `box-shadow: x y blur spread rgba()` |
| INNER_SHADOW | `box-shadow: inset x y blur spread rgba()` |
| LAYER_BLUR | `filter: blur(Npx)` |
| BACKGROUND_BLUR | `backdrop-filter: blur(Npx); -webkit-backdrop-filter: blur(Npx)` |

多个同类效果用逗号合并。文字节点的投影用 `text-shadow`（没有 inset 和 spread）。

## 8. 文字

| Figma | CSS |
|---|---|
| fontSize / fontWeight | `font-size: Npx` / `font-weight: N`（数字直接用） |
| lineHeightPx | `line-height: Npx`（⚠️ 用 px，不转倍数）；AUTO → `normal` |
| letterSpacing 像素 | `letter-spacing: Npx` |
| letterSpacing 百分比 | `百分数 / 100 × fontSize` px |
| 对齐 LEFT/CENTER/RIGHT/JUSTIFIED | `text-align` 对应值 |
| 大小写 UPPER/LOWER/TITLE | `text-transform: uppercase/lowercase/capitalize` |
| 下划线 / 删除线 | `text-decoration: underline / line-through` |
| 段落间距 / 首行缩进 | `margin-bottom` / `text-indent` |

文字尺寸模式：固定宽高 → 写宽高 + `overflow:hidden`；自动高度 → 只写宽度；自动宽高 → 都不写。

截断：单行 `overflow:hidden; white-space:nowrap; text-overflow:ellipsis`；多行 `display:-webkit-box; -webkit-line-clamp:N; -webkit-box-orient:vertical; overflow:hidden`。

## 9. 特殊节点

| 节点 | 处理 |
|---|---|
| 矩形 + 图片填充 | `<img>` 或背景图，尺寸用 CSS 写成设计值 |
| VECTOR / BOOLEAN_OPERATION | 导出资源，不用 CSS 手绘 |
| LINE | `height:0; border-top: Npx solid color` |
| 完整椭圆 | `border-radius: 50%` |
| 扇形、复杂形状 | 导出资源 |
| 有重叠的兄弟节点 | 按绘制顺序给 `z-index: 1, 2, 3…`；无重叠不写 |
| 旋转 | 换算成 `rotate(deg)`；已导出的图片已包含旋转，不要重复旋转 |

不映射：布局网格、导出设置、原型交互动画、锁定状态。

## 10. 颜色复用项目变量

具体值与项目已有 CSS 变量/主题变量完全一致且语义吻合时用变量（`detect_project.py` 会列出 CSS 变量）；数值相近但语义不同时不要硬套，保留设计稿具体值。

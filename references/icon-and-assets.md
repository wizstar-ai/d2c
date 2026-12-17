# 图标与图片资源

> 什么时候读：遇到图标、插画、图片填充，或 `graphics.json` 里列出的图形根节点时。

## 1. 决策顺序

普通矩形、色块、圆角与可精确表达的渐变沿用骨架样式。`graphics.json` 的 `cssShapes` 是可直接绘制的完整实心椭圆、简单水平线，按设计尺寸和颜色实现圆角或单边框，并保留 `data-figma-node` 做局部像素核对。色块上的选中标记单独选型。

对 `graphics.json` 里的**每一个**图形根节点：

1. 项目已装图标库（`detect_project.py` 会列出，如 `@ant-design/icons`、`lucide-react`、`@element-plus/icons-vue`）有**准确**对应，且形状、线宽、填充、方向都一致 → 用库组件。
2. 其余用 `export_assets.py` 导出 Figma 原件，通过 `<img>`、背景图或项目已有的 SVG 引入方式接入。仅当单色矢量图标随状态或主题换色时，可用原始 SVG 作为 CSS mask 配合 `currentColor`。单色本身不能证明路径可用 CSS 重绘。
3. 禁止手绘：不手写 SVG path、不用 CSS 伪元素/边框/字符拼图标、不用“看着差不多”的库图标代替。

名称相同不等于图形相同；拿不准时导出原件。

## 2. 实例名 vs 主组件名

- 实例名是设计师给这个实例起的名字（如 `常用`），不能用来查图标。
- 主组件名才有意义（如 `Icon/General/download`、`Property 1=star`），可从 `design.json` 的 `component` 信息推断。
- 映射到图标库时：去掉 `Icon/` 前缀、取最后一段语义名，再在库里找候选，例如 `Icon/General/download` → antd 的 `DownloadOutlined` 候选。候选必须看图核对后才能用。
- 主组件名不规范、或找不到准确候选 → 导出原件。

## 3. 导出

导出前检查 `graphics.json` 的 `graphics`、`bitmapFills` 和 `decorativeClusters`。脚本优先取主组件、图层和唯一有意义的子图层名，如 `Icon/Search` → `icon-search.svg`、`Badge > Visa` → `badge-visa.svg`。父级与类型拼出的名字只是线索。导出前骨架中的 `data-asset-node` 只标识槽位，不能当作文件路径。

对 `needsNameReview: true`、旧缓存缺少命名信息和同名不同图的情况，对照节点坐标、周围控件、`reference.png` 和图形内容确认实际用途。在**设计目录**写 `asset-names.json`，仅列需指定的条目。用原始 `nodeId`，合图用 `clusterId`。值为短小的 kebab-case 文件主名，不含扩展名、路径、哈希或节点编号。

```json
{
  "152:10978": "icon-search",
  "152:11098": "icon-swatch-check",
  "152:11213": "product-polo-contrast-trim",
  "1:20__decor0": "hero-winter-decoration"
}
```

先确定代码中想表达的用途，再把相同语义用于文件名。只在父级区块后拼 `icon-1`、`image-2` 仍需辨认。若候选合图实际是可单独切换的照片，把**每个成员**的语义名写入映射并省略 `clusterId`，脚本会保留各自文件。普通装饰合图仍用 `clusterId` 命名。

同一图形跨位置复用时取共用名，形态不同要体现方向、填充或选中态（如 `rating-star-half`）。相同名字的不同文件自动用 `-2` 等短序号避让，优先用有意义的变体名。

```bash
python scripts/export_assets.py --design .d2c/<fileKey>_<nodeId> --out src/assets/<页面名>
```

- 以整颗图形根为单位导出，其中嵌套的子实例属于它所在的图形，不再单独导出。
- 纯矢量导出 SVG；含位图内容导出 PNG。
- 按字节、SVG 内部 ID 归一化和等比形状去重后，每组优先采用指定名称。节点 ID 与原图层名留在 `assets.json` 和 `asset_manifest.txt` 中。源码、样式和 Mock 统一使用清单与 `skeleton.html` 回填的最终路径。
- `--ids` 只接受 `graphics.json` 中的图形节点 ID。`--ids` 和 `--no-fills` 会合并已有清单，再同步更新 `asset_manifest.txt` 与 `skeleton.html`。补导失败的节点保留旧路径并记录失败，成功补导后才清除失败记录。全量导出按当前设计重建清单。
- 检查退出码和合并后的 `status`。0 表示 `OK`，1 表示 `PARTIAL`，2 表示命令错误。`PARTIAL` 时检查 `failed` 和 `nameReview`，不能把保留的旧路径当作本次成功结果。`nameReview` 按文件列出待核对的代表节点，文本清单标记 `[REVIEW NAME]`。
- 目标目录中已有的同图沿用原路径。纠正旧名时先确认引用范围，在空的页面资源目录按更正后的映射导出并同步所有授权引用。不要只改磁盘文件名或删除共享资源。无法辨认时报告具体节点及原因。
- **接口 Mock 绝不等于图片用 Emoji 占位**：当用户要求“接口数据先 mock”时，Mock 数据中的封面图、商品/内容缩略图、头像、卡片纹理底图、主视觉装饰图字段**必须 `import` 引用 `asset_manifest.txt` 里导出的真实 PNG/SVG 文件**；**严禁**用 Emoji（`🚗`、`⭐`、`🖼️`）、空字符串或灰白空框代替已导出的设计稿图片。
- 导出文件不要压缩、转码、重采样或改写 SVG 内容。

## 4. 一个图形只放一份文件

多个节点、多个尺寸画的是同一个图形时，共用一个文件，每个位置的宽高用 CSS 设定；镜像、旋转也用 CSS 表达。

```jsx
import ArrowIcon from './assets/arrow.svg';

<img src={ArrowIcon} width={16} height={16} data-figma-node="12:40" alt="" />
<img src={ArrowIcon} width={12} height={12} data-figma-node="18:02" alt=""
     style={{ transform: 'scaleX(-1)' }} />
```

注意：颜色不同（填充、描边、渐变色标不同）就是不同图形，不能合并成一个文件后再用 CSS 改色——除非项目本来就用 `currentColor` 方式的单色图标且设计稿也是单色。

## 5. 每个图形根是独立槽位

- 按钮里的 sparkle、heart、more 等图标分别对应各自节点，不能因为文件名或导出顺序相近就混用。
- 同一组件不同变体里的图标各自对应，不合并掉设计变体。
- 每个图标元素加 `data-figma-node`，方便 `measure.py` 做图标比对。

## 6. 尺寸与对齐

- PNG 的固有尺寸是倍率后的像素，必须用 CSS 写出设计尺寸。
- SVG 的 viewBox 不一定等于布局框；不要为了对齐去改原件，调整外层容器尺寸和对齐方式。
- 库图标用字号控制大小时，确认实际绘制尺寸与设计一致（`font-size: 16px` 的图标常带留白）。

```css
.icon-wrap { display: inline-flex; width: 16px; height: 16px; align-items: center; justify-content: center; flex-shrink: 0; }
.icon-wrap > img { width: 100%; height: 100%; display: block; }
```

## 7. 组件自带图标与设计不符

组件默认图标（如输入框的清除图标、下拉箭头、空状态插画）与设计不同时，通过组件提供的图标属性或插槽换成库里准确的图标或导出原件；组件不支持替换时，在交付说明里列为缺口，不要用 CSS 隐藏后再绝对定位叠一个。

```vue
<el-input v-model="kw" placeholder="搜索">
  <template #prefix><img :src="SearchIcon" class="icon-16" alt="" /></template>
</el-input>
```

## 8. 自查

看 `measure.py` 的图标比对结果和 `diff.png`，逐个核对：轮廓、方向、线宽、填充、尺寸、留白、对齐。错图、缺图、尺寸缩放错误都要修，不能靠修改原件或截图消除差异。

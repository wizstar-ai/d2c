# 图标与图片资源

> 什么时候读：遇到图标、插画、图片填充，或 `graphics.json` 里列出的图形根节点时。

## 1. 决策顺序

对 `graphics.json` 里的**每一个**图形根节点：

1. 项目已装图标库（`detect_project.py` 会列出，如 `@ant-design/icons`、`lucide-react`、`@element-plus/icons-vue`）有**准确**对应，且形状、线宽、填充、方向都一致 → 用库组件。
2. 否则 → 用 `export_assets.py` 导出 Figma 原件，通过 `<img>`、背景图或项目已有的 SVG 引入方式接入。
3. 禁止手绘：不手写 SVG path、不用 CSS 伪元素/边框/字符拼图标、不用“看着差不多”的库图标代替。

名称相同不等于图形相同；拿不准时导出原件。

## 2. 实例名 vs 主组件名

- 实例名是设计师给这个实例起的名字（如 `常用`），不能用来查图标。
- 主组件名才有意义（如 `Icon/General/download`、`Property 1=star`），可从 `design.json` 的 `component` 信息推断。
- 映射到图标库时：去掉 `Icon/` 前缀、取最后一段语义名，再在库里找候选，例如 `Icon/General/download` → antd 的 `DownloadOutlined` 候选。候选必须看图核对后才能用。
- 主组件名不规范、或找不到准确候选 → 导出原件。

## 3. 导出

```bash
python scripts/export_assets.py --design .design-restore/<fileKey>_<nodeId> --out src/assets/<页面名>
```

- 以整颗图形根为单位导出，其中嵌套的子实例属于它所在的图形，不再单独导出。
- 纯矢量导出 SVG；含位图内容导出 PNG。
- 输出按字节去重，生成 `assets.json` 与**精简可读的 `.design-restore/<dir>/asset_manifest.txt` 接线表**（每行一个导出文件及其对应的 `#nodeId`、尺寸和图层名，同时自动回填 `skeleton.html` 中的 `<img src="...">`）。写代码前先读 `asset_manifest.txt`，逐项引用，不要手工改名或复制。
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

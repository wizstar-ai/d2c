# 页面交互、内部状态与 View Contract（拒绝静态死 `div`）

> 什么时候读：进入编码实现阶段。**本 Skill 交付的是可交互的真实前端 `PageView` 组件，绝不是只供截图的纯静态 `<div>/<span>` 画皮。**

## 1. “初始默认态 1:1 对齐”与“活交互”的正确关系

- **首屏初始值 = 设计稿默认画面**：组件挂载时的初始 State（如默认选中的 Tab、默认选中的模版卡片、空的输入框展示 `placeholder`、默认收起的弹窗/下拉框）必须与目标 Figma 画板 **1:1 严格对应**，确保 `measure.py` 首屏像素比对零干扰，且不把未触发的弹窗或结果区直接平铺堆叠到首屏。
- **控件本身必须是活的**：**严禁**以“Figma 只给了 1 张默认态画板”或“用户没给接口/交互文档”为借口，把按钮、输入框、Tab、下拉框写成点不动、输不进字的死 `<div>/<span>`！`measure.py` 会自动扫描并告警静态死控件（`INTERACTION WARNING`）。

## 2. 未提供交互 PRD 时必须默认落地的 4 层行为

| 层级 | 必须默认实现的内容 | 禁止的偷懒做法 |
|---|---|---|
| **1. 真实语义控件与指针反馈** | 按钮/发送/图标操作用 `<button type="button">` 或 UI 库 `Button`；跳转入口用 `<a>` 或路由组件；输入/搜索/提问区用真实 `<input>` / `<textarea>` 或 UI 库 `Input`（将设计稿提示词转为 `placeholder`）；可点击项带 `cursor: pointer`、`:hover` / `:focus-visible` / `:disabled` | 把输入框提示词写成死 `<p>/<span>`；把按钮、Tab、View All、箭头全部写成无事件无指针样式的 `<div>` |
| **2. 组件内自包含 UI 状态** | 用 `useState`（React）或 `ref`（Vue 3）接通组件内闭环交互：① **Tab / 胶囊分类 / 模版或规格单选**（点击真实切换选中高亮态）；② **受控输入框**（可真实打字、清空、回车/点发送触发提交）；③ **下拉框 / 折叠区 / 开关 / 本地弹窗**（点击真实展开与收起；无独立展开态画板时复用项目已装 UI 库 `Select / Dropdown / Modal`） | 不声明任何 `useState` / `v-model`，点击 Tab、下拉箭头或发送按钮毫无反应 |
| **3. 结构化 Mock 数据驱动** | 列表、推荐流、卡片网格必须抽象为类型化数据数组（默认使用 `import` 了真实导出素材图片的 `DEFAULT_MOCK_*` 常量渲染），支持按当前选中的 Tab 或搜索词做本地过滤/切换演示 | 在 JSX / Template 里把 6 张卡片硬编码复制粘贴成 6 段静态 DOM |
| **4. 对外 `View Contract` Props** | 为后续对接业务容器（`PageContainer`）预留清晰的可选 Props 接口：数据输入（如 `items?`、`loading?`、`defaultTab?`）与事件回调（如 `onSubmit?(value)`、`onTabChange?(tab)`、`onSelect?(item)`、`onViewAll?()`）；外部未传回调时执行无害的本地状态更新 | 组件零 Props 写死成孤岛，或胡乱编造不存在的后端 API URL 发起报错请求 |

## 3. 原生语义标签的无损像素重置（保还原度技巧）

把 `<div>` 换成 `<button>` 或 `<input>` 时，用下述 CSS 重置浏览器默认外观，即可**同时拿到 100% 像素级设计还原度与原生键盘/点击交互能力**：

```css
/* 消除浏览器默认按钮边框、灰底与内边距，完全由设计稿样式接管 */
.custom-btn {
  appearance: none;
  border: 0;
  padding: 0;
  background: none;
  font: inherit;
  color: inherit;
  cursor: pointer;
}

/* 输入框融入设计稿定制底框容器，将设计稿灰字色赋给 ::placeholder */
.prompt-input {
  flex: 1;
  min-width: 0;
  border: 0;
  outline: none;
  background: transparent;
  font: inherit;
  color: inherit;
}
.prompt-input::placeholder {
  color: rgba(153, 158, 168, 1); /* 取 outline.txt 中提示文字的设计色值 */
}
```

## 4. 交付报告中的交互说明

在最终交付报告中用 1～2 行简要列出组件已接通的**本地交互状态**与对外暴露的 **`View Contract` Props**（如 `onSend`、`onTabChange`、`onViewAll`），方便开发者一目了然地接入真实接口或路由。

# D2C · Design to Code

[![License: MIT](https://img.shields.io/badge/License-MIT-green.svg)](LICENSE)
![Python 3.9+](https://img.shields.io/badge/Python-3.9%2B-blue)
![Node.js 18+](https://img.shields.io/badge/Node.js-18%2B-339933)
![React | Vue 3](https://img.shields.io/badge/React%20%7C%20Vue%203-supported-61dafb)

[English](README.en.md) | **中文**

**把 Figma 设计稿交给 AI，让它写完页面后自己对稿、修复和复测。**

D2C 是一款开源 Skill。它让 AI 编程助手沿用项目中的组件和样式，实现可交互的页面。除了代码，你还能拿到浏览器实测对比图，以及一份列明剩余差异的验收报告。

[快速开始](#快速开始) · [六步工作流](#工作原理) · [在线体验](https://d2c.baidu.com/) · [文档](#文档)

[![观看 D2C 中文演示，了解 AI 如何补齐交互、复用组件并修复礼盒背景光](docs/showcase/demo-zh.jpg)](https://d2c.baidu.com/#/?demo=video&lang=zh)

[观看演示 · 78 秒](https://d2c.baidu.com/#/?demo=video&lang=zh)　从礼盒背后消失的一圈光，看 AI 如何定位到挡住它的图层。

## 如何判断生成的页面能不能用？

以文章列表为例。设计稿上只有几个分类标签和三张卡片，交付时有三件事值得检查。

- **高保真**　卡片间距偏了多少？浏览器实测值能对应到 Figma 节点，报告会列出位置、尺寸和样式差异。
- **可交互**　点击分类，列表随之更新。切回“全部”，三张卡片重新出现。
- **可维护**　三张卡片共用一个组件。下次要隐藏所有摘要，只改一处，筛选逻辑保持不变。

## 快速开始

使用支持 `SKILL.md` 和终端命令的 AI 编程助手。运行环境需要 Python 3.9+ 和 Node.js 18+。

**安装。** 把下面这句话发给助手。首次使用时，依赖会安装在 Skill 目录里。

```text
请下载并安装这个 Skill：https://github.com/wizstar-ai/d2c.git
```

**先试一次对稿，无需 Figma 令牌。** 仓库里有同一张优惠券的两份实现，其中一份故意保留了几个错误。

```text
用 D2C 自带的 examples/coupon-card 示例，在临时目录里
对照同一份设计，分别测量 buggy.html 和 correct.html。
展示两份报告和差异图，先不要改代码。
```

**用自己的设计稿。** 在本机[配置 Figma 只读令牌](docs/getting-started.md#配置-figma-令牌)，再从 React 或 Vue 3 项目根目录打开助手。把画板链接和交互要求换成你的需求。

```text
用 D2C 实现这个文章列表页：<Figma 画板链接>
复用项目里的组件。点击分类筛选文章，选择“全部”恢复列表。
在浏览器里验证筛选和重置，对稿并修复偏差后给我验收报告。
```

[手动安装](docs/getting-started.md#安装-skill) · [直接运行离线示例](docs/getting-started.md#离线示例) · [整份 PRD、多画板和已有页面怎么用](docs/getting-started.md#使用示例)

## 工作原理

D2C 用同一个 **Figma 节点 ID** 串起设计稿、源代码和浏览器里的元素。开发时，助手把 ID 写到关键元素的 `data-figma-node` 属性上。验收时，脚本就能找到对应的 DOM 元素，读出实际渲染的尺寸、位置和样式。

![六步工作流。对齐需求，读取设计和工程，选择组件和素材，实现交互，在浏览器测量，修复后回到实现环节并复测。](docs/showcase/workflow-zh.svg)

### 01–02　先确定做什么，再读设计和项目

给出单张画板就直接读取。遇到 PRD 和整份 Figma 文件，助手先把需求逐条对应到画板，标出缺失状态和有歧义的版本。确认范围后，按任务依赖和代码目录安排可以并行的工作。

[`figma_fetch.py`](scripts/figma_fetch.py) 读取布局约束、文字样式和图片裁切参数。[`detect_project.py`](scripts/detect_project.py) 同时查找项目里的 UI 库、本地组件、Props 和样式变量。

### 03–04　沿用项目组件，把交互写进代码

遇到外观定制的弹窗，助手会先检查项目里的弹窗组件能否通过参数或局部样式还原。即使内容区需要重写，仍可复用原组件的焦点管理、遮罩和关闭行为。[查看四级组件选型规则](references/component-selection.md)

助手按业务拆分组件，导出并去重原始素材。组件管理当前选中的标签、输入框的值等本地状态。业务数据通过 Props 传入，用户操作通过回调传给业务层。

### 05–06　在浏览器里验证，按差异修复

[`measure.py`](scripts/measure.py) 可以先点击、悬停或输入，再对照相应状态的画板截图。差异图显示**哪里变了**，节点属性对比给出**具体差多少**。助手据此修改代码，再测同一状态，最多修复三轮。

脚本按固定标准判定。即使视觉分数达标，遇到字体缺失等无法核验的情况，也会单独标记为 `RESTORED_WITH_GAPS`。[查看完整验收标准](docs/workflow.md#验收结论与判定标准)

## 按钮低了 8 px，该改哪里？

这是内置优惠券示例的实测结果。左图是设计稿，中图是 `buggy.html` 的浏览器截图，右图用红色标出差异。

![优惠券设计稿、浏览器截图和像素差异图。按钮偏低，右侧箭头缺失。](docs/showcase/coupon-card-diff.png)

报告显示，说明文字比原稿低了 **4 px**，按钮文字低了 **8 px**。检查父容器发现，标题、说明和按钮之间的间距从 12 px 变成了 16 px。每段多出 4 px，到按钮时刚好累积了 8 px。

我们在临时副本里只改了一行，重新测量。

```diff
- gap: 16px;
+ gap: 12px;
```

| 本机实测 | 差异像素占比 | 属性差异 | 右箭头 |
| --- | ---: | ---: | --- |
| [有缺陷的实现](examples/coupon-card/buggy.html) | 15.0% | 5 处 | 缺失 |
| 只调整间距 | 8.0% | 3 处 | 缺失 |
| [仓库中的正确实现](examples/coupon-card/correct.html) | 1.7% | 0 处 | 已匹配 |

**改一处间距，两处偏移同时消失。** 只改间距就达到了视觉门槛，但按钮旁的箭头仍然缺失。报告还列出了标题字号、按钮颜色和圆角的差异。

这三份实现使用了同一张参考图和相同的浏览器环境。不同机器的字体渲染可能影响数值。

## 文档

- [安装与使用](docs/getting-started.md) · 环境配置、支持范围和常见任务
- [六步工作流](docs/workflow.md) · 各步骤的输入输出、验收判定和实测案例
- [命令行参考](docs/cli.md) · 设计解析、组件检查、浏览器测量和批量任务
- [排障与使用边界](docs/troubleshooting.md) · 常见错误、数据安全和已知限制

## 许可证

[MIT License](LICENSE) · [第三方许可](THIRD_PARTY_NOTICES.md)

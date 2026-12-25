# D2C · Design to Code

[![License: MIT](https://img.shields.io/badge/License-MIT-green.svg)](LICENSE)
![Python 3.9+](https://img.shields.io/badge/Python-3.9%2B-blue)
![Node.js 18+](https://img.shields.io/badge/Node.js-18%2B-339933)
![React | Vue 3](https://img.shields.io/badge/React%20%7C%20Vue%203-supported-61dafb)

[English](README.en.md) | **中文**

**D2C 让 AI 把 Figma 设计稿变成可交互的页面。** 它会复用项目里的组件，写完后自己打开浏览器对稿、修复偏差并复测。

[快速开始](#快速开始) · [在线体验](https://d2c.baidu.com/) · [查看文档](#文档)

[![观看 78 秒演示，看看 D2C 如何实现交互、复用组件并修复礼盒背景光](docs/showcase/demo-zh.jpg)](https://d2c.baidu.com/#/?demo=video&lang=zh)

[观看中文演示 · 78 秒](https://d2c.baidu.com/#/?demo=video&lang=zh)

## 为什么用 D2C

| 常见问题 | D2C 怎么做 |
| --- | --- |
| 反复截图，标注哪里没对齐 | **高保真** · 在浏览器里对稿，定位到具体元素和属性，修复后再测同一状态。 |
| 页面看着像，按钮点了却没反应 | **可交互** · 对照需求补齐筛选、弹窗、重试等交互，并在浏览器里实际操作。 |
| 同一张卡片写了三遍，改版要改三处 | **可维护** · 优先复用已有组件和样式变量，把重复的卡片封装成一个组件。 |

## 快速开始

### 1. 安装

把这句话发给支持 `SKILL.md`、能运行终端命令的 AI 编程助手。

```text
请下载并安装这个 Skill：https://github.com/wizstar-ai/d2c.git
```

需要 Python 3.9+ 和 Node.js 18+。首次运行时，助手会在 Skill 目录里安装依赖。[手动安装](docs/getting-started.md#安装-skill)

### 2. 先试试自动对稿，无需 Figma 令牌

```text
请用 D2C 自带的 examples/coupon-card 示例，在临时目录里对照同一份设计，
分别测量 correct.html 和 buggy.html。
给我看两份验收结论和差异图，先不要修改代码。
```

[查看离线示例命令](docs/getting-started.md#离线示例)

### 3. 在自己的项目里使用

先在本机[配置 Figma 只读令牌](docs/getting-started.md#配置-figma-令牌)，再在 React 或 Vue 3 项目根目录打开助手。以文章列表为例，把占位符换成你的画板链接。

```text
用 D2C 实现这个页面：<Figma 画板链接>
复用项目里的组件。点击分类时筛选文章，选择“全部”时恢复完整列表。
请在浏览器里验证这两种状态，修复偏差后给我看对比图。
```

有需求文档和多张画板？可以一起发给助手，让它先找出每条需求对应的画板和缺失的状态。[更多用法](docs/getting-started.md#使用示例)

## 一份验收报告能告诉你什么

看优惠券上“领取”按钮右侧的箭头。左边的设计稿里有，中间的实现里漏了，右边的差异图用红色标出了它的位置。

![优惠券对比。左为设计稿，中为浏览器截图，右侧红色标出差异](docs/showcase/coupon-card-diff.png)

| 检查项 | 设计稿 | 浏览器实测 |
| --- | --- | --- |
| 标题字号 | 20 px | 18 px |
| 按钮圆角 | 6 px | 4 px |
| 右箭头 | 有 | 缺失 |

本次实测中，`correct.html` 通过验收。`buggy.html` 未通过，报告列出了 **5 处属性差异和 1 个缺失图标**。

[查看真实项目的悬停效果与差异图](docs/workflow.md#效果对比)

## 工作原理

![D2C 读取设计和项目，生成交互组件，再由浏览器对稿。发现偏差后修改代码并复测，最多修复三轮。](docs/showcase/workflow-zh.svg)

AI 负责理解需求、写代码和修复偏差。[`measure.py`](scripts/measure.py) 根据浏览器实测结果和固定阈值给出结论。最多修复三轮，报告会区分**已修复、仍有差异和无法核验**的项目。

## 文档

- [安装与使用示例](docs/getting-started.md) · 支持范围、Figma 配置和五种常见任务
- [工作流与验收标准](docs/workflow.md) · 组件选型、还原度计算和报告解读
- [命令行参考](docs/cli.md) · 脚本参数和可复制的命令
- [排障与使用边界](docs/troubleshooting.md) · 常见错误、数据安全、已知限制和自测

## 许可证

[MIT License](LICENSE) · [第三方许可](THIRD_PARTY_NOTICES.md)

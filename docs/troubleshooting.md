[返回 README](../README.md) · [English](troubleshooting.en.md)

# 排障与使用边界

| 错误码 / 现象 | 原因 | 解决办法 |
|---|---|---|
| `FIGMA_TOKEN_MISSING` | 环境变量和系统钥匙串里都没有读到令牌 | 在你自己的终端运行 `python3 scripts/doctor.py --set-token`（不用重启）；或设置 `FIGMA_ACCESS_TOKEN` 后**重启助手会话** |
| `TOKEN_STORE_UNAVAILABLE` / `TOKEN_STORE_FAILED` | 本机没有可用的系统钥匙串，或保存时被拒绝 | 改用环境变量（方式 B / C）；macOS 弹出钥匙串授权时选择允许 |
| `TOKEN_INVALID` | `--set-token` 时粘贴的内容不像 Figma 个人令牌 | 重新复制完整的 `figd_...` 令牌后再运行 |
| `FIGMA_FORBIDDEN` | 令牌失效、没有 File content 读取权限，或账号无权访问该文件 | 检查令牌是否过期，以及这个 Figma 账号能否在浏览器里打开该链接 |
| `FIGMA_TARGET_MISSING` / `FIGMA_NOT_FOUND` | 链接没有 `node-id`，或节点已被删除 | 只有整文件链接时，先运行 `figma_index.py` 找到画板的 `nodeId` |
| `FIGMA_RATE_LIMITED` | 自动重试后仍然触发 Figma API 限流 | 等 1 分钟再重跑；已拉取的数据缓存在 `.d2c/cache/`，不会重复请求 |
| `PILLOW_MISSING` / `PLAYWRIGHT_MISSING` / `BROWSER_LAUNCH_FAILED` | 缺少 Pillow、Playwright 或浏览器 | 在 Skill 目录运行 `npm run setup`；本机有 Chrome 时会自动使用 |
| `PAGE_UNREACHABLE` | 开发服务器没启动、端口不对，或页面需要登录 | 先确认浏览器能打开 `--url` 指定的地址；需要登录的页面见 `--storage-state` |
| `SELECTOR_NOT_FOUND` / `SELECTOR_AMBIGUOUS` | 页面中找不到带根节点 `data-figma-node` 的元素，或找到了多个 | 给根元素加唯一的 `data-figma-node="<根ID>"`，或用 `--selector` 指定 |
| `ACTION_TARGET_NOT_FOUND` / `ACTION_TARGET_AMBIGUOUS` | `--click` / `--hover` / `--fill` 指定的元素没有出现，或匹配到多个 | 检查交互的先后顺序和选择器是否唯一 |
| `STORAGE_STATE_NOT_FOUND` / `STORAGE_STATE_INVALID` | 登录状态文件不存在或格式不对 | 重新运行 `npx playwright open <url> --save-storage=.d2c/auth.json` |
| `UNSAFE_PATH` / `PROTECTED_PATH` | 写入路径在项目外，或属于受保护的位置 | 换成项目内的普通目录 |
| `INVALID_ASSET_NAMES` / `INVALID_ASSET_IDS` | `asset-names.json` 不是“节点 ID → 文件名”的 JSON，或 `--ids` 包含不在 `graphics.json` 里的节点 | 修正文件内容或节点 ID 后重新导出 |
| `ENTRY_NOT_FOUND` | `check_components.py` 的 `--entry` 指向的页面文件不存在 | 传入页面入口的 Vue / React 源文件路径 |
| `QA_REFERENCE_TRANSPARENT` | 参考图背景透明，默认按白色比对，深色页面可能误报差异 | 用 `--ref-bg "#rrggbb"` 指定页面的实际底色 |
| 页面被新手引导、协议、活动弹窗挡住 | 页面打开时会弹出前置弹窗 | 用 `--dismiss "<selector>"` 自动关闭 |
| 数值达标但结论为 `RESTORED_WITH_GAPS`，提示 `design fonts not available` | 设计稿用的字体（如 `Inter`、`SF Pro Text`）没有安装，浏览器用了其他字体 | 在项目里引入对应的 Web 字体；如果字体差异可以接受，也可以按现状交付 |

## 数据安全与边界

- **令牌不以明文保存**：令牌只从环境变量（`FIGMA_ACCESS_TOKEN` / `FIGMA_TOKEN`）或系统钥匙串读取；存入钥匙串时通过 stdin 传递，不会出现在命令行参数里。令牌通过 `X-Figma-Token` 请求头发送，不会写进 URL、缓存、日志或报告。输出中出现的当前令牌值和 `figd_*` 都会被替换成 `***`。
- **写入限制在项目内**：所有写入都会检查路径必须在目标项目根目录之内。不允许 `..` 跳出目录，也不允许通过符号链接写到项目外（`UNSAFE_PATH`）；不允许写入 `.git`、`node_modules`、`.env*` 和私钥证书类文件（`PROTECTED_PATH`）。
- **不修改项目依赖**：运行依赖只装在 Skill 目录里（`.venv`、`node_modules`），不会在你的项目里执行 `npm install`。AI 助手需要新增项目依赖、改全局样式或主题配置时，会先询问你。
- **网络访问范围**：只有 `figma_index.py`、`figma_fetch.py`、`export_assets.py`、`tasks.py prefetch` 会访问 `api.figma.com` 及其图片资源地址；`measure.py` 只访问你指定的 `--url`。

## 已知限制

- 有对应 Figma 画板的交互状态（弹窗、抽屉、Tab、Hover、报错状态）可以用 `--click` / `--hover` / `--fill` 触发后逐个测量。**没有对应画板**的交互逻辑（如点击关闭弹窗、翻页请求）不做像素比对，只检查控件是否真的可以交互，并记录页面报错。
- 不支持 Vue 2。
- 字体渲染因操作系统而异。设计字体没有安装时，文字相关的差异会被标记为未测量项。

## 开发与自测

```bash
pip install -r requirements.txt
npm install && npx playwright install chromium
python3 -B -m unittest discover -s tests -v
```

仓库结构：

```text
d2c/
├── SKILL.md          # AI 助手读取的执行规范（入口）
├── scripts/          # 9 个命令行脚本 + lib/ 公共模块 + capture.mjs（Playwright 采集）
├── references/       # 9 篇还原规则文档，按步骤读取
├── examples/         # 离线示例：coupon-card（正确实现 / 有缺陷的实现 / 设计 JSON / 参考图）
└── tests/            # 单元测试
```

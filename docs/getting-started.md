[返回 README](../README.md) · [English](getting-started.en.md)

# 安装与使用示例

## 安装 Skill

把下面这句话发给你的 AI 助手：

```text
下载并安装此 Skill：https://github.com/wizstar-ai/d2c.git
```

AI 会把 Skill 放到它自己的 Skills 目录。运行依赖（Pillow、Playwright）在首次使用时由 AI 自动执行 `python3 scripts/doctor.py --install` 安装，只装在 Skill 目录内，不改动业务项目。

<details>
<summary>手动安装</summary>

```bash
git clone --depth 1 https://github.com/wizstar-ai/d2c.git ~/.claude/skills/d2c   # Codex 换成 ~/.codex/skills/d2c

# 可选：提前安装运行依赖（已装的会跳过；本机有 Chrome 时跳过 150MB Chromium 下载）
cd ~/.claude/skills/d2c && npm run setup
```

只检查不安装运行 `python3 scripts/doctor.py`；强制下载 Playwright Chromium 运行 `python3 scripts/doctor.py --install --force-chromium`。
</details>

## 离线示例

在安装好的 D2C 目录下打开终端，运行以下命令。脚本会在临时目录里生成报告。两份页面使用同一份参考图，具体分数会随字体和浏览器环境变化。

```bash
SKILL="$PWD"
DEMO_DIR="$(mktemp -d)"
cd "$DEMO_DIR"

# 1. 用离线 JSON 生成设计数据
python3 "$SKILL/scripts/figma_fetch.py" \
  --from-json "$SKILL/examples/coupon-card/figma-nodes.json" \
  --reference "$SKILL/examples/coupon-card/reference.png"

cat .d2c/EXAMPLEcoupon_1-1/outline.txt

# 2. 测量正确的实现 → 预期：conclusion: RESTORED
python3 "$SKILL/scripts/measure.py" \
  --design .d2c/EXAMPLEcoupon_1-1 \
  --url "file://$SKILL/examples/coupon-card/correct.html"

# 3. 测量有问题的实现 → 预期：conclusion: NOT_RESTORED，列出 5 处属性差异和 1 个缺失图标
python3 "$SKILL/scripts/measure.py" \
  --design .d2c/EXAMPLEcoupon_1-1 \
  --url "file://$SKILL/examples/coupon-card/buggy.html"
```

## 配置 Figma 令牌

1. 打开 Figma → 左上角头像 → **Settings → Security → Personal access tokens** → **Generate new token**。
2. 权限只勾选 **File content: Read-only**，复制生成的 `figd_...` 令牌。
3. 保存令牌。脚本按 `FIGMA_ACCESS_TOKEN` → `FIGMA_TOKEN` → 系统钥匙串的顺序读取。

> [!WARNING]
> 不要把令牌粘贴到聊天窗口里，也不要写进项目文件。

**方式 A：一条命令存入系统钥匙串（推荐，不用重启会话）**

在**你自己的终端**里运行（支持 `!` 前缀的 AI 助手也可以在对话框里运行），按提示粘贴令牌，输入时不显示：

```bash
cd ~/.claude/skills/d2c
python3 scripts/doctor.py --set-token      # 或：npm run set-token
```

- 默认会调用 Figma `GET /v1/me` 校验令牌，通过后才保存，并显示对应的 Figma 账号名。离线环境可以加 `--no-verify` 跳过校验。
- 令牌保存在 macOS 钥匙串（Linux 为 `secret-tool` / Secret Service），不会写成明文文件。保存后脚本马上就能读到，**不用 export，也不用重启终端或 AI 助手会话**。
- 更换令牌：重新运行 `--set-token`。删除令牌：`python3 scripts/doctor.py --clear-token`。查看令牌来源：`python3 scripts/doctor.py`（不显示令牌值）。
- 第一次读取时如果 macOS 弹出钥匙串授权，选择「始终允许」。
- 兼容旧方式：之前用 `security add-generic-password -a "$USER" -s figma-access-token -w` 存过令牌的，不用重新配置；`~/.zshenv` 里读取钥匙串的那行 export 可以保留，也可以删掉。

**方式 B：普通环境变量（无钥匙串的 Linux、CI）**

```bash
export FIGMA_ACCESS_TOKEN="figd_你的只读令牌"
```

**方式 C：Windows PowerShell**

```powershell
[Environment]::SetEnvironmentVariable("FIGMA_ACCESS_TOKEN", "figd_你的只读令牌", "User")
```

环境变量的优先级高于钥匙串。用方式 B、C 设置后，需要**重新打开终端和 AI 助手会话**才会生效。

## 使用示例

在**目标前端项目的根目录**启动 AI 助手，然后直接用自然语言描述任务。

<details open>
<summary><b>场景 1：还原单张画板</b>（链接带 <code>node-id</code>）</summary>

在 Figma 里右键画板，选择 **Copy link to selection**，得到带 `node-id=...` 的链接：

> 按这个 Figma 设计稿在 `src/pages/appointment` 下实现预约详情页，挂到 `/appointment` 路由上，完成后跑浏览器测量验收：
> https://www.figma.com/design/xxxx/App?node-id=96-21556

</details>

<details>
<summary><b>场景 2：PRD + 整个 Figma 文件</b></summary>

只有整份 Figma 文件链接和一份需求文档时：

> 按 `docs/iteration-3-prd.md` 的一期需求，在这个 Figma 文件里找到对应的画板，先列一份“需求 ↔ Figma 节点映射与拆分表”（有重名稿或缺设计的先让我确认），确认后逐个还原并测量验收：
> https://www.figma.com/design/xxxx/App-Design-Master

</details>

<details>
<summary><b>场景 3：超长落地页分块还原</b></summary>

页面高度有几千像素、包含多个业务模块时：

> 这个落地页很长，请先用 `figma_index` 查看它的子区块并拆成几个子任务，逐块还原并测量达标后，再做一次整页测量：
> https://www.figma.com/design/xxxx/Landing?node-id=2-13683

</details>

<details>
<summary><b>场景 4：检查已有页面的还原度并修复</b></summary>

> 本地服务已经跑在 `http://localhost:5173/checkout` 了，请对照这个 Figma 链接测量当前页面的还原度，列出差异并修到达标：
> https://www.figma.com/design/xxxx/Shop?node-id=45-678

</details>

<details>
<summary><b>场景 5：只读分析（不改代码）</b></summary>

> 只读分析，不要改项目代码：对照这段需求列表，检查这个 Figma 文件里哪些状态已经有设计稿、哪些缺失，并导出目标画板的颜色和字号清单：
> https://www.figma.com/design/xxxx/DesignSystem

</details>

## 支持范围

| 维度 | 支持情况 |
|---|---|
| **前端框架** | React、Vue 3（单包工程，或用 `--package` 指定 Monorepo 子包） |
| **UI 组件库识别** | Ant Design、Material UI、MUI Joy、Chakra UI、Arco Design、TDesign、Mantine、Radix Themes、Headless UI、shadcn/ui、Element Plus、Ant Design Vue、Naive UI、Vuetify、Vant、PrimeVue、Quasar；也支持不用 UI 库的项目 |
| **图标库识别** | Ant Design Icons、Material Icons、Element Plus Icons、Lucide、React Icons、Heroicons、Iconify、Tabler、Phosphor |
| **样式方案识别** | Tailwind CSS、UnoCSS、CSS Modules、Sass、Less、styled-components、Emotion、vanilla-extract |
| **AI 助手** | Claude Code、Codex CLI，以及其他支持 `SKILL.md` 规范、能执行终端命令的 AI 编程助手 |
| **运行环境** | Python 3.9+（只依赖 `Pillow`）、Node.js 18+、Playwright Chromium 或本机已安装的 Google Chrome |

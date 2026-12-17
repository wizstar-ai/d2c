# 需求映射与任务拆分

> 什么时候读：用户给出了 PRD / 多条需求描述 + 整文件或大 Section 的 Figma 链接（甚至没有 `node-id`），或者单张画板高度很大（> 2000px）、包含多个弹窗/状态，需要先确认实现范围并拆分子任务时。

## 1. 两段式轻量探索（不拉全量树）

不要对整文件或未确认的大容器直接运行 `figma_fetch.py`。先用 `figma_index.py` 拉取浅层目录：

```bash
# 1) 整文件目录（自动展开 Page 与 Section，列出所有顶层画板尺寸和文案预览）
python <skill>/scripts/figma_index.py "https://www.figma.com/design/<fileKey>/<name>"

# 2) 对命中的大 Section 或超长画板下钻一层，查看内部子区块与标题文案
python <skill>/scripts/figma_index.py "https://www.figma.com/design/<fileKey>/<name>?node-id=99-1" --depth 3

# 3) 遇到重名或新旧稿疑似重影时，只对候选节点拉 1x 缩略图肉眼判别
python <skill>/scripts/figma_index.py "https://www.figma.com/design/<fileKey>/<name>" --thumbnails 10:2,10:8
```

阅读生成的 `index.txt`（格式：`[FRAME] #节点ID "名称" 宽x高 children=N texts=[...]`），凭画板名称、尺寸与内部关键文案建立候选对应关系。注意：设计师有时会用一个数千至数万像素宽的外层 `Frame`（如 `32000x6000`）代替 `Section` 框住多张业务画板，看到这类巨型外层 Frame 时用 `--node-id <该ID>` 下钻一层即可展开里面的各张画板。

## 2. 映射与排除规则

1. **按“业务模块 + 状态”拆解需求**：从 PRD 或用户描述中提取本期要做的页面、组件及交互态（默认态、空状态、弹窗/抽屉、异常态），明确标出文档中声明“本期不做 / 二期”的条目。
2. **剔除历史稿与无关稿**：Figma 文件常留有过程稿。名称含 `old / 废弃 / 备份 / copy / 历史 / v1旧` 或文案与 PRD 明显冲突的画板不得纳入实现；拿不准哪张是终稿时列为“有歧义”。
3. **不编造缺失设计**：PRD 写了某个页面/状态但 Figma 目录里没有对应画板时，在映射表中如实标为**设计缺失**，先请用户确认是等设计补稿还是本期跳过；确认跳过后在 `tasks.py` 中记为 `=MISSING`（或执行 `tasks.py skip T<n> --reason "..."`），绝不凭空猜测视觉样式硬写。
4. **下沉到可独立测量的子任务粒度**：
   - **整页场景画板中的局部模块或弹窗（必做下沉）**：如果设计师把局部业务模块（如首页中间的某个活动卡片）或弹窗画在了 `1440×1482` 整页背景画板里，而 PRD 只改该局部模块或弹窗，**子任务的目标节点必须下沉到该内部业务 Frame / 弹窗本体 Frame 的 `nodeId`**（不要把整张页面设为还原根，否则 `skeleton.html` 和导出图片会混入大量无关的导航栏与瀑布流噪音）；
   - **多页面 / 主页面 + 交互态画板（弹窗、抽屉、Tab 页、Hover 变体、空状态、报错态）**：每个有独立 Figma 画板或变体的状态都拆为 **1 个独立子任务**（测量时通过 `measure.py` 的 `--click` / `--hover` / `--fill` 顺序触发到该状态逐个量化验收，不能只测默认态）；
   - **超长单页（如高度 > 2000px 的落地页 / 首页）**：用 `--node-id <画板ID> --depth 3` 查看其直接子区块（如 Hero、特性区、评价区、页脚），按 3～6 个区块拆分子任务逐块还原与测量，最后追加 1 个整页联调测量任务。

## 3. 输出《需求 ↔ Figma 节点映射与拆分表》

动手写代码前，先整理如下对照表（多任务时建议一并标出**前置依赖**与**计划落地边界 `@scope`**，供 `tasks.py` 自动排布并行波次）：

| 序号 | 需求模块 / 状态 | 对应 Figma 节点 | 匹配状态 | 前置依赖 | 计划落地位置（`@scope`） |
|---|---|---|---|---|---|
| T1 | 公共导航与路由壳层 | `#96:21500 "App Shell"` (1440x900) | 已确认 | — | `src/layouts,src/router` |
| T2 | 预约详情页（主视图） | `#96:21556 "Appointment Detail"` (1440x900) | 已确认 | `T1` | `src/pages/appointment` |
| T3 | 取消预约确认弹窗 | `#96:21800` vs `#96:21910`（两张同名画板） | **有歧义** | `T2` | `src/pages/appointment/CancelModal.tsx` |
| T4 | 订单中心页 | `#96:22100 "Order Center"` (1440x900) | 已确认 | `T1` | `src/pages/orders` |
| — | 网络异常空状态 | — | **设计缺失** | — | 待确认是否本期跳过 |

- **停下确认的条件**：表中只要存在 **“有歧义”** 或 **“设计缺失”**，或者链接里画板很多而用户没指明做哪几张，或者 SKILL.md「需求理解与歧义检查」发现 PRD 层面的歧义（PRD 与设计稿冲突、关键交互或业务规则未定义、数据来源不明、与目标页面现有逻辑冲突），**先发这张表和待确认问题请用户拍板**，确认前不改业务代码。
- **直接推进的条件**：全部需求条目均唯一命中明确节点，且 PRD 无上述歧义时，展示该拆分表与简短《需求理解》（本期范围 + 自行假设）后直接落盘任务单并按波次推进。

## 4. 批量预拉取、波次并行闭环与汇总交付

- **落盘只读任务单（`tasks.py set`）并并发预拉取（`tasks.py prefetch`）**：拆分表确定后，执行 `tasks.py set` 记录子任务清单（可在末尾追加可选的 `@<写入目录>` 与 `^<前置任务ID>`，完全向后兼容纯 `"标题=nodeId"` 写法，且零门禁耦合），随后执行 `tasks.py prefetch` 一次性合批请求 Figma API 并多线程并发下载全部 2x 参考图与 `skeleton.html`：

```bash
python <skill>/scripts/tasks.py set --url "<Figma 文件链接>" \
  "公共导航壳层=96:21500@src/layouts,src/router" \
  "预约详情页=96:21556@src/pages/appointment^T1" \
  "取消确认弹窗=96:21800@src/pages/appointment/CancelModal.tsx^T2" \
  "订单中心页=96:22100@src/pages/orders^T1" \
  "网络异常空状态=MISSING"

# 用户确认某项本期跳过时：
python <skill>/scripts/tasks.py skip T3 --reason "用户确认二期实现"

# 同 fileKey 合批请求 /nodes 与 /images + 线程池并发编译全部待做节点的设计事实
python <skill>/scripts/tasks.py prefetch
```

- **波次自动规划与三道防撞车规则（`Wave Parallelism`）**：
  `tasks.py summary` 会自动算出无冲突执行波次（例如上例自动排出 `Wave 1 [T1] -> Wave 2 [T2, T4 (可并行)] -> Wave 3 [T3]`）：
  1. **单向依赖自动推迟**：声明了 `^T2` 的子任务（如附属在列表页上的筛选抽屉/取消弹窗）严格排在 `T2` 之后的波次，绝不与尚未建好的母页面抢跑；
  2. **父子路径重叠自动拆波**：只有双方均显式声明 `@scope` 且路径互不相等、互不为父子目录（如 `src/pages/appointment` 与 `src/pages/orders`）才允许进入同一并行波次；父子重叠路径或未声明 `@scope` 的任务会自动拆到不同波次；
  3. **“并行写码 → 波内统一测量”纪律（防 HMR 闪屏）**：当 `readyWave` 标记 `parallelizable: true` 且宿主支持 Subagent 时，主 Agent 先固定路由桩，再派发并行 Subagents 各自只改自己的 `@scope` 和独立资源目录 `src/assets/<task-id>`；**必须等本波所有 Subagent 写码落盘静止后**再运行 `measure.py` 截图验收，防止一个 Subagent 保存代码触发 Vite HMR 刷新导致另一个正在截图的页面白屏或样式抖动。若宿主不支持 Subagent，则按波次顺序逐个实现并实测打卡。
- **机器自动汇总对账**：全部波次完成后，运行 `python <skill>/scripts/tasks.py summary`（自动从各节点的最新 `measure/*/report.json` 读取真实状态与分数，永远退出码 `0`）。若表中仍有 `PENDING` / `UNMEASURED` 条目，或提示 `测量后源码有改动，建议重测`（`stale`，如后续子任务挂弹窗按钮时改动了母页面源码），先补跑 `measure.py` 刷新报告再交付；最后将该汇总表直接放在最终交付报告开头。

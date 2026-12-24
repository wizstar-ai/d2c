# D2C · Design to Code

[![License: MIT](https://img.shields.io/badge/License-MIT-green.svg)](LICENSE)
![Python 3.9+](https://img.shields.io/badge/Python-3.9%2B-blue)
![Node.js 18+](https://img.shields.io/badge/Node.js-18%2B-339933)
![React | Vue 3](https://img.shields.io/badge/React%20%7C%20Vue%203-supported-61dafb)

**English** | [中文](README.md)

> A Figma design-restoration skill for AI coding assistants: it turns designs into real, interactive components inside **your existing** React / Vue 3 project, then uses **real-browser measurement** to decide whether the result is truly faithful.

**In one sentence**: you send a Figma link (optionally with a PRD) to an AI assistant like Claude Code or Codex, and it follows this skill's workflow: find the right frames → read precise design data → write code reusing your project's components and tokens → screenshot in a browser and compare item by item → repair based on the diff. Whether the result counts as "restored" is computed by a script against fixed thresholds — **the AI cannot declare success by itself**.

[![Watch D2C Skill reuse components, implement interactions and verify fixes in the browser](docs/showcase/demo-en.jpg)](https://d2c.baidu.com/#/?demo=video&lang=en)

[Watch the 72-second demo](https://d2c.baidu.com/#/?demo=video&lang=en) (English audio and captions) · [Quick start](#quick-start)

---

## Table of Contents

- [What It Solves](#what-it-solves)
- [How It Works](#how-it-works)
- [See It in Action](#see-it-in-action)
- [Key Features](#key-features)
- [Supported Stacks](#supported-stacks)
- [Quick Start](#quick-start)
- [Usage Examples](#usage-examples)
- [The 6-Step Workflow](#the-6-step-workflow)
- [Verdicts & Thresholds](#verdicts--thresholds)
- [CLI Reference](#cli-reference)
- [Troubleshooting](#troubleshooting)
- [Data Safety & Boundaries](#data-safety--boundaries)
- [Development & Self-Testing](#development--self-testing)

---

## What It Solves

Four common problems when doing "design-to-code" with AI:

| Common problem | What D2C does |
|---|---|
| Given a whole Figma file plus a PRD, the AI doesn't know which frame to build | Generates a catalog of every frame in the file and produces a requirement ↔ node mapping table, flagging duplicate old drafts and missing designs; asks you only when the PRD is ambiguous, otherwise starts right away |
| Generated code ignores the project's component library and CSS variables — everything is hand-rolled `<div>`s | Read-only scans the project and reuses existing components and tokens first, following the L1→L4 ladder |
| The AI glances at a screenshot and declares "perfectly restored" | The verdict is computed by `measure.py` against fixed thresholds, listing exactly which node and which property is off by how much |
| Tooling checks are so strict that a different project structure deadlocks | Except for path and credential safety, every check is **report-only, never blocking** — any project can run through the full loop |

---

## How It Works

The process has three phases: **Understand → Build → Verify**. If verification fails, it goes back to "Build" for targeted repairs until the thresholds are met.

```mermaid
%%{init: {"flowchart": {"nodeSpacing": 20, "rankSpacing": 28, "padding": 6}, "themeVariables": {"fontSize": "13px"}}}%%
flowchart LR
    IN(["Figma link"]) --> S1["🔍 Understand<br/>scope · read design · scan project"] --> S2["🛠️ Build<br/>pick components · export assets · write code"] --> S3["📏 Verify<br/>browser screenshot · item-by-item diff"]
    S3 -- pass --> OK(["✅ Deliver"])
    S3 -. "fail · up to 3 rounds" .-> S2

    classDef io fill:#1F2937,stroke:#1F2937,color:#FFFFFF
    class IN,OK io
    style S1 fill:#EEF4FF,stroke:#93B4FD,color:#1E3A8A
    style S2 fill:#ECFDF3,stroke:#86EFAC,color:#14532D
    style S3 fill:#FFF7ED,stroke:#FDBA74,color:#7C2D12
```

**Scripts do the measuring, the AI does the writing, and the numbers decide.** Reading designs, scanning the project, browser measurement, and verdict computation are all done by scripts; understanding requirements, choosing components, writing and repairing code are done by the AI assistant. See [The 6-Step Workflow](#the-6-step-workflow) for details.

---

## See It in Action

From a real-world project (a Christmas blind-box campaign page, the combined hover state): Figma design on the left, the browser implementation in the middle, and the diff heatmap on the right. This one scored **0.910 fidelity** with zero structural or graphics alerts — the gold template frame, expanded gift capsule, and photo-replace overlay are all aligned. The residual pixel diff comes from glitter-noise interpolation on the locked cards and font-rendering fallback (the design's custom fonts were not installed), both honestly recorded.

![Compare: Figma design | browser implementation | diff heatmap](docs/showcase/t4-interactive-hover-final-compare.png)

---

## Key Features

- **PRD ↔ large Figma file mapping**: works with whole-file links that have no `node-id`. Generates a Page / Section / Frame catalog with text previews in seconds, then matches it against the PRD to find the right frames, duplicate old drafts, and missing designs.
- **Batch fetching & parallel planning**: multiple frames from the same file are merged into a single API request, with multi-threaded 2x reference-image downloads. Very large frames are automatically split into layered batches and stitched back together. Tasks are scheduled into parallel "waves" based on each task's target directories (`@scope`) and dependencies (`^T1`).
- **Precise design data (`outline.txt` + `skeleton.html`)**: hidden layers are filtered out; free-form canvases without Auto Layout are reordered visually and compiled into inferred Flex / Grid layouts; an HTML reference skeleton with full `data-figma-node` markers and exact dimensions is generated. Even models that cannot see images can reconstruct complex layouts from it. Rich-text segment styles, image cropping, and glow/blur effects are supported.
- **Property-by-property diffing, not just a similarity score**: reads the browser's `getComputedStyle` actual values and compares them item by item against Figma design values (font size, color, radius, position, dimensions, etc.), with a 3×3 region diff grid, structural warnings, and repair suggestions. Text-only models can locate the problem too.
- **Verdicts cannot be faked**: the thresholds for `RESTORED` / `RESTORED_WITH_GAPS` / `NOT_RESTORED` are hard-coded in the script and cannot be loosened via parameters. Every measurement produces a triptych `compare.png` (design | implementation | diff) plus a delta against the previous round (resolved / persisting / newly introduced issues).
- **Reuse project components first (L1→L4)**: automatically detects monorepo shared UI packages, wrapper libraries, and base component libraries, and picks the implementation approach in this order:
  - **L1**: a component variant matches the design directly (e.g. `<Button type="primary">`)
  - **L2**: component + local style overrides
  - **L3**: borrow the component's behavior (modal open/close, focus management) with a custom look
  - **L4**: native elements only for non-control containers
- **Business component split & reuse check**: based on the candidate sections and repeated items in `component-plan.json`, independent business areas and repeated cards go into child component files. After coding, `check_components.py` checks read-only whether the page is split, whether any file exceeds 350 lines, and whether native form / overlay elements have a reusable project component (categories the project consistently writes natively are not flagged).
- **Semantic asset names**: exported icons and images are named by purpose instead of `Frame 12.png`. Layers with unclear meaning are flagged for review and the AI names them in `asset-names.json`; when an export is partial, `--ids` re-exports only those items.
- **Fits the host page**: container width aligns with sibling modules and the project's existing responsive rules. Measurement checks for host-width inconsistency (`HOST_WIDTH_MISMATCH`) and controls overflowing the panel (`PANEL_OVERFLOW`).
- **Delivers interactive components**: inputs accept text, buttons click, tabs switch, and callbacks are exposed via Props. Measurement scans for and flags controls that "look like buttons but are dead `<div>`s".

---

## Supported Stacks

| Dimension | Support |
|---|---|
| **Frontend frameworks** | React, Vue 3 (single-package projects, or `--package` for a monorepo sub-package) |
| **UI library detection** | Ant Design, Material UI, MUI Joy, Chakra UI, Arco Design, TDesign, Mantine, Radix Themes, Headless UI, shadcn/ui, Element Plus, Ant Design Vue, Naive UI, Vuetify, Vant, PrimeVue, Quasar; projects without a UI library are also supported |
| **Icon library detection** | Ant Design Icons, Material Icons, Element Plus Icons, Lucide, React Icons, Heroicons, Iconify, Tabler, Phosphor |
| **Styling approach detection** | Tailwind CSS, UnoCSS, CSS Modules, Sass, Less, styled-components, Emotion, vanilla-extract |
| **AI assistants** | Claude Code, Codex CLI, and any AI coding assistant that supports the `SKILL.md` convention and can run terminal commands |
| **Runtime** | Python 3.9+ (only depends on `Pillow`), Node.js 18+, Playwright Chromium or a locally installed Google Chrome |

---

## Quick Start

### Step 1: Install the skill

Send this sentence to your AI assistant (Claude Code, Codex, Cursor, etc.):

```text
Download and install this skill: https://github.com/wizstar-ai/d2c.git
```

The AI puts the skill into its own skills directory. Runtime dependencies (Pillow, Playwright) are installed automatically on first use via `python3 scripts/doctor.py --install`, only inside the skill directory, never touching your project.

<details>
<summary>Manual install</summary>

```bash
git clone --depth 1 https://github.com/wizstar-ai/d2c.git ~/.claude/skills/d2c   # for Codex use ~/.codex/skills/d2c

# Optional: install runtime dependencies in advance (skips what's installed; skips the 150MB Chromium download if Chrome exists)
cd ~/.claude/skills/d2c && npm run setup
```

To check without installing, run `python3 scripts/doctor.py`; to force-download Playwright Chromium, run `python3 scripts/doctor.py --install --force-chromium`.
</details>

### Step 2: Configure a Figma read-only token

1. Open Figma → your avatar (top left) → **Settings → Security → Personal access tokens** → **Generate new token**.
2. Grant only **File content: Read-only**, then copy the generated `figd_...` token.
3. Save the token. The scripts look it up in this order: `FIGMA_ACCESS_TOKEN` → `FIGMA_TOKEN` → system keychain.

> [!WARNING]
> Never paste the token into a chat window or commit it into project files.

**Option A: one command to store it in the system keychain (recommended, no restart needed)**

Run this in **your own terminal** (or in an AI assistant chat box that supports the `!` prefix), then paste the token when prompted; input is hidden:

```bash
cd ~/.claude/skills/d2c
python3 scripts/doctor.py --set-token      # or: npm run set-token
```

- By default the token is checked against Figma `GET /v1/me` and saved only if valid; the matching Figma account name is shown. Add `--no-verify` to skip the check when offline.
- The token is stored in the macOS Keychain (Secret Service via `secret-tool` on Linux), never as a plaintext file. The scripts can read it right away — **no export, no restarting the terminal or the AI assistant session**.
- To replace the token, rerun `--set-token`. To remove it, run `python3 scripts/doctor.py --clear-token`. To see where the token comes from, run `python3 scripts/doctor.py` (the value is never printed).
- If macOS asks for keychain access on first read, choose "Always Allow".
- Backward compatible: a token already saved with `security add-generic-password -a "$USER" -s figma-access-token -w` is read as is. The export line in `~/.zshenv` that reads it from the keychain can stay or be removed.

**Option B: plain environment variable (Linux without a keychain, CI)**

```bash
export FIGMA_ACCESS_TOKEN="figd_your_readonly_token"
```

**Option C: Windows PowerShell**

```powershell
[Environment]::SetEnvironmentVariable("FIGMA_ACCESS_TOKEN", "figd_your_readonly_token", "User")
```

Environment variables take precedence over the keychain. With Option B or C, **reopen the terminal and the AI assistant session** for it to take effect.

### Step 3: Verify the environment in 1 minute, no token needed

Use the built-in coupon-card example to confirm the environment and measurement pipeline work:

```bash
mkdir -p /tmp/d2c-demo && cd /tmp/d2c-demo
SKILL=~/.claude/skills/d2c

# 1. Generate design data from the offline JSON
python3 "$SKILL/scripts/figma_fetch.py" \
  --from-json "$SKILL/examples/coupon-card/figma-nodes.json" \
  --reference "$SKILL/examples/coupon-card/reference.png"

cat .d2c/EXAMPLEcoupon_1-1/outline.txt

# 2. Measure the correct implementation → expected: conclusion: RESTORED (fidelity 1.000)
python3 "$SKILL/scripts/measure.py" \
  --design .d2c/EXAMPLEcoupon_1-1 \
  --url "file://$SKILL/examples/coupon-card/correct.html"

# 3. Measure the buggy implementation → expected: conclusion: NOT_RESTORED, listing 5 property diffs and 1 missing icon
python3 "$SKILL/scripts/measure.py" \
  --design .d2c/EXAMPLEcoupon_1-1 \
  --url "file://$SKILL/examples/coupon-card/buggy.html"
```

---

## Usage Examples

Start the AI assistant **at the root of your target frontend project**, then describe the task in natural language.

<details open>
<summary><b>Scenario 1: restore a single frame</b> (link with <code>node-id</code>)</summary>

In Figma, right-click the frame and choose **Copy link to selection** to get a link with `node-id=...`:

> Implement the appointment detail page under `src/pages/appointment` from this Figma design, mount it on the `/appointment` route, and run browser measurement when done:
> https://www.figma.com/design/xxxx/App?node-id=96-21556

</details>

<details>
<summary><b>Scenario 2: PRD + whole Figma file</b></summary>

When all you have is a whole-file link and a requirements document:

> Per the phase-1 requirements in `docs/iteration-3-prd.md`, find the matching frames in this Figma file and first produce a requirement ↔ Figma node mapping & split table (let me confirm duplicates or missing designs first), then restore and measure each one:
> https://www.figma.com/design/xxxx/App-Design-Master

</details>

<details>
<summary><b>Scenario 3: restoring a very long landing page in chunks</b></summary>

For pages thousands of pixels tall with multiple business modules:

> This landing page is very long. First use `figma_index` to inspect its sections and split it into sub-tasks; restore and measure each chunk to standard, then run a full-page measurement:
> https://www.figma.com/design/xxxx/Landing?node-id=2-13683

</details>

<details>
<summary><b>Scenario 4: audit an existing page and repair it</b></summary>

> The dev server is already running at `http://localhost:5173/checkout`. Measure the current page's fidelity against this Figma link, list the differences, and fix them to standard:
> https://www.figma.com/design/xxxx/Shop?node-id=45-678

</details>

<details>
<summary><b>Scenario 5: read-only analysis (no code changes)</b></summary>

> Read-only analysis — do not modify project code: against this requirement list, check which states in this Figma file already have designs and which are missing, and export the color and font-size inventory of the target frames:
> https://www.figma.com/design/xxxx/DesignSystem

</details>

---

## The 6-Step Workflow

After a task is kicked off, the AI assistant first lists an execution plan with its own task-list tool (e.g. Claude Code's `TodoWrite`, Codex CLI's `update_plan`). Multi-frame tasks expand into `T1 / T2 / ...` sub-tasks. It then proceeds per [SKILL.md](SKILL.md):

| Step | What happens | Scripts / rules used |
|---|---|---|
| **1. Scope** | With a PRD, read the requirements first and check for ambiguity; ask you if anything is ambiguous, otherwise continue. A single frame goes on to step 2. For PRD + large files or very long frames: generate the frame catalog, produce the requirement ↔ node mapping & split table, then register tasks and batch-prefetch | `figma_index.py`, `tasks.py`, [requirement-mapping.md](references/requirement-mapping.md) |
| **2. Read design & scan project** | Generate design data (outline, reference skeleton, palette, candidate business sections, 2x reference image); read-only detection of the project's framework, UI libraries, local components and their Props, CSS variables, and layout rules | `figma_fetch.py`, `detect_project.py` |
| **3. Pick components & export assets** | Split business components first, then list an L1→L4 selection table for every control; name unclear layers in `asset-names.json`, then export SVG / PNG (identical files are deduplicated) and generate `asset_manifest.txt` | `export_assets.py`, [component-selection.md](references/component-selection.md), [icon-and-assets.md](references/icon-and-assets.md) |
| **4. Write code** | Structure and hierarchy follow `skeleton.html`; adaptive layout follows project rules; deliver interactive components with `data-figma-node="<nodeId>"` on key elements | [layout-rules.md](references/layout-rules.md), [css-mapping.md](references/css-mapping.md), [interaction-and-state.md](references/interaction-and-state.md) |
| **5. Browser measurement** | Check component split and reuse with `check_components.py` first; then screenshot at DPR 2, read computed styles, output verdict, ranked diff regions, property-level diffs, and `compare.png` | `check_components.py`, `measure.py` |
| **6. Repair & deliver** | Repair in the order "top displacement → size → color/weight/radius → icons", **at most 3 rounds**; multi-task summaries via `tasks.py summary`; the report adds requirement coverage (where each requirement is implemented and how it was verified) and assumptions made; clean up `data-figma-node` markers when needed | `measure.py`, `tasks.py`, `clean_markers.py`, [repair-round.md](references/repair-round.md) |

### Artifact directory `.d2c/`

All caches and measurement results live in the target project's `.d2c/` directory. On first run, `.d2c/.gitignore` is created automatically and `.d2c/` is appended to the local `.git/info/exclude`. It **never shows up in `git status` and never modifies your `.gitignore`**.

```text
.d2c/
├── cache/                     # Figma API response cache; re-runs don't re-request
├── project.json               # Project environment: framework, UI libs, local components, CSS variables, layout rules
├── tasks.json                 # Multi-task split records (optional, supports resume)
├── log.jsonl                  # History of all measurements
├── <fileKey>_index/           # figma_index.py: whole-file / large-section catalog
│   ├── index.txt              #   readable Page / Section / Frame catalog with text previews
│   ├── index.json             #   structured catalog tree
│   └── thumbnails/            #   candidate frame thumbnails (--thumbnails)
└── <fileKey>_<nodeId>/        # figma_fetch.py: a single design node
    ├── outline.txt            #   ★ read this first: one line per node — position, CSS, image crops, rich-text segments
    ├── skeleton.html          #   ★ reference skeleton: full structure, exact dimensions, data-figma-node markers
    ├── palette.json           #   usage frequency of colors, fonts, radii, spacing, shadows (for aligning with project tokens)
    ├── component-plan.json    #   candidate business sections, repeated node groups, and split suggestions
    ├── graphics.json          #   icons, illustrations and bitmaps that need file export, with suggested names and review flags
    ├── asset-names.json       #   optional: asset names the AI assigns to unclear layers (node ID → file name)
    ├── assets.json            #   export_assets.py results
    ├── asset_manifest.txt     #   local file ↔ design node mapping
    ├── design.json            #   full design data
    ├── reference.png          #   2x reference image exported from Figma
    └── measure/<timestamp>/   #   results of each measurement
        ├── compare.png        #     triptych: design | implementation | diff
        ├── actual.png         #     2x browser screenshot
        ├── diff.png           #     diff heatmap (red = changed pixels)
        └── report.json        #     full measurement report, incl. comparison with the previous round
```

---

## Verdicts & Thresholds

| Verdict | Conditions | Meaning |
|---|---|---|
| ✅ **`RESTORED`** | Measurement valid, `fidelity ≥ 0.90` and `changedPixelRatio ≤ 0.10`, no failed additional checks, no unmeasured items | Restored |
| ⚠️ **`RESTORED_WITH_GAPS`** | All checks pass, but some items could not be measured | Meets the bar overall, but some things couldn't be verified — manual confirmation needed (see below) |
| ❌ **`NOT_RESTORED`** | Any visual metric below threshold, a failed additional check, or an invalid measurement (e.g. an all-white screenshot) | Not restored; the report lists the worst regions and the specific properties |

**Additional checks** (any failure means `NOT_RESTORED`):

- `HOST_WIDTH_MISMATCH`: container width inconsistent with sibling modules on the host page
- `PANEL_OVERFLOW`: child controls overflow the panel border
- With `--responsive`: horizontal overflow, truncated text, or missing elements at other screen widths, or a hard-coded width that doesn't fill large screens

**Common unmeasured items** (lead to `RESTORED_WITH_GAPS`):

- The design's fonts are not installed on the page or machine, or font loading failed
- Image, font, or stylesheet requests failed
- Some design nodes have no matching element on the page
- Dynamic image regions masked via `--mask-nodes`
- The page stretches with the host container; horizontal pixel diffs are reference-only

**Metric definitions**:

- `fidelity` = `1 − RMS(ΔR, ΔG, ΔB, ΔA) / 255` — the complement of the root-mean-square error across RGBA channels; closer to 1 is better.
- `changedPixelRatio` = fraction of pixels where any RGB channel differs by `> 8` (out of 255).
- `textMasked`: the same metrics recomputed with text regions greyed out, to separate layout/color differences from font-rendering differences across systems.
- Both the reference image and the screenshot are compared at their original size, fixed at **2x / DPR 2**. On size mismatch, only the right and bottom edges are padded with the background color — **never scaled**.

> [!IMPORTANT]
> Thresholds are fixed in the script and cannot be loosened via parameters. Neither `RESTORED_WITH_GAPS` nor `NOT_RESTORED` counts as "restored".

---

## CLI Reference

All scripts can be run directly in a terminal (from the target project's root; `$SKILL` is the skill's install directory).

| Script | Purpose |
|---|---|
| [`figma_index.py`](#figma_indexpy--whole-file--large-frame-catalog) | Whole-file / large-frame catalog |
| [`figma_fetch.py`](#figma_fetchpy--read-design-data-for-a-single-node) | Read design data for a single node |
| [`detect_project.py`](#detect_projectpy--detect-project-stack-components--tokens) | Detect project stack, components & tokens |
| [`export_assets.py`](#export_assetspy--export-icons--images) | Export icons & images |
| [`check_components.py`](#check_componentspy--component-split--reuse-check) | Component split & reuse check |
| [`measure.py`](#measurepy--browser-screenshots--property-level-verification) | Browser screenshots & property-level verification |
| [`tasks.py`](#taskspy--multi-task-splitting-prefetch--summary) | Multi-task splitting, prefetch & summary |
| [`clean_markers.py`](#clean_markerspy--remove-node-markers) | Remove `data-figma-node` markers |
| [`doctor.py`](#doctorpy--environment-check--dependency-install) | Environment check & dependency install |

### `figma_index.py` — whole-file / large-frame catalog

```bash
# Whole-file catalog (no node-id needed; Pages and Sections are expanded automatically)
python3 "$SKILL/scripts/figma_index.py" "https://www.figma.com/design/<fileKey>/<name>"

# Inspect sub-sections of a Section or a very long frame
python3 "$SKILL/scripts/figma_index.py" "https://www.figma.com/design/<fileKey>/<name>?node-id=99-1" --depth 3

# Generate 1x thumbnails for duplicate or old/new candidate frames, to tell them apart
python3 "$SKILL/scripts/figma_index.py" "https://www.figma.com/design/<fileKey>/<name>" --thumbnails 10:2,10:8
```

Other options: `--refresh` (ignore cache), `--from-json <file>` (offline mode), `--project <dir>`.

### `figma_fetch.py` — read design data for a single node

```bash
python3 "$SKILL/scripts/figma_fetch.py" "https://www.figma.com/design/<fileKey>/<name>?node-id=1-23"
```

| Option | Description |
|---|---|
| `--file-key <key> --node-id <1:23>` | Specify file and node directly instead of a URL |
| `--project <dir>` | Target project root (defaults to current directory) |
| `--refresh` | Ignore local cache and re-request the Figma API |
| `--no-reference` | Skip `reference.png` rendering |
| `--from-json <nodes.json> [--reference <ref.png>]` | Offline mode — no network or token needed |

### `detect_project.py` — detect project stack, components & tokens

```bash
python3 "$SKILL/scripts/detect_project.py"                      # single-package project
python3 "$SKILL/scripts/detect_project.py" . --package apps/web # monorepo sub-package (also scans linked workspace UI packages)
```

Results print to the terminal and are saved to `.d2c/project.json`, including:

- Framework, installed UI libraries and icon libraries. Distinguishes the project's own wrapper libraries (`workspace-wrapper`) from base libraries (`base-library`), and lists each library's exported components and the ones actually used in the project.
- Local component inventory (`localComponents`) with entry files, `props`, `propTypes`, and Vue `slots`; monorepo shared packages are listed first.
- The project's responsive breakpoints and layout shells (`layoutAdaptation`), from `@media`, Tailwind `screens`, and Layout components' `minWidth` / `maxWidth`.
- CSS variable count and the start command.

### `export_assets.py` — export icons & images

```bash
python3 "$SKILL/scripts/export_assets.py" --design .d2c/<fileKey>_<nodeId> --out src/assets/figma
```

Options: `--ids 1:40,1:41` (export or re-export only specific nodes; other existing mappings are kept), `--no-fills` (skip bitmaps such as photos). After export, `asset_manifest.txt` is generated and local paths are written back into `skeleton.html`.

- **Asset names**: file names default to the suggested names in `graphics.json`. Layers with unclear meaning, or the same name used for different purposes, are marked `needsNameReview`; before exporting, write `asset-names.json` in the design directory, e.g. `{"152:10978": "icon-search", "152:11046": "gallery-main"}`.
- **Exit codes**: `0` complete; `1` is `PARTIAL` — resolve the `failed` and `nameReview` entries in the output, then re-export with `--ids`; `2` command error.

### `check_components.py` — Component split & reuse check

Run after coding and before measuring. It is read-only, never modifies files, and does not affect the browser measurement verdict. Starting from the page entry, it follows the local components that are actually rendered:

```bash
python3 "$SKILL/scripts/check_components.py" --design .d2c/<fileKey>_<nodeId> --entry src/pages/ProductPage.vue
```

| Warning | Meaning |
|---|---|
| `COMPONENT_SPLIT_REVIEW` | `component-plan.json` recommends a split, but the page has no child components, or several business sections live in one file |
| `COMPONENT_SIZE_REVIEW` | Some files exceed 350 lines (listed in `longFiles`) |
| `COMPONENT_REUSE_REVIEW` | Native form or overlay elements (grouped as action, input, choice, checkbox, switch, date, upload, tabs, dialog, etc.) have a reusable project component. `reuseCandidates` lists candidates in the order project library → local components → base library, and `nativeLocations` gives the source locations. Categories the project consistently writes natively are not flagged |

Handle them per [split review](references/component-selection.md#拆分复核) and [reuse review](references/component-selection.md#复用复核): switch to a project component where it fits, or state why the native element stays. Run `detect_project.py` first.

### `measure.py` — browser screenshots & property-level verification

```bash
# Measure the default state
python3 "$SKILL/scripts/measure.py" \
  --design .d2c/<fileKey>_<nodeId> \
  --url http://localhost:5173/your-route

# Measure an interactive state: type first, then click to open the modal, then screenshot and compare
python3 "$SKILL/scripts/measure.py" \
  --design .d2c/<fileKey>_<modalNodeId> \
  --url http://localhost:5173/your-route \
  --fill 'input[name="promo"]=VIP' \
  --click "#open-coupon-modal"
```

**Targeting & scope**

| Option | Description |
|---|---|
| `--selector ".card"` | Root element to screenshot (defaults to `[data-figma-node="<rootNodeId>"]`; also finds modals mounted to `<body>` via Portal / Teleport) |
| `--node-id <1:23>` | Measure only a sub-section or modal of a full-page design (auto-crops the region from the full-page reference image) |
| `--viewport 1440x900` | Browser viewport size (inferred from design width by default) |
| `--batch <cases.json \| '[...]'>` | Measure multiple nodes / interactive states with a single browser launch |

**Interaction & page preparation**

| Option | Description |
|---|---|
| `--click` / `--hover <selector>`, `--fill <selector>=<text>` | Interactions to perform before screenshotting; can be repeated and runs in command-line order |
| `--dismiss "<selector>"` | Close onboarding, consent, and other blocking modals first (repeatable, supports `text=...`, skipped silently if absent) |
| `--wait-for ".loaded"` / `--wait-ms 500` | Wait for async content, or wait an extra fixed duration |
| `--storage-state <auth.json>` | Inject login state (Cookie + localStorage). Auto-loaded from `.d2c/auth.json` when present; pass `none` to disable. Generate it once by logging in manually via `npx playwright open <url> --save-storage=.d2c/auth.json` |
| `--header "Name: Value"` | Extra request header (repeatable). **Only sent to same-origin requests of the measured page**; never written into reports |

**Comparison options**

| Option | Description |
|---|---|
| `--responsive [1280x800,1920x1080]` | Additionally check layout at other screen widths: horizontal overflow, truncated text, missing elements, large-screen fill. Without explicit sizes: use the project's declared breakpoints if any; otherwise test 1280 / 1920 for desktop designs and 320 / 430 for mobile designs |
| `--responsive-strategy <auto\|fill\|capped\|stepped\|scale\|scroll>` | Responsive strategy (defaults to `auto`) |
| `--mask-nodes <1:10,1:11>` | Mask dynamic image / video / QR-code regions served by real APIs, excluding them from pixel comparison (container size and radius are still checked); verdict becomes `RESTORED_WITH_GAPS` |
| `--ref-bg "#rrggbb"` | When the reference image has a transparent background, specify the page's actual background color |

**Browser & output**

| Option | Description |
|---|---|
| `--channel chrome` / `--executable <path>` | Use local Chrome or a specific browser binary (automatically falls back to local Chrome when Playwright Chromium is absent) |
| `--playwright <path>` | Path to the Playwright package when it cannot be resolved automatically |
| `--json` | Print the full `report.json` to the terminal |

### `tasks.py` — multi-task splitting, prefetch & summary

```bash
# Register sub-tasks as "title=nodeId[@targetDir][^dependencyTaskId]"; use MISSING when the design is absent
python3 "$SKILL/scripts/tasks.py" set --url "https://www.figma.com/design/<fileKey>/<name>" \
  "Shared nav shell=96:21500@src/layouts,src/router" \
  "Appointment home=96:21556@src/pages/appointment^T1" \
  "Cancel modal=96:21800@src/pages/appointment/CancelModal.tsx^T2" \
  "Order center=96:22100@src/pages/orders^T1" \
  "Error empty state=MISSING"

# Batch-fetch design data and 2x reference images for all frames (same-file requests are merged; multi-threaded downloads)
python3 "$SKILL/scripts/tasks.py" prefetch --workers 4

# Append a task, or skip one after user confirmation
python3 "$SKILL/scripts/tasks.py" add "Filter drawer=96:21950@src/pages/appointment/FilterDrawer.tsx^T2"
python3 "$SKILL/scripts/tasks.py" skip T3 --reason "Confirmed for phase 2"

# Summarize measurement results, execution waves, currently parallelizable tasks, and whether code changed after measurement (read-only; exit code always 0)
python3 "$SKILL/scripts/tasks.py" summary
```

In the example above: T1 runs first; T2 and T4 both depend on T1 and their directories don't conflict, so they can run in parallel; T3 depends on T2 and runs last.

### `clean_markers.py` — remove node markers

```bash
python3 "$SKILL/scripts/clean_markers.py"                            # preview affected files and counts; no changes made
python3 "$SKILL/scripts/clean_markers.py" --apply                    # remove data-figma-node from source code
python3 "$SKILL/scripts/clean_markers.py" --apply --clean-artifacts  # also delete the .d2c/ directory
```

### `doctor.py` — environment check & dependency install

```bash
python3 "$SKILL/scripts/doctor.py"                          # check only (exit 0 when all ready, 1 when something is missing)
python3 "$SKILL/scripts/doctor.py" --install                # install missing dependencies (same as npm run setup)
python3 "$SKILL/scripts/doctor.py" --install --force-chromium
python3 "$SKILL/scripts/doctor.py" --json
python3 "$SKILL/scripts/doctor.py" --set-token            # save the Figma token in the system keychain (hidden input, needs an interactive terminal)
python3 "$SKILL/scripts/doctor.py" --clear-token          # remove the token saved in the keychain
```

### Built-in restoration rules (`references/`)

The AI assistant reads these documents at the corresponding steps:

| Document | Contents |
|---|---|
| [requirement-mapping.md](references/requirement-mapping.md) | How to map a PRD to a large Figma file, exclude old drafts, identify missing designs, and format the task split table |
| [reading-figma.md](references/reading-figma.md) | How to read `outline.txt` / `design.json`, FIXED/HUG/FILL sizing modes, rich-text segments, and image cropping |
| [component-selection.md](references/component-selection.md) | Component selection order for React / Vue 3, mapping Figma variants to component Props, theme override order |
| [layout-rules.md](references/layout-rules.md) | Frame width vs page container, fluid layout, common Flex item shrink/overflow pitfalls |
| [css-mapping.md](references/css-mapping.md) | Figma layer properties to CSS (inside/outside strokes, gradients, shadows, layered backgrounds, text truncation) |
| [design-fidelity.md](references/design-fidelity.md) | Completeness requirements, merge strategy for vector/decorative layers, rewriting non-Auto-Layout frames as fluid layouts |
| [icon-and-assets.md](references/icon-and-assets.md) | When to reuse icon libraries, original-file export & deduplication, no hand-drawn SVG paths |
| [interaction-and-state.md](references/interaction-and-state.md) | Standards for interactive components: semantic controls, in-component state, structured mock data, public Props |
| [repair-round.md](references/repair-round.md) | The 3 repair rounds, freezing page state before measurement, repair order, how to read `delta` and `diff.png` |

---

## Troubleshooting

| Error code / symptom | Cause | Fix |
|---|---|---|
| `FIGMA_TOKEN_MISSING` | No token in the environment variables or the system keychain | Run `python3 scripts/doctor.py --set-token` in your own terminal (no restart needed), or set `FIGMA_ACCESS_TOKEN` and **restart the assistant session** |
| `TOKEN_STORE_UNAVAILABLE` / `TOKEN_STORE_FAILED` | No usable system keychain on this machine, or saving was denied | Use an environment variable instead (Option B / C); allow access if macOS shows a keychain prompt |
| `TOKEN_INVALID` | The value pasted into `--set-token` does not look like a Figma personal access token | Copy the full `figd_...` token again and rerun |
| `FIGMA_FORBIDDEN` | Token expired, missing File content read permission, or the account can't access the file | Check token expiry and whether the Figma account can open the link in a browser |
| `FIGMA_TARGET_MISSING` / `FIGMA_NOT_FOUND` | Link has no `node-id`, or the node was deleted | With a whole-file link, run `figma_index.py` first to find the frame's `nodeId` |
| `FIGMA_RATE_LIMITED` | Figma API rate limit persists after automatic retries | Wait 1 minute and re-run; fetched data is cached in `.d2c/cache/` and won't be re-requested |
| `PILLOW_MISSING` / `PLAYWRIGHT_MISSING` / `BROWSER_LAUNCH_FAILED` | Missing Pillow, Playwright, or a browser | Run `npm run setup` in the skill directory; local Chrome is used automatically when available |
| `PAGE_UNREACHABLE` | Dev server not running, wrong port, or page requires login | Confirm the `--url` opens in a browser; for login-required pages see `--storage-state` |
| `SELECTOR_NOT_FOUND` / `SELECTOR_AMBIGUOUS` | No element with the root `data-figma-node`, or multiple matches | Give the root element a unique `data-figma-node="<rootId>"`, or use `--selector` |
| `ACTION_TARGET_NOT_FOUND` / `ACTION_TARGET_AMBIGUOUS` | The `--click` / `--hover` / `--fill` target is absent or matches multiple elements | Check interaction order and selector uniqueness |
| `STORAGE_STATE_NOT_FOUND` / `STORAGE_STATE_INVALID` | Login-state file missing or malformed | Re-run `npx playwright open <url> --save-storage=.d2c/auth.json` |
| `UNSAFE_PATH` / `PROTECTED_PATH` | Write path is outside the project or in a protected location | Use a normal directory inside the project |
| `INVALID_ASSET_NAMES` / `INVALID_ASSET_IDS` | `asset-names.json` is not a "node ID → file name" JSON map, or `--ids` includes nodes not in `graphics.json` | Fix the file or the node IDs and export again |
| `ENTRY_NOT_FOUND` | The page file passed to `check_components.py --entry` does not exist | Pass the path of the page entry's Vue / React source file |
| `QA_REFERENCE_TRANSPARENT` | Reference image has a transparent background; compared against white by default, which can cause false diffs on dark pages | Specify the page's actual background with `--ref-bg "#rrggbb"` |
| Page blocked by onboarding / consent / promo modals | Blocking modals appear on page load | Auto-close them with `--dismiss "<selector>"` |
| Metrics pass but verdict is `RESTORED_WITH_GAPS` with `design fonts not available` | Design fonts (e.g. `Inter`, `SF Pro Text`) are not installed; the browser fell back to other fonts | Add the corresponding web fonts to the project; if the font difference is acceptable, you may also deliver as-is |

---

## Data Safety & Boundaries

- **Token never stored as plaintext**: the token is read only from environment variables (`FIGMA_ACCESS_TOKEN` / `FIGMA_TOKEN`) or the system keychain; when saved to the keychain it is passed via stdin, never as a command-line argument. It is sent via the `X-Figma-Token` header and never written into URLs, caches, logs, or reports. The current token value and any `figd_*` appearing in output are replaced with `***`.
- **Writes are confined to the project**: every write is checked to stay within the target project root. No `..` escapes, no symlink writes outside the project (`UNSAFE_PATH`); no writes to `.git`, `node_modules`, `.env*`, or private-key/certificate files (`PROTECTED_PATH`).
- **No changes to project dependencies**: runtime dependencies install only inside the skill directory (`.venv`, `node_modules`) — `npm install` is never run in your project. When the AI assistant needs a new project dependency or a global style/theme change, it asks you first.
- **Network access scope**: only `figma_index.py`, `figma_fetch.py`, `export_assets.py`, and `tasks.py prefetch` talk to `api.figma.com` and its image hosts; `measure.py` only accesses the `--url` you specify.

## Known Limitations

- Interactive states that have a corresponding Figma frame (modals, drawers, tabs, hover, error states) can be triggered with `--click` / `--hover` / `--fill` and measured one by one. Interaction logic **without** a corresponding frame (e.g. closing a modal, pagination requests) is not pixel-compared — only control interactivity is checked, and page errors are recorded.
- Vue 2 is not supported.
- Font rendering differs across operating systems. When design fonts are not installed, text-related diffs are marked as unmeasured items.

---

## Development & Self-Testing

```bash
pip install -r requirements.txt
npm install && npx playwright install chromium
python3 -B -m unittest discover -s tests -v
```

Repository layout:

```text
d2c/
├── SKILL.md          # execution spec read by the AI assistant (entry point)
├── scripts/          # 8 CLI scripts + lib/ shared modules + capture.mjs (Playwright capture)
├── references/       # 9 restoration-rule documents, read per step
├── examples/         # offline example: coupon-card (correct / buggy implementation, design JSON, reference image)
└── tests/            # unit tests
```

## License

[MIT License](LICENSE) · [Third-party notices](THIRD_PARTY_NOTICES.md)

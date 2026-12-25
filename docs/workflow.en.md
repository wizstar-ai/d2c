[Back to README](../README.en.md) · [中文](workflow.md)

# From design to verification

## The 6-Step Workflow

After a task is kicked off, the AI assistant first lists an execution plan with its own task-list tool (e.g. Claude Code's `TodoWrite`, Codex CLI's `update_plan`). Multi-frame tasks expand into `T1 / T2 / ...` sub-tasks. It then proceeds per [SKILL.md](../SKILL.md):

| Step | What happens | Scripts / rules used |
|---|---|---|
| **1. Scope** | With a PRD, read the requirements first and check for ambiguity; ask you if anything is ambiguous, otherwise continue. A single frame goes on to step 2. For PRD + large files or very long frames: generate the frame catalog, produce the requirement ↔ node mapping & split table, then register tasks and batch-prefetch | `figma_index.py`, `tasks.py`, [requirement-mapping.md](../references/requirement-mapping.md) |
| **2. Read design & scan project** | Generate design data (outline, reference skeleton, palette, candidate business sections, 2x reference image); read-only detection of the project's framework, UI libraries, local components and their Props, CSS variables, and layout rules | `figma_fetch.py`, `detect_project.py` |
| **3. Pick components & export assets** | Split business components first, then list an L1→L4 selection table for every control; name unclear layers in `asset-names.json`, then export SVG / PNG (identical files are deduplicated) and generate `asset_manifest.txt` | `export_assets.py`, [component-selection.md](../references/component-selection.md), [icon-and-assets.md](../references/icon-and-assets.md) |
| **4. Write code** | Structure and hierarchy follow `skeleton.html`; adaptive layout follows project rules; deliver interactive components with `data-figma-node="<nodeId>"` on key elements | [layout-rules.md](../references/layout-rules.md), [css-mapping.md](../references/css-mapping.md), [interaction-and-state.md](../references/interaction-and-state.md) |
| **5. Browser measurement** | Check component split and reuse with `check_components.py` first; then screenshot at DPR 2, read computed styles, output verdict, ranked diff regions, property-level diffs, and `compare.png` | `check_components.py`, `measure.py` |
| **6. Repair & deliver** | Repair in the order "top displacement → size → color/weight/radius → icons", **at most 3 rounds**; multi-task summaries via `tasks.py summary`; the report adds requirement coverage (where each requirement is implemented and how it was verified) and assumptions made; clean up `data-figma-node` markers when needed | `measure.py`, `tasks.py`, `clean_markers.py`, [repair-round.md](../references/repair-round.md) |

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

## See It in Action

From a real-world project (a Christmas blind-box campaign page, the combined hover state): Figma design on the left, the browser implementation in the middle, and the diff heatmap on the right. This one scored **0.910 fidelity** with zero structural or graphics alerts — the gold template frame, expanded gift capsule, and photo-replace overlay are all aligned. The residual pixel diff comes from glitter-noise interpolation on the locked cards and font-rendering fallback (the design's custom fonts were not installed), both honestly recorded.

![Compare: Figma design | browser implementation | diff heatmap](showcase/t4-interactive-hover-final-compare.png)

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

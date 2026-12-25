[Back to README](../README.en.md) · [中文](cli.md)

# CLI reference

All scripts can be run directly in a terminal (from the target project's root; `$SKILL` is the skill's install directory).

| Script | Purpose |
|---|---|
| [`figma_index.py`](#figma-index) | Whole-file / large-frame catalog |
| [`figma_fetch.py`](#figma-fetch) | Read design data for a single node |
| [`detect_project.py`](#detect-project) | Detect project stack, components & tokens |
| [`export_assets.py`](#export-assets) | Export icons & images |
| [`check_components.py`](#check-components) | Component split & reuse check |
| [`measure.py`](#measure) | Browser screenshots & property-level verification |
| [`tasks.py`](#tasks) | Multi-task splitting, prefetch & summary |
| [`clean_markers.py`](#clean-markers) | Remove `data-figma-node` markers |
| [`doctor.py`](#doctor) | Environment check & dependency install |

<a id="figma-index"></a>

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

<a id="figma-fetch"></a>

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

<a id="detect-project"></a>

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

<a id="export-assets"></a>

### `export_assets.py` — export icons & images

```bash
python3 "$SKILL/scripts/export_assets.py" --design .d2c/<fileKey>_<nodeId> --out src/assets/figma
```

Options: `--ids 1:40,1:41` (export or re-export only specific nodes; other existing mappings are kept), `--no-fills` (skip bitmaps such as photos). After export, `asset_manifest.txt` is generated and local paths are written back into `skeleton.html`.

- **Asset names**: file names default to the suggested names in `graphics.json`. Layers with unclear meaning, or the same name used for different purposes, are marked `needsNameReview`; before exporting, write `asset-names.json` in the design directory, e.g. `{"152:10978": "icon-search", "152:11046": "gallery-main"}`.
- **Exit codes**: `0` complete; `1` is `PARTIAL` — resolve the `failed` and `nameReview` entries in the output, then re-export with `--ids`; `2` command error.

<a id="check-components"></a>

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

Handle them per [split review](../references/component-selection.md#拆分复核) and [reuse review](../references/component-selection.md#复用复核): switch to a project component where it fits, or state why the native element stays. Run `detect_project.py` first.

<a id="measure"></a>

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

<a id="tasks"></a>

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

<a id="clean-markers"></a>

### `clean_markers.py` — remove node markers

```bash
python3 "$SKILL/scripts/clean_markers.py"                            # preview affected files and counts; no changes made
python3 "$SKILL/scripts/clean_markers.py" --apply                    # remove data-figma-node from source code
python3 "$SKILL/scripts/clean_markers.py" --apply --clean-artifacts  # also delete the .d2c/ directory
```

<a id="doctor"></a>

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
| [requirement-mapping.md](../references/requirement-mapping.md) | How to map a PRD to a large Figma file, exclude old drafts, identify missing designs, and format the task split table |
| [reading-figma.md](../references/reading-figma.md) | How to read `outline.txt` / `design.json`, FIXED/HUG/FILL sizing modes, rich-text segments, and image cropping |
| [component-selection.md](../references/component-selection.md) | Component selection order for React / Vue 3, mapping Figma variants to component Props, theme override order |
| [layout-rules.md](../references/layout-rules.md) | Frame width vs page container, fluid layout, common Flex item shrink/overflow pitfalls |
| [css-mapping.md](../references/css-mapping.md) | Figma layer properties to CSS (inside/outside strokes, gradients, shadows, layered backgrounds, text truncation) |
| [design-fidelity.md](../references/design-fidelity.md) | Completeness requirements, merge strategy for vector/decorative layers, rewriting non-Auto-Layout frames as fluid layouts |
| [icon-and-assets.md](../references/icon-and-assets.md) | When to reuse icon libraries, original-file export & deduplication, no hand-drawn SVG paths |
| [interaction-and-state.md](../references/interaction-and-state.md) | Standards for interactive components: semantic controls, in-component state, structured mock data, public Props |
| [repair-round.md](../references/repair-round.md) | The 3 repair rounds, freezing page state before measurement, repair order, how to read `delta` and `diff.png` |

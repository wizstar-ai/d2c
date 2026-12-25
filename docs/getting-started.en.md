[Back to README](../README.en.md) · [中文](getting-started.md)

# Installation and usage examples

## Install the skill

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

## Offline demo

Open a terminal in the installed D2C directory. The commands below write reports to a temporary directory. Both pages use the same reference image. Scores can vary with fonts and browser versions.

```bash
SKILL="$PWD"
DEMO_DIR="$(mktemp -d)"
cd "$DEMO_DIR"

# 1. Generate design data from the offline JSON
python3 "$SKILL/scripts/figma_fetch.py" \
  --from-json "$SKILL/examples/coupon-card/figma-nodes.json" \
  --reference "$SKILL/examples/coupon-card/reference.png"

cat .d2c/EXAMPLEcoupon_1-1/outline.txt

# 2. Measure the correct implementation → expected: conclusion: RESTORED
python3 "$SKILL/scripts/measure.py" \
  --design .d2c/EXAMPLEcoupon_1-1 \
  --url "file://$SKILL/examples/coupon-card/correct.html"

# 3. Measure the buggy implementation → expected: conclusion: NOT_RESTORED, listing 5 property diffs and 1 missing icon
python3 "$SKILL/scripts/measure.py" \
  --design .d2c/EXAMPLEcoupon_1-1 \
  --url "file://$SKILL/examples/coupon-card/buggy.html"
```

## Configure Figma access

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

## Supported Stacks

| Dimension | Support |
|---|---|
| **Frontend frameworks** | React, Vue 3 (single-package projects, or `--package` for a monorepo sub-package) |
| **UI library detection** | Ant Design, Material UI, MUI Joy, Chakra UI, Arco Design, TDesign, Mantine, Radix Themes, Headless UI, shadcn/ui, Element Plus, Ant Design Vue, Naive UI, Vuetify, Vant, PrimeVue, Quasar; projects without a UI library are also supported |
| **Icon library detection** | Ant Design Icons, Material Icons, Element Plus Icons, Lucide, React Icons, Heroicons, Iconify, Tabler, Phosphor |
| **Styling approach detection** | Tailwind CSS, UnoCSS, CSS Modules, Sass, Less, styled-components, Emotion, vanilla-extract |
| **AI assistants** | Claude Code, Codex CLI, and any AI coding assistant that supports the `SKILL.md` convention and can run terminal commands |
| **Runtime** | Python 3.9+ (only depends on `Pillow`), Node.js 18+, Playwright Chromium or a locally installed Google Chrome |

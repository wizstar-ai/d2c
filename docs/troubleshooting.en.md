[Back to README](../README.en.md) · [中文](troubleshooting.md)

# Troubleshooting and limitations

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

## Data Safety & Boundaries

- **Token never stored as plaintext**: the token is read only from environment variables (`FIGMA_ACCESS_TOKEN` / `FIGMA_TOKEN`) or the system keychain; when saved to the keychain it is passed via stdin, never as a command-line argument. It is sent via the `X-Figma-Token` header and never written into URLs, caches, logs, or reports. The current token value and any `figd_*` appearing in output are replaced with `***`.
- **Writes are confined to the project**: every write is checked to stay within the target project root. No `..` escapes, no symlink writes outside the project (`UNSAFE_PATH`); no writes to `.git`, `node_modules`, `.env*`, or private-key/certificate files (`PROTECTED_PATH`).
- **No changes to project dependencies**: runtime dependencies install only inside the skill directory (`.venv`, `node_modules`) — `npm install` is never run in your project. When the AI assistant needs a new project dependency or a global style/theme change, it asks you first.
- **Network access scope**: only `figma_index.py`, `figma_fetch.py`, `export_assets.py`, and `tasks.py prefetch` talk to `api.figma.com` and its image hosts; `measure.py` only accesses the `--url` you specify.

## Known Limitations

- Interactive states that have a corresponding Figma frame (modals, drawers, tabs, hover, error states) can be triggered with `--click` / `--hover` / `--fill` and measured one by one. Interaction logic **without** a corresponding frame (e.g. closing a modal, pagination requests) is not pixel-compared — only control interactivity is checked, and page errors are recorded.
- Vue 2 is not supported.
- Font rendering differs across operating systems. When design fonts are not installed, text-related diffs are marked as unmeasured items.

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
├── scripts/          # 9 CLI scripts + lib/ shared modules + capture.mjs (Playwright capture)
├── references/       # 9 restoration-rule documents, read per step
├── examples/         # offline example: coupon-card (correct / buggy implementation, design JSON, reference image)
└── tests/            # unit tests
```

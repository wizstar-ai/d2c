# D2C · Design to Code

[![License: MIT](https://img.shields.io/badge/License-MIT-green.svg)](LICENSE)
![Python 3.9+](https://img.shields.io/badge/Python-3.9%2B-blue)
![Node.js 18+](https://img.shields.io/badge/Node.js-18%2B-339933)
![React | Vue 3](https://img.shields.io/badge/React%20%7C%20Vue%203-supported-61dafb)

**English** | [中文](README.md)

**D2C turns Figma designs into interactive pages in your existing codebase.** Your AI coding assistant reuses your components, checks the result against Figma in a browser, fixes discrepancies, and runs the checks again.

[Quick start](#quick-start) · [Try the live demo](https://d2c.baidu.com/#/?lang=en) · [Docs](#documentation)

[![Watch D2C wire up interactions, reuse a popover, and restore a missing glow in the browser](docs/showcase/demo-en.jpg)](https://d2c.baidu.com/#/?demo=video&lang=en)

[Watch the demo in English · 72 seconds](https://d2c.baidu.com/#/?demo=video&lang=en)

## Why D2C?

| Where you spend time | What D2C does |
| --- | --- |
| Sending screenshots back and forth to explain a mismatch | **Visual fidelity** · Compares the page with Figma, identifies the element and property, and retests the fix. |
| Wiring up controls that look right but do nothing | **Working interactions** · Maps requirements to UI states, implements filters, dialogs, and retries, then tests them in a browser. |
| Editing three copies of the same card | **Maintainable code** · Uses existing components and design tokens, then turns repeated cards into one shared component. |

## Quick start

### 1. Install

Send this to an AI coding assistant that supports `SKILL.md` and can run terminal commands.

```text
Download and install this skill from https://github.com/wizstar-ai/d2c.git
```

Requires Python 3.9+ and Node.js 18+. On first use, the assistant installs dependencies in the skill directory. [Manual installation](docs/getting-started.en.md#install-the-skill)

### 2. Try the coupon card without a Figma token

```text
Use the examples/coupon-card sample bundled with D2C.
In a temporary directory, measure correct.html and buggy.html
against the same reference. Show me both verdicts and the
visual diffs. Leave the code unchanged.
```

[Run the offline demo from the terminal](docs/getting-started.en.md#offline-demo)

### 3. Build a page in your project

[Configure a read-only Figma token](docs/getting-started.en.md#configure-figma-access) on your machine. Open your assistant at the root of a React or Vue 3 project. Here’s a prompt for an article list. Replace the placeholder with your frame link.

```text
Use D2C to build this page: <Figma frame URL>
Reuse the project’s components. Filter articles by category
and restore the full list when I select All.
Test both states in a browser, fix any discrepancies, and show me the diffs.
```

Working with several frames? Include the requirements document so the assistant can match each requirement to a frame and flag missing states. [More examples](docs/getting-started.en.md#usage-examples)

## What a verification report tells you

Here’s the browser check for `buggy.html` from the coupon example. Look just to the right of the blue button. The arrow in the design is missing from the implementation.

![Coupon card comparison. Left to right, the reference design, the browser screenshot, and the differences in red.](docs/showcase/coupon-card-diff.png)

| Check | Design | Browser |
| --- | --- | --- |
| Title font size | 20 px | 18 px |
| Button radius | 6 px | 4 px |
| Right arrow | Present | Missing |

Against the same reference, `correct.html` passed and `buggy.html` failed. The report flagged **five property differences and one missing icon**.

[See the hover state and visual diff from a real project](docs/workflow.en.md#see-it-in-action)

## How it works

![D2C reads the design and project, builds interactive components, and checks them in a browser. Discrepancies go back for up to three rounds of fixes and retesting.](docs/showcase/workflow-en.svg)

The assistant interprets requirements, writes code, and fixes discrepancies. [`measure.py`](scripts/measure.py) applies fixed thresholds to browser measurements. **The report flags anything it couldn’t verify** and lists any differences left after up to three rounds of fixes.

## Documentation

- [Installation and usage examples](docs/getting-started.en.md) · Supported stacks, Figma setup, and five common tasks
- [Workflow and verification](docs/workflow.en.md) · Component selection, fidelity metrics, and verdicts
- [CLI reference](docs/cli.en.md) · Script options and runnable commands
- [Troubleshooting and limitations](docs/troubleshooting.en.md) · Common errors, data handling, and development tests

## License

[MIT License](LICENSE) · [Third-party notices](THIRD_PARTY_NOTICES.md)

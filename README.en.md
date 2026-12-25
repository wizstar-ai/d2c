# D2C · Design to Code

[![License: MIT](https://img.shields.io/badge/License-MIT-green.svg)](LICENSE)
![Python 3.9+](https://img.shields.io/badge/Python-3.9%2B-blue)
![Node.js 18+](https://img.shields.io/badge/Node.js-18%2B-339933)
![React | Vue 3](https://img.shields.io/badge/React%20%7C%20Vue%203-supported-61dafb)

**English** | [中文](README.md)

**Turn Figma designs into working UI. Let your coding assistant check and fix its own work.**

D2C is an open-source skill that builds interactive pages with your existing components. It runs the page in a browser, checks it against Figma, and fixes discrepancies. You get the code, a visual comparison, and a report of what still needs attention.

[Quick start](#quick-start) · [How it works](#how-it-works) · [Live site](https://d2c.baidu.com/#/?lang=en) · [Docs](#documentation)

[![Watch D2C implement interactions, reuse a popover, and restore a missing glow](docs/showcase/demo-en.jpg)](https://d2c.baidu.com/#/?demo=video&lang=en)

[Watch the 72-second demo](https://d2c.baidu.com/#/?demo=video&lang=en) · A glow disappears behind a gift box. See how the assistant finds the layer blocking it.

## What you get in your codebase

Take an article list with category tabs and three cards. Here’s what to look for when reviewing the result.

- **Visual fidelity.** If the cards are too far apart, the report ties the browser measurements to specific Figma nodes and shows which dimensions or positions differ.
- **Working interactions.** Selecting a category filters the list. Selecting **All** brings back the three cards.
- **Maintainable code.** The cards share a component. You can hide all three summaries in one place without touching the filter logic.

## Quick start

Use an AI coding assistant that supports `SKILL.md` and can run terminal commands. You’ll need Python 3.9+ and Node.js 18+.

**Install the skill.** Send this to your assistant. It installs dependencies in the skill directory on first use.

```text
Download and install this skill from https://github.com/wizstar-ai/d2c.git
```

**Try a design review without a Figma token.** The repository includes two versions of a coupon card. One has deliberate mistakes.

```text
Use D2C’s examples/coupon-card sample in a temporary directory.
Measure buggy.html and correct.html against the same reference.
Show both reports and visual diffs. Leave the code unchanged.
```

**Build from your own design.** [Configure read-only Figma access](docs/getting-started.en.md#configure-figma-access) locally. Open your assistant at the root of a React or Vue 3 project and adapt this prompt to your frame and interactions.

```text
Use D2C to build this article list: <Figma frame URL>
Reuse our components. Filter articles by category and show all
articles again when I select All. Test both actions in a browser,
fix visual discrepancies, and show me the verification report.
```

[Manual installation](docs/getting-started.en.md#install-the-skill) · [Offline commands](docs/getting-started.en.md#offline-demo) · [More examples](docs/getting-started.en.md#usage-examples)

## How it works

A **Figma node ID** connects a design layer to an element in your code and to its rendered counterpart in the browser. The assistant adds `data-figma-node` to key elements. The measurement script uses that attribute to find each element and read its actual size, position, and computed styles.

![Six steps from scoping the work and reading the project to choosing components, implementing the UI, measuring it in a browser, and fixing it. Fixes return to implementation and verification.](docs/showcase/workflow-en.svg)

### 01–02 · Match requirements to frames and inspect the project

With a single frame, the assistant can read the design directly. For a full Figma file and a product brief, the assistant maps each requirement to a frame, flags missing states or ambiguous versions, and identifies tasks that can run in parallel based on dependencies and target directories.

[`figma_fetch.py`](scripts/figma_fetch.py) reads layout constraints, text styles, and image crops. [`detect_project.py`](scripts/detect_project.py) finds the UI libraries, local components, props, and style tokens already in use.

### 03–04 · Reuse components and wire up interactions

Consider a custom dialog. The assistant checks whether an existing variant or a local style override will work. Even with a custom body, the dialog can keep the library’s focus management, backdrop, and close behavior. [See the four reuse levels](references/component-selection.md).

The assistant extracts shared components and deduplicates exported assets. Components handle local state such as tab selection and text input. Props and callbacks connect them to your application.

### 05–06 · Measure in a browser, fix, and retest

[`measure.py`](scripts/measure.py) can click, hover, or type before capturing a state and comparing it with the corresponding frame. The pixel diff shows **where** the page differs. The property report shows **by how much**. The assistant can make up to three rounds of fixes, checking the same state after each round.

The script applies fixed thresholds. If the visual checks pass but a missing font prevents full verification, the verdict is `RESTORED_WITH_GAPS`. [See all verdicts and thresholds](docs/workflow.en.md#verdicts--thresholds).

## The button is 8 px too low. What should change?

Here’s the built-in coupon card. Compare the design on the left with the browser screenshot in the middle. The diff on the right highlights the displaced button and missing arrow in red.

![Coupon card reference, browser screenshot, and pixel diff. The button sits too low and the arrow is missing.](docs/showcase/coupon-card-diff.png)

Two measurements point to the same cause. The description sits **4 px too low** and the button label sits **8 px too low**. The parent column uses a 16 px gap where the design calls for 12 px. The extra 4 px accumulates across two gaps.

We changed one line in a temporary copy of the sample and measured it again.

```diff
- gap: 16px;
+ gap: 12px;
```

| Version | Changed pixels | Property differences | Arrow |
| --- | ---: | ---: | --- |
| [Buggy sample](examples/coupon-card/buggy.html) | 15.0% | 5 | Missing |
| Gap fix only | 8.0% | 3 | Missing |
| [Correct sample](examples/coupon-card/correct.html) | 1.7% | 0 | Matched |

**One change fixed both offsets.** The middle version cleared the visual thresholds. The detailed report still flagged the title size, button color, corner radius, and missing arrow.

All three measurements used the same reference and browser environment. Font rendering and browser versions can affect the numbers.

## Documentation

- [Installation and usage](docs/getting-started.en.md) · Setup, supported stacks, and example prompts
- [Six-step workflow](docs/workflow.en.md) · Inputs, outputs, verdicts, and a real project comparison
- [CLI reference](docs/cli.en.md) · Design data, component checks, browser measurements, and batch tasks
- [Troubleshooting and limitations](docs/troubleshooting.en.md) · Common errors, data handling, and known limits

## License

[MIT License](LICENSE) · [Third-party notices](THIRD_PARTY_NOTICES.md)

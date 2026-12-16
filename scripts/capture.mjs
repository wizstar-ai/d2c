// Capture one or a batch of rendered elements in a single Chromium browser instance.
// Called by measure.py with a JSON options object (or {batch: [...]}) on stdin; prints a one-line JSON result.
import fs from 'node:fs';
import path from 'node:path';
import {createRequire} from 'node:module';
import {fileURLToPath} from 'node:url';

const input = JSON.parse(fs.readFileSync(0, 'utf8'));
const here = path.dirname(fileURLToPath(import.meta.url));

function loadPlaywright(opts) {
  const require = createRequire(import.meta.url);
  const candidates = [opts.playwrightModule, process.env.DESIGN_RESTORE_PLAYWRIGHT].filter(Boolean);
  for (const candidate of candidates) {
    try { return require(candidate); } catch {}
  }
  const searchPaths = [opts.projectRoot, path.resolve(here, '..'), process.cwd()].filter(Boolean);
  for (const name of ['playwright', 'playwright-core', '@playwright/test']) {
    try { return require(require.resolve(name, {paths: searchPaths})); } catch {}
  }
  const error = new Error('Playwright is not installed');
  error.code = 'PLAYWRIGHT_MISSING';
  throw error;
}

const FREEZE_CSS = `*,*::before,*::after{animation-duration:0s!important;animation-delay:0s!important;
transition-duration:0s!important;transition-delay:0s!important;caret-color:transparent!important;}`;

function out(result) {
  process.stdout.write(JSON.stringify(result) + '\n');
}

function classifyError(error) {
  return {
    status: 'ERROR',
    code: error.code || (/Executable|launch/i.test(String(error)) ? 'BROWSER_LAUNCH_FAILED' :
      /ERR_CONNECTION|net::/i.test(String(error)) ? 'PAGE_UNREACHABLE' : 'CAPTURE_FAILED'),
    message: String(error.message || error).split('\n')[0].slice(0, 400),
  };
}

async function captureOne(browser, options) {
  const ctxOpts = {viewport: options.viewport, deviceScaleFactor: options.dpr};
  if (options.storageState) ctxOpts.storageState = options.storageState;
  const context = await browser.newContext(ctxOpts);
  try {
    const extraHeaders = options.extraHTTPHeaders && Object.keys(options.extraHTTPHeaders).length
      ? options.extraHTTPHeaders : null;
    if (extraHeaders && /^https?:/i.test(options.url || '')) {
      const targetOrigin = new URL(options.url).origin;
      await context.route(u => u.origin === targetOrigin, async route => {
        try {
          await route.continue({headers: {...route.request().headers(), ...extraHeaders}});
        } catch {
          // Ignore teardown races when context closes mid-flight.
        }
      });
    }
    const page = await context.newPage();
    page.setDefaultTimeout(options.timeoutMs || 30000);
    const consoleErrors = [], pageErrors = [], failedRequests = [];
    page.on('console', m => { if (m.type() === 'error') consoleErrors.push(m.text().slice(0, 300)); });
    page.on('pageerror', e => pageErrors.push(String(e.message).slice(0, 300)));
    page.on('requestfailed', r => failedRequests.push({url: r.url().slice(0, 200), type: r.resourceType()}));
    page.on('response', r => { if (r.status() >= 400) failedRequests.push({url: r.url().slice(0, 200), type: r.request().resourceType(), status: r.status()}); });

    try {
      await page.goto(options.url, {waitUntil: 'networkidle', timeout: options.timeoutMs || 30000});
    } catch (error) {
      if (!/Timeout/i.test(String(error))) throw error;
    }
    await page.evaluate(() => document.fonts && document.fonts.ready);
    const dismissed = [];
    for (const sel of (options.dismiss || [])) {
      if (!sel) continue;
      try {
        const loc = page.locator(sel).first();
        await loc.waitFor({state: 'visible', timeout: options.dismissTimeoutMs || 1200});
        await loc.click({timeout: options.dismissTimeoutMs || 1200});
        dismissed.push(sel);
        await page.evaluate(() => new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r))));
      } catch {
        // Non-fatal: onboarding/promo modal not present or already dismissed.
      }
    }
    for (const [idx, act] of (options.actions || []).entries()) {
      const loc = page.locator(act.selector);
      if ((await loc.count()) === 0) {
        try {
          await loc.waitFor({state: 'visible', timeout: options.actionTimeoutMs || 8000});
        } catch {
          const err = new Error(`action #${idx + 1} (${act.type}) target not found or not visible: ${act.selector}`);
          err.code = 'ACTION_TARGET_NOT_FOUND';
          throw err;
        }
      }
      const n = await loc.count();
      if (n > 1) {
        const err = new Error(`action #${idx + 1} (${act.type}) matched ${n} elements, expected 1: ${act.selector}`);
        err.code = 'ACTION_TARGET_AMBIGUOUS';
        throw err;
      }
      if (act.type === 'click') await loc.click();
      else if (act.type === 'hover') await loc.hover();
      else if (act.type === 'fill') await loc.fill(act.value ?? '');
      await page.evaluate(() => new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r))));
    }
    if (options.waitFor) await page.waitForSelector(options.waitFor, {state: 'visible'});
    if (options.waitMs) await page.waitForTimeout(options.waitMs);
    await page.addStyleTag({content: FREEZE_CSS});

    const locator = page.locator(options.selector);
    const count = await locator.count();
    if (count !== 1) {
      return {status: 'SELECTOR', count, selector: options.selector, consoleErrors, pageErrors, failedRequests};
    }
    await locator.scrollIntoViewIfNeeded();
    await page.evaluate(() => new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r))));
    if (options.fullPageScreenshot) {
      await page.screenshot({path: options.fullPageScreenshot, animations: 'disabled', scale: 'css', caret: 'hide'});
    }
    if (options.screenshot) {
      await locator.screenshot({path: options.screenshot, animations: 'disabled', scale: 'device', caret: 'hide'});
    }

    const observed = await locator.evaluate((root, limit) => {
      const origin = root.getBoundingClientRect(), list = [];
      const label = el => {
        const parts = [];
        for (let n = el; n && n !== root.parentElement && parts.length < 4; n = n.parentElement) {
          const cls = [...n.classList].slice(0, 2).join('.');
          parts.unshift(n.tagName.toLowerCase() + (cls ? '.' + cls : ''));
        }
        return parts.join(' > ');
      };
      let renderedImageCount = 0;
      for (const el of [root, ...root.querySelectorAll('*')]) {
        const s = getComputedStyle(el), b = el.getBoundingClientRect();
        if (b.width <= 0 || b.height <= 0 || s.visibility !== 'visible' || s.display === 'none') continue;
        if ((el.tagName === 'IMG' && el.getAttribute('src') && el.complete && el.naturalWidth > 0)
            || (s.backgroundImage && s.backgroundImage.includes('url('))) {
          renderedImageCount += 1;
        }
        if (list.length >= limit) continue;
        const field = ['INPUT', 'TEXTAREA'].includes(el.tagName);
        const texts = field ? [] : [...el.childNodes].filter(n => n.nodeType === 3 && n.textContent.trim());
        const own = (field ? el.value : texts.map(n => n.textContent).join('')).replace(/\s+/g, '');
        const full = (field ? el.value : (el.textContent || '')).replace(/\s+/g, '').slice(0, 320);
        let textBounds = null;
        if (texts.length) {
          const range = document.createRange();
          range.setStartBefore(texts[0]); range.setEndAfter(texts[texts.length - 1]);
          const r = range.getBoundingClientRect();
          if (r.width > 0) textBounds = {x: r.x - origin.x, y: r.y - origin.y, width: r.width, height: r.height};
        }
        const sides = ['Top', 'Right', 'Bottom', 'Left'];
        const clipped = (s.overflowX === 'hidden' || s.overflowX === 'clip') && el.scrollWidth > el.clientWidth + 2;
        const roleAttr = (el.getAttribute('role') || '').trim().toLowerCase() || null;
        const interactive = ['BUTTON', 'INPUT', 'TEXTAREA', 'SELECT', 'SUMMARY', 'LABEL'].includes(el.tagName)
          || (el.tagName === 'A' && el.hasAttribute('href'))
          || Boolean(el.isContentEditable)
          || ['button', 'tab', 'link', 'menuitem', 'option', 'combobox', 'textbox', 'searchbox', 'switch', 'checkbox', 'radio'].includes(roleAttr)
          || (el.hasAttribute('tabindex') && el.tabIndex >= 0);
        const textEditable = ['INPUT', 'TEXTAREA'].includes(el.tagName)
          || Boolean(el.isContentEditable)
          || ['textbox', 'searchbox', 'combobox'].includes(roleAttr);
        const placeholder = field ? (el.getAttribute('placeholder') || '').replace(/\s+/g, '').slice(0, 160) : '';
        list.push({
          path: label(el),
          tag: el.tagName.toLowerCase(),
          ...(roleAttr ? {role: roleAttr} : {}),
          cursor: s.cursor || null,
          interactive,
          ...(textEditable ? {textEditable: true} : {}),
          ...(placeholder ? {placeholder} : {}),
          nodeId: el.getAttribute('data-figma-node') || el.getAttribute('data-figma-node-id'),
          text: own || null,
          ...(full && full !== own ? {fullText: full} : {}),
          bounds: {x: b.x - origin.x, y: b.y - origin.y, width: b.width, height: b.height},
          viewportBounds: {x: b.x, y: b.y, width: b.width, height: b.height},
          clipped,
          ...(textBounds ? {textBounds} : {}),
          style: {
            fontFamily: s.fontFamily, fontSize: s.fontSize, fontWeight: s.fontWeight, lineHeight: s.lineHeight,
            color: s.color, backgroundColor: s.backgroundColor,
            backgroundImage: s.backgroundImage && s.backgroundImage !== 'none' ? s.backgroundImage.slice(0, 320) : null,
            borderWidth: s.borderTopWidth,
            borderStyle: s.borderTopStyle, borderColor: s.borderTopColor,
            borderWidths: sides.map(d => s['border' + d + 'Width']), borderStyles: sides.map(d => s['border' + d + 'Style']),
            borderRadius: s.borderTopLeftRadius, boxShadow: s.boxShadow, opacity: s.opacity,
            overflowX: s.overflowX, overflowY: s.overflowY,
          },
        });
      }
      const parseRgb = str => {
        const m = /^rgba?\(([^)]+)\)$/.exec((str || '').trim());
        if (!m) return null;
        const p = m[1].split(/[\s,/]+/).filter(Boolean).map(Number);
        if (p.length < 3 || p.some(Number.isNaN)) return null;
        return [p[0], p[1], p[2], p.length > 3 ? p[3] : 1];
      };
      const compositeAncestors = startEl => {
        const layers = [];
        for (let n = startEl; n; n = n.parentElement) {
          const rgba = parseRgb(getComputedStyle(n).backgroundColor);
          if (rgba && rgba[3] > 0) {
            layers.push(rgba);
            if (rgba[3] >= 0.999) break;
          }
        }
        if (!layers.length) return 'rgba(0, 0, 0, 0)';
        let r = 255, g = 255, b = 255, a = 0;
        for (let i = layers.length - 1; i >= 0; i--) {
          const [sr, sg, sb, sa] = layers[i];
          if (a === 0) {
            r = sr; g = sg; b = sb; a = sa;
          } else {
            const outA = sa + a * (1 - sa);
            if (outA > 0) {
              r = (sr * sa + r * a * (1 - sa)) / outA;
              g = (sg * sa + g * a * (1 - sa)) / outA;
              b = (sb * sa + b * a * (1 - sa)) / outA;
              a = outA;
            }
          }
        }
        return `rgba(${Math.round(r)}, ${Math.round(g)}, ${Math.round(b)}, ${Math.round(a * 1000) / 1000})`;
      };
      const background = compositeAncestors(root);
      const backdropBackground = compositeAncestors(root.parentElement);
      let hostContext = null;
      const hostParent = root.parentElement;
      if (hostParent && hostParent !== document.documentElement) {
        const hps = getComputedStyle(hostParent);
        const padL = parseFloat(hps.paddingLeft || '0') || 0;
        const padR = parseFloat(hps.paddingRight || '0') || 0;
        const parentContentWidth = Math.max(0, hostParent.clientWidth - padL - padR);
        let maxSiblingWidth = 0;
        let maxSiblingSelector = null;
        for (const sib of hostParent.children) {
          if (sib === root || ['SCRIPT', 'STYLE', 'LINK', 'TEMPLATE'].includes(sib.tagName)) continue;
          const ss = getComputedStyle(sib);
          if (ss.display === 'none' || ss.visibility !== 'visible') continue;
          if (ss.position === 'fixed' || ss.position === 'absolute') continue;
          const sb = sib.getBoundingClientRect();
          if (sb.height >= 16 && sb.width > maxSiblingWidth) {
            maxSiblingWidth = sb.width;
            const cls = [...sib.classList].slice(0, 2).join('.');
            maxSiblingSelector = sib.tagName.toLowerCase() + (cls ? '.' + cls : '');
          }
        }
        hostContext = {
          parentContentWidth: Math.round(parentContentWidth * 10) / 10,
          maxSiblingWidth: Math.round(maxSiblingWidth * 10) / 10,
          maxSiblingSelector,
        };
      }
      const panelOverflows = [];
      const seenOverflowChild = new Set();
      const overhangClipped = [];
      for (const el of root.querySelectorAll('*')) {
        const s = getComputedStyle(el);
        if (s.display === 'none' || s.visibility !== 'visible') continue;
        const b = el.getBoundingClientRect();
        if (b.width <= 0 || b.height <= 0) continue;
        const overhangsRoot = b.top < origin.top - 2 || b.left < origin.left - 2
          || b.right > origin.right + 2 || b.bottom > origin.bottom + 2;
        if (!overhangsRoot) continue;
        for (let anc = el.parentElement; anc && anc !== document.documentElement; anc = anc.parentElement) {
          const as = getComputedStyle(anc);
          const clips = ['hidden', 'clip'].includes(as.overflowX) || ['hidden', 'clip'].includes(as.overflowY);
          if (!clips) continue;
          const ab = anc.getBoundingClientRect();
          const cutTop = Math.max(0, ab.top - b.top);
          const cutLeft = Math.max(0, ab.left - b.left);
          const cutRight = Math.max(0, b.right - ab.right);
          const cutBottom = Math.max(0, b.bottom - ab.bottom);
          if (Math.max(cutTop, cutLeft, cutRight, cutBottom) > 2) {
            overhangClipped.push({
              nodeId: el.getAttribute('data-figma-node') || el.getAttribute('data-figma-node-id') || null,
              path: label(el),
              clippedBy: label(anc),
              cutPx: Math.round(Math.max(cutTop, cutLeft, cutRight, cutBottom) * 10) / 10,
            });
            break;
          }
        }
      }
      const hasPaintedBox = s => (
        (s.backgroundColor && s.backgroundColor !== 'rgba(0, 0, 0, 0)' && s.backgroundColor !== 'transparent')
        || (s.backgroundImage && s.backgroundImage !== 'none')
        || ((parseFloat(s.borderRightWidth || '0') > 0) && s.borderRightStyle !== 'none')
      );
      for (const panel of [root, ...root.querySelectorAll('*')]) {
        const ps = getComputedStyle(panel), pb = panel.getBoundingClientRect();
        if (pb.width < 120 || pb.height < 60 || ps.display === 'none' || ps.visibility !== 'visible') continue;
        if (['auto', 'scroll', 'hidden', 'clip'].includes(ps.overflowX)) continue;
        if (!hasPaintedBox(ps)) continue;
        for (const ch of panel.querySelectorAll('*')) {
          if (seenOverflowChild.has(ch)) continue;
          const cs = getComputedStyle(ch), cb = ch.getBoundingClientRect();
          if (cb.width <= 0 || cb.height <= 0 || cs.display === 'none' || cs.visibility !== 'visible') continue;
          let outOfFlowOrClipped = false;
          for (let cur = ch; cur && cur !== panel; cur = cur.parentElement) {
            const curS = cur === ch ? cs : getComputedStyle(cur);
            if (curS.position === 'absolute' || curS.position === 'fixed') { outOfFlowOrClipped = true; break; }
            if (cur !== ch && ['auto', 'scroll', 'hidden', 'clip'].includes(curS.overflowX)) { outOfFlowOrClipped = true; break; }
          }
          if (outOfFlowOrClipped) continue;
          const overRight = Math.round((cb.right - pb.right) * 10) / 10;
          const overLeft = Math.round((pb.left - cb.left) * 10) / 10;
          if (overRight > 4 || overLeft > 4) {
            seenOverflowChild.add(ch);
            panelOverflows.push({
              panelNodeId: panel.getAttribute('data-figma-node') || panel.getAttribute('data-figma-node-id') || null,
              panelPath: label(panel),
              childNodeId: ch.getAttribute('data-figma-node') || ch.getAttribute('data-figma-node-id') || null,
              childPath: label(ch),
              overflowRightPx: Math.max(0, overRight),
              overflowLeftPx: Math.max(0, overLeft),
            });
            if (panelOverflows.length >= 12) break;
          }
        }
        if (panelOverflows.length >= 12) break;
      }
      return {
        descendants: list, renderedImageCount, background, backdropBackground,
        box: {x: origin.x, y: origin.y, width: origin.width, height: origin.height},
        hostContext, panelOverflows,
        overhangClipped: overhangClipped.slice(0, 8),
      };
    }, options.limit || 1500);

    const fonts = await page.evaluate(() => [...document.fonts].map(f => ({family: f.family, status: f.status})));
    const fontAvailability = (options.designFonts && options.designFonts.length) ? await page.evaluate(families => {
      const ctx = document.createElement('canvas').getContext('2d');
      const sample = 'mmmmmmmmmlliWW@#0123456789中文字体';
      const width = font => { ctx.font = font; return ctx.measureText(sample).width; };
      const result = {};
      for (const family of families) {
        result[family] = ['monospace', 'serif', 'sans-serif'].some(base =>
          width(`40px "${family}", ${base}`) !== width(`40px ${base}`));
      }
      return result;
    }, options.designFonts) : {};

    return {
      status: 'OK', url: page.url(), ...observed, dismissed,
      fonts, fontAvailability, consoleErrors, pageErrors, failedRequests,
    };
  } catch (err) {
    return classifyError(err);
  } finally {
    await context.close();
  }
}

let browser;
try {
  const isBatch = Array.isArray(input.batch);
  const firstOpts = isBatch ? {...input, ...(input.batch[0] || {})} : input;
  const playwright = loadPlaywright(firstOpts);
  const launch = {headless: true};
  if (firstOpts.channel) launch.channel = firstOpts.channel;
  if (firstOpts.executablePath) launch.executablePath = firstOpts.executablePath;
  try {
    browser = await playwright.chromium.launch(launch);
  } catch (launchErr) {
    if (!firstOpts.channel && !firstOpts.executablePath && /Executable|doesn't exist|install/i.test(String(launchErr))) {
      try {
        browser = await playwright.chromium.launch({...launch, channel: 'chrome'});
      } catch {
        throw launchErr;
      }
    } else {
      throw launchErr;
    }
  }

  if (isBatch) {
    const shared = {...input};
    delete shared.batch;
    const results = [];
    for (const job of input.batch) {
      results.push(await captureOne(browser, {...shared, ...job}));
    }
    out({status: 'BATCH', browserLaunches: 1, results});
  } else {
    out(await captureOne(browser, input));
  }
} catch (error) {
  out(classifyError(error));
} finally {
  if (browser) await browser.close();
}

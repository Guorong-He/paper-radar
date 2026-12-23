#!/usr/bin/env node
'use strict';

// Inspect the generated edition without a server, a signed-in profile or a
// live network. The synthetic origin reproduces the path used on Pages.
const fs = require('node:fs');
const path = require('node:path');
const { createHash } = require('node:crypto');
const { homedir } = require('node:os');
const targetCount = require("./config/profile.json").selection.target_count;
const [issue, input, out] = process.argv.slice(2);
const report = { issue_date: issue, ok: false, checked_at: new Date().toISOString(), viewports: [] };
const origin = 'https://paper-radar.invalid';
const chrome = process.env.CHROME_BIN || '/usr/bin/google-chrome';

// Run inside the page. Return structural diagnostics only, never paper text.
function inspectGeometry() {
  const problems = new Set();
  const describe = el => el.className || el.id || el.tagName;
  const list = selector => Array.from(document.querySelectorAll(selector));
  const overlap = (a, b) => Math.min(a.right, b.right) - Math.max(a.left, b.left) > 1 &&
    Math.min(a.bottom, b.bottom) - Math.max(a.top, b.top) > 1;
  const width = document.documentElement.clientWidth;
  if (document.documentElement.scrollWidth > width + 1) problems.add('document-overflow');
  for (const el of list('main, main *')) {
    if (el.closest('.details:not(.open)')) continue;
    const rect = el.getBoundingClientRect();
    const css = getComputedStyle(el);
    if (el.tagName === 'BR' || css.display === 'inline') continue;
    if (!rect.width || !rect.height || css.visibility !== 'visible' || css.opacity === '0') {
      problems.add('hidden: ' + describe(el));
      continue;
    }
    if (rect.left < -1 || rect.right > width + 1 || el.scrollWidth > el.clientWidth + 1)
      problems.add('horizontal-overflow: ' + describe(el));
    if (css.overflowY !== 'visible' && el.scrollHeight > el.clientHeight + 1)
      problems.add('vertical-clipping: ' + describe(el));
    if (el.matches('.masthead, .layout, .issue-stats, .issue-links, .card, .grid, .actions, ' +
                   '.paper-main, .filters, .tags, .editorial-panel, .panel-tags, .detail-layout, ' +
                   '.analysis-panel, .figure-label')) {
      const boxes = Array.from(el.children, child => child.getBoundingClientRect());
      if (boxes.some((box, i) => boxes.slice(i + 1).some(other => overlap(box, other))))
        problems.add('overlap: ' + describe(el));
    }
  }
  // A fixed overlay can obscure a valid box without changing its dimensions.
  for (const el of list('#archive-link, .actions > *, button.filter, .score, .panel-quote, .lede, .open img')) {
    el.scrollIntoView({block: 'center', inline: 'nearest', behavior: 'instant'});
    const box = el.getBoundingClientRect();
    if (!el.contains(document.elementFromPoint(box.x + box.width / 2, box.y + box.height / 2)))
      problems.add('occluded: ' + describe(el));
  }
  window.scrollTo(0, 0);
  return Array.from(problems);
}

async function inspect(browser, html, base, url, name, width, height) {
  const row = { width, height, errors: [], screenshots: [] };
  report.viewports.push(row);
  const ctx = await browser.newContext({ viewport: { width, height }, offline: true,
    serviceWorkers: 'block', isMobile: width === 390, deviceScaleFactor: 1 });
  try {
    const page = await ctx.newPage();
    page.setDefaultTimeout(5000);
    page.on('pageerror', () => row.errors.push('render-script-error'));
    // Allow only our HTML and its immediate figures/ files. Fail closed on
    // remote URLs, traversal and symlinks outside that directory.
    await ctx.route('**/*', async route => {
      const req = route.request();
      if (req.url() === url && req.resourceType() === 'document')
        return route.fulfill({contentType: 'text/html; charset=utf-8', body: html});
      const asset = new URL(req.url());
      const prefix = new URL('figures/', url).pathname;
      if (asset.origin === origin && req.resourceType() === 'image' && asset.pathname.startsWith(prefix)) {
        const file = asset.pathname.slice(prefix.length);
        if (/^[a-zA-Z0-9_.-]+\.(?:png|jpe?g|webp)$/i.test(file)) {
          const local = path.join(base, 'figures', file);
          if (fs.existsSync(local) && fs.realpathSync(local) === local)
            return route.fulfill({path: local});
        }
      }
      row.errors.push('blocked-or-missing-resource: ' + req.resourceType());
      return route.abort();
    });
    await page.goto(url, {waitUntil: 'load', timeout: 15000});
    await page.evaluate(() => document.fonts.ready);
    const initial = await page.evaluate(async date => {
      const all = selector => Array.from(document.querySelectorAll(selector));
      const cards = all('#paper-grid > article.card');
      const images = all('.card .key-figure img');
      const decoded = await Promise.all(images.map(img => img.decode()
        .then(() => img.naturalWidth > 0 && img.naturalHeight > 0, () => false)));
      const link = document.querySelector('#archive-link');
      const ranks = cards.map(card => card.querySelector('.rank')?.textContent);
      const filters = all('#filters button.filter').filter(btn => btn.dataset.tag !== 'all');
      const expected = filters.map(btn => cards.filter(card =>
        Array.from(card.querySelectorAll('.tag:not(.source)')).some(tag =>
          tag.textContent.trim() === btn.textContent.trim())).map(card => card.querySelector('.rank')?.textContent));
      const which = expected.findIndex(group => group.length > 0 && group.length < cards.length);
      const index = which >= 0 ? which : 0;
      return {
        date_ok: document.title.endsWith(date) &&
          document.querySelector('.issue-meta')?.textContent.includes('Issue ' + date + ' '),
        archive_ok: !!link && link.textContent.trim() === '历史推荐' &&
          link.href === new URL('/issues/index.html', location.href).href,
        structure_ok: ['.masthead h1', '.lede', '.issue-stats', '.editorial-panel .panel-quote',
          '.panel-note', '.panel-tags', '#filters button.active[data-tag="all"]'].every(s => document.querySelector(s)) &&
          cards.every(card => ['.rank', '.score', '.tags', '.insight', '.actions .toggle', '.actions a.link[href]',
            '.details .key-figure img', '.details .analysis-panel .detail-block'].every(s => card.querySelector(s))),
        cards: cards.length, ranks_ok: ranks.every((r, i) => Number(r) === i + 1),
        images: images.length, decoded_images: decoded.filter(Boolean).length,
        unique_images: new Set(images.map(img => img.currentSrc)).size,
        filter_index: index, expected_group: expected[index] || [],
        scroll_width: document.documentElement.scrollWidth, viewport_width: innerWidth,
      };
    }, issue);
    Object.assign(row, initial);
    for (const field of ['date_ok', 'archive_ok', 'structure_ok', 'ranks_ok'])
      if (!row[field]) row.errors.push(field);
    for (const field of ['cards', 'images', 'decoded_images', 'unique_images'])
      if (row[field] !== targetCount) row.errors.push(field);
    if (row.viewport_width !== width) row.errors.push('viewport-width');
    row.errors.push(...await page.evaluate(inspectGeometry));
    const shot = async (file, fullPage) => {
      await page.screenshot({path: path.join(out, file), fullPage, animations: 'disabled', timeout: 15000});
      row.screenshots.push(file);
    };
    await shot(name + '.png', true);
    if (row.cards !== targetCount || !row.structure_ok) return;
    const cards = page.locator('#paper-grid > article.card');
    const first = cards.first();
    await first.locator('.toggle').click();
    row.expand_ok = await first.locator('.details.open img').isVisible() &&
      await first.locator('.details.open .detail-block').count() === 8;
    if (!row.expand_ok) row.errors.push('expand');
    row.errors.push(...await page.evaluate(inspectGeometry));
    await first.locator('.details').evaluate(el => el.scrollIntoView({block: 'start'}));
    await shot(name + '-expanded.png', false);
    await first.locator('.toggle').click();
    if (await first.locator('.details').isVisible()) row.errors.push('collapse');
    // Inspect the other cards too: an unusually long caption or an unbroken
    // technical term can overflow only after its own deep read is opened.
    row.expanded_cards = await cards.evaluateAll(nodes => {
      for (const card of nodes) card.querySelector('.toggle').click();
      return nodes.filter(card => card.querySelectorAll('.details.open .detail-block').length === 8 &&
        card.querySelector('.details.open img')?.getBoundingClientRect().width > 0).length;
    });
    if (row.expanded_cards !== targetCount) row.errors.push('expanded-cards');
    row.errors.push(...await page.evaluate(inspectGeometry));
    if (row.expected_group.length === 0) {
      row.errors.push('no-testable-filter');
      return;
    }
    await page.locator('#filters .filter:not([data-tag="all"])').nth(row.filter_index).click();
    const ranks = await cards.locator('.rank').allTextContents();
    row.filter_ok = JSON.stringify(ranks) === JSON.stringify(row.expected_group) &&
      await page.locator('#filters .filter.active:not([data-tag="all"])').count() === 1;
    await page.locator('#filters .filter[data-tag="all"]').click();
    if (!row.filter_ok || await cards.count() !== targetCount) row.errors.push('filter-or-reset');
  } catch (error) {
    row.errors.push(error.name + ': ' + error.message.split('\n')[0].slice(0, 180));
  } finally {
    row.errors = [...new Set(row.errors)];
    await ctx.close();
  }
}

async function main() {
  if (!/^\d{4}-\d{2}-\d{2}$/.test(issue) || !input || !out)
    throw Error('Usage: node scripts/weekly_layout_qa.cjs YYYY-MM-DD DIGEST_HTML QA_DIRECTORY');
  fs.mkdirSync(out, { recursive: true });
  const runtime = path.join(homedir(), '.cache/codex-runtimes/codex-primary-runtime/dependencies/node');
  const { chromium } = require('playwright-core');
  const file = fs.realpathSync(input);
  const html = fs.readFileSync(file);
  report.html_sha256 = createHash('sha256').update(html).digest('hex');
  const permanent = file.endsWith('/issues/' + issue + '/index.html');
  const url = origin + (permanent ? '/issues/' + issue + '/index.html' : '/latest/index.html');
  const browser = await chromium.launch({ executablePath: chrome, headless: true, chromiumSandbox: false,
    timeout: 20000, args: ['--disable-background-networking', '--disable-extensions', '--disable-sync',
      '--host-resolver-rules=MAP * ~NOTFOUND'] });
  try {
    await inspect(browser, html, path.dirname(file), url, 'desktop', 1440, 1000);
    await inspect(browser, html, path.dirname(file), url, 'mobile', 390, 844);
    report.ok = report.viewports.length === 2 && report.viewports.every(view => view.errors.length === 0);
  } finally {
    await browser.close();
  }
}

main().catch(error => {
  report.ok = false;
  report.error = error.name + ': ' + error.message.split('\n')[0].slice(0, 240);
}).finally(() => {
  const result = JSON.stringify(report, null, 2) + '\n';
  if (out && fs.existsSync(out)) fs.writeFileSync(path.join(out, 'layout-qa.json'), result);
  process.stdout.write(result);
  process.exitCode = report.ok ? 0 : 1;
});

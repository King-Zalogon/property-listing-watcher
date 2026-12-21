// Called by web-performance.py: local emulator only; no production credentials.
// Lighthouse (mobile, performance + accessibility) on each main page of the signed-in demo (Issue #386); the budget
// is 95/95 on every page, and a page under it names the audits that cost it the points.
import lighthouse from 'lighthouse';
import {launch} from 'chrome-launcher';
import puppeteer from 'puppeteer-core';
import {mkdirSync, writeFileSync} from 'node:fs';
const base = process.argv[2];
if (!base?.startsWith('http://127.0.0.1:')) throw Error('Only the local emulator is allowed');
const PAGES = {
  matches: '#/', listing: '#/listing/2', compare: '#/compare?ids=2,3,6', market: '#/market',
  all: '#/all', searches: '#/searches', sites: '#/sites',
};
const BUDGET = 95;
const chrome = await launch({chromePath: process.env.PW_CHROMIUM_EXECUTABLE,
  chromeFlags: ['--headless', '--no-sandbox', '--disable-dev-shm-usage']});
const failures = [];
try {
  const browser = await puppeteer.connect({browserURL: `http://127.0.0.1:${chrome.port}`});
  const page = await browser.newPage();
  await page.goto(base);
  await page.evaluate(async () => {
    const response = await fetch(window.PW_CONFIG.supabaseUrl + '/auth/v1/token?grant_type=password', {
      method: 'POST', headers: {'Content-Type':'application/json', apikey: window.PW_CONFIG.anonKey},
      body: JSON.stringify({email:'demo@example.com', password:'demo-pass'})});
    const data = await response.json();
    if (!response.ok) throw Error('Demo login failed');
    localStorage.setItem('pw-session', JSON.stringify({...data, email: data.user.email,
      expires_at: Date.now() + data.expires_in * 1000}));
    localStorage.setItem('pw.lang', 'es');
  });
  mkdirSync('.reports', {recursive:true});
  for (const [name, hash] of Object.entries(PAGES)) {
    const result = await lighthouse(base + hash, {port: chrome.port, output:'json', logLevel:'error',
      onlyCategories:['performance','accessibility'], disableStorageReset:true,
      blockedUrlPatterns:['https://*']});
    writeFileSync(`.reports/lighthouse-${name}.json`, result.report);
    if (name === 'matches') {
      writeFileSync('.reports/lighthouse.json', result.report);
      writeFileSync('.reports/lighthouse-trace.json', JSON.stringify(result.artifacts.Trace));
    }
    const lhr = result.lhr;
    const scores = Object.fromEntries(Object.entries(lhr.categories)
      .map(([key, value]) => [key, Math.round(value.score * 100)]));
    console.log(`Lighthouse (mobile, local demo) ${name}:`, JSON.stringify(scores));
    for (const [key, category] of Object.entries(lhr.categories)) {
      if (Math.round(category.score * 100) >= BUDGET) continue;
      const lost = category.auditRefs
        .filter((ref) => ref.weight > 0 && lhr.audits[ref.id].score !== null && lhr.audits[ref.id].score < 0.9)
        .map((ref) => `${ref.id} (${lhr.audits[ref.id].displayValue || lhr.audits[ref.id].score})`);
      failures.push(`${name} ${key} ${Math.round(category.score * 100)}: ${lost.join(', ') || 'see the report'}`);
    }
  }
  browser.disconnect();
} finally { await chrome.kill(); }
if (failures.length) throw Error(`Lighthouse budget requires ${BUDGET}/${BUDGET} on every page:\n  ${failures.join('\n  ')}`);

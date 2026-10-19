// Called by web-performance.py: local emulator only; no production credentials.
import lighthouse from 'lighthouse';
import {launch} from 'chrome-launcher';
import puppeteer from 'puppeteer-core';
import {mkdirSync, writeFileSync} from 'node:fs';
const url = process.argv[2];
if (!url?.startsWith('http://127.0.0.1:')) throw Error('Only the local emulator is allowed');
const chrome = await launch({chromePath: process.env.PW_CHROMIUM_EXECUTABLE,
  chromeFlags: ['--headless', '--no-sandbox', '--disable-dev-shm-usage']});
try {
  const browser = await puppeteer.connect({browserURL: `http://127.0.0.1:${chrome.port}`});
  const page = await browser.newPage();
  await page.goto(url);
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
  const result = await lighthouse(url, {port: chrome.port, output:'json', logLevel:'error',
    onlyCategories:['performance','accessibility'], disableStorageReset:true,
    blockedUrlPatterns:['https://*']});
  mkdirSync('.reports', {recursive:true});
  writeFileSync('.reports/lighthouse.json', result.report);
  writeFileSync('.reports/lighthouse-trace.json', JSON.stringify(result.artifacts.Trace));
  const scores = Object.fromEntries(Object.entries(result.lhr.categories).map(([key,value])=>[key,Math.round(value.score*100)]));
  console.log('Lighthouse (mobile, local demo Matches):', JSON.stringify(scores));
  if (scores.performance < 95 || scores.accessibility < 95) throw Error('Lighthouse budget requires 95/95');
  browser.disconnect();
} finally { await chrome.kill(); }

import {test} from 'node:test';
import assert from 'node:assert/strict';
import {num, dec} from '../../../web/ui.js';

test('formatters keep precision and follow language changes on the same page', (t) => {
  let lang = 'es';
  const previous = Object.getOwnPropertyDescriptor(globalThis, 'localStorage');
  Object.defineProperty(globalThis, 'localStorage', {configurable: true, value: {getItem: () => lang}});
  t.after(() => {
    if (previous) Object.defineProperty(globalThis, 'localStorage', previous);
    else delete globalThis.localStorage;
  });
  for (lang of ['es', 'en', 'es']) {
    const locale = lang === 'es' ? 'es-AR' : 'en-US';
    for (const [format, digits] of [[num, 0], [dec, 2]]) {
      const expected = new Intl.NumberFormat(locale, {maximumFractionDigits: digits});
      assert.equal(format(12345.678), expected.format(12345.678));
      assert.equal(format(null), '—');
    }
  }
});

// Budget all shipped assets, including the unmodified map vendor dependency.
import { readdirSync, readFileSync } from 'node:fs';
import { join } from 'node:path';
import { gzipSync } from 'node:zlib';
import assert from 'node:assert/strict';
function files(dir) {
  return readdirSync(dir, {withFileTypes: true}).flatMap(entry => entry.isDirectory()
    ? files(join(dir, entry.name)) : [join(dir, entry.name)]);
}
const assets = files('web').filter(path => /\.(js|css)$/.test(path) && !path.endsWith('/config.js'));
for (const [ext, limit] of [['js', 200_000], ['css', 50_000]]) {
  const bytes = assets.filter(path => path.endsWith('.' + ext))
    .reduce((total, path) => total + gzipSync(readFileSync(path)).length, 0);
  console.log(`${ext}: ${bytes} gzip bytes / ${limit}`);
  assert.ok(bytes <= limit, `${ext} exceeds the shipped gzip budget`);
}

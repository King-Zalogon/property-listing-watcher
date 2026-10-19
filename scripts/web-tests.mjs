// Expand files ourselves: shell globs and directory arguments differ on Windows.
import {readdirSync} from 'node:fs';
import {spawnSync} from 'node:child_process';
const files = readdirSync('watcher/tests/js').filter(name => name.endsWith('.test.mjs'))
  .sort().map(name => `watcher/tests/js/${name}`);
if (!files.length) throw Error('No viewer unit tests found');
const result = spawnSync(process.execPath, ['--test', ...files], {stdio:'inherit'});
if (result.error) throw result.error;
process.exit(result.status ?? 1);

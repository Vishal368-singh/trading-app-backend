import { readFile, writeFile } from 'node:fs/promises';
import { resolve } from 'node:path';

const envFile = resolve('.env');
let apiBaseUrl = 'http://localhost:8000/api/v1';
try {
  const content = await readFile(envFile, 'utf8');
  const line = content.split(/\r?\n/).find((value) => /^\s*API_BASE_URL\s*=/.test(value));
  if (line) apiBaseUrl = line.slice(line.indexOf('=') + 1).trim().replace(/^['"]|['"]$/g, '');
} catch {
  // The checked-in default keeps a fresh checkout runnable; deployments can provide .env.
}
if (!apiBaseUrl) throw new Error('API_BASE_URL cannot be empty.');

await writeFile(
  resolve('src/assets/runtime-config.json'),
  `${JSON.stringify({ apiBaseUrl: apiBaseUrl.replace(/\/$/, '') }, null, 2)}\n`,
);

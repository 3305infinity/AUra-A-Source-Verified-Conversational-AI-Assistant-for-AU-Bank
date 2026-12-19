/**
 * A static file server for the example pages, on the one port the demo
 * widget's origin allowlist contains.
 *
 * Node rather than `python scripts/widget_demo.py --serve` so the browser
 * suite has no dependency on which Python interpreter is on PATH. It serves
 * the same directory and nothing else: a path that escapes it is a 403, so a
 * test harness cannot be turned into a file-disclosure tool by a stray link.
 */
import { createServer } from 'node:http';
import { createReadStream } from 'node:fs';
import { stat } from 'node:fs/promises';
import { fileURLToPath } from 'node:url';
import path from 'node:path';

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const PORT = 4173;

const TYPES = {
  '.html': 'text/html; charset=utf-8',
  '.js': 'text/javascript; charset=utf-8',
  '.cjs': 'text/javascript; charset=utf-8',
  '.map': 'application/json; charset=utf-8',
  '.css': 'text/css; charset=utf-8',
};

const server = createServer(async (request, response) => {
  const url = new URL(request.url ?? '/', `http://localhost:${PORT}`);
  const relative = decodeURIComponent(url.pathname).replace(/^\/+/, '');
  // The pages load the bundle as `../dist/aura.js`, which the browser
  // resolves to `/dist/aura.js`. Everything else is relative to `examples/`.
  const target = relative.startsWith('dist/')
    ? path.resolve(ROOT, relative)
    : path.resolve(ROOT, 'examples', relative || 'demo.html');

  // Nothing above the package root is servable.
  if (!target.startsWith(ROOT + path.sep)) {
    response.writeHead(403).end('outside the served root');
    return;
  }

  try {
    const info = await stat(target);
    if (!info.isFile()) throw new Error('not a file');
    response.writeHead(200, {
      'content-type': TYPES[path.extname(target)] ?? 'application/octet-stream',
      'cache-control': 'no-store',
    });
    createReadStream(target).pipe(response);
  } catch {
    response.writeHead(404, { 'content-type': 'text/plain' }).end('not found');
  }
});

server.listen(PORT, '127.0.0.1', () => {
  process.stdout.write(`serving ${path.join(ROOT, 'examples')} on ${PORT}\n`);
});

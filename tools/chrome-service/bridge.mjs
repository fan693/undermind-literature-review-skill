// One local Chrome DevTools MCP process owns a persistent research profile.
// Its native transport to Chrome is a pipe. There is no TCP debugging listener.
import {spawn} from 'node:child_process';
import {createConnection, createServer} from 'node:net';
import {chmodSync, lstatSync, mkdirSync, realpathSync, readFileSync} from 'node:fs';
import {join} from 'node:path';
import {createInterface} from 'node:readline';
import {fileURLToPath} from 'node:url';

const home = fileURLToPath(new URL('.', import.meta.url));
const instance = (process.argv[2] === 'serve' ? process.argv[4] : process.argv[3]) ??
  'undermind-review-chrome';
if (!/^undermind-review-chrome(-[a-z][a-z0-9-]{0,23})?$/.test(instance)) {
  throw new Error('Invalid service name');
}
const runtime = join('/run/user', String(process.getuid()), instance);
const endpoint = join(runtime, 'mcp.sock');
process.umask(0o077);

function privateDir(path) {
  const st = lstatSync(path);
  if (!st.isDirectory() || st.uid !== process.getuid() || (st.mode & 0o077) ||
      realpathSync(path) !== path) {
    throw new Error('Expected a private directory owned by the current user');
  }
}

function connect() {
  privateDir(runtime);
  const st = lstatSync(endpoint);
  if (!st.isSocket() || st.uid !== process.getuid() || (st.mode & 0o077)) {
    throw new Error('Invalid service socket');
  }
  const socket = createConnection(endpoint);
  socket.on('error', () => process.exit(1));
  socket.on('close', () => process.exit());
  process.stdout.on('error', () => socket.destroy());
  process.stdin.pipe(socket).pipe(process.stdout);
}

function send(stream, msg) {
  if (stream.writable) stream.write(JSON.stringify(msg) + '\n');
}

// Opt-in only. This file contains a stable public entry URL, never credentials.
export function libraryURL(value) {
  if (typeof value !== 'string' || value.length > 2048 ||
      !/^https:\/\/(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}(?:\/[a-zA-Z0-9._~/-]*)?$/.test(value)) {
    throw new Error('Expected a public HTTPS library entry without query or fragment');
  }
  const url = new URL(value);
  if (url.href !== (value.includes('/', 8) ? value : value + '/')) {
    throw new Error('Use a canonical HTTPS library entry');
  }
  return url;
}

function loadLibrary() {
  const file = join(home, 'library.json');
  const st = lstatSync(file, {throwIfNoEntry:false});
  if (!st) return null;
  if (!st.isFile() || st.uid !== process.getuid() || (st.mode & 0o077) || st.size > 4096) {
    throw new Error('Expected a private, user-owned library configuration');
  }
  const data = JSON.parse(readFileSync(file, 'utf8'));
  if (!data || Object.keys(data).length !== 1) throw new Error('Invalid library configuration');
  return libraryURL(data.url);
}

const libraryTool = {
  name: 'locate_library_page',
  description: 'Locate the configured university library in the dedicated research Chrome. ' +
    'Call first for library searches. Reuse the returned pageId. Only a sole empty initial page ' +
    'can be navigated. Never opens another tab. Verify account access in the page.',
  inputSchema: {type: 'object', properties: {}, additionalProperties: false},
};

export function libraryLocator(entry, call) {
  let active;
  async function inspect(canNavigate) {
    const listing = await call('list_pages', {});
    const pages = listing?.structuredContent?.pages;
    if (!Array.isArray(pages) || pages.some(p => !Number.isSafeInteger(p?.id) ||
        typeof p.url !== 'string')) throw new Error('Invalid page list');
    const matches = pages.filter(p => {
      if (p.isolatedContext) return false;
      try {
        const url = new URL(p.url);
        return url.protocol === 'https:' && !url.username && !url.password && url.origin === entry.origin;
      } catch { return false; }
    });
    const homePages = matches.filter(p => p.url === entry.href);
    const match = matches.length === 1 ? matches[0] :
      matches.find(p => p.selected) ?? (homePages.length === 1 && homePages[0]);
    // A same-origin error page is not a library result. Do not expose its title or retry it.
    if (match && /^\s*(?:401 Unauthorized|403 Forbidden|429 Too Many Requests)\s*$/i.test(match.title)) {
      return {state:'access_denied'};
    }
    if (match) return {state:'located', pageId:match.id, origin:entry.origin};
    if (matches.length) return {state:'ambiguous'};
    const only = pages.length === 1 && pages[0];
    if (canNavigate && only && !only.isolatedContext && only.url === 'about:blank') {
      await call('navigate_page', {pageId:only.id, type:'url', url:entry.href, timeout:20000});
      return inspect(false);
    }
    return {state:'not_found'};
  }
  // Startup and concurrent callers share one attempt. Always re-check IDs after it.
  return () => {
    if (!active) active = inspect(true).finally(() => { active = undefined; });
    return active;
  };
}

function backendCall(backend, pending, nextId) {
  return (name, args) => new Promise((resolve, reject) => {
    const id = nextId();
    const timeout = setTimeout(() => {
      pending.delete(id);
      send(backend, {jsonrpc:'2.0', method:'notifications/cancelled', params:{requestId:id}});
      reject(new Error('Library startup timed out'));
    }, 30000);
    pending.set(id, response => {
      clearTimeout(timeout);
      if (response.error || !response.result || response.result.isError) {
        reject(new Error('Library browser unavailable'));
      } else resolve(response.result);
    });
    send(backend, {jsonrpc:'2.0', id, method:'tools/call', params:{name, arguments:args}});
  });
}

// Forward only the tools protocol. Each client gets its own handshake and IDs.
// Never share editor roots, authentication requests or client notifications.
export function route(backend, handshake, stream, pending, nextId, locate = null) {
  let initialized = false;
  const ids = new Map();
  function cancel(id) {
    const token = ids.get(id);
    if (token === undefined) return;
    ids.delete(id);
    if (typeof token === 'symbol') return;  // A shared locator may still have other callers.
    pending.delete(token);
    send(backend, {jsonrpc: '2.0', method: 'notifications/cancelled', params: {requestId: token}});
  }
  stream.on('error', () => stream.destroy());
  stream.on('close', () => { for (const id of ids.keys()) cancel(id); });
  const lines = createInterface({input: stream, crlfDelay: Infinity});
  lines.on('error', () => stream.destroy());
  lines.on('line', line => {
    let request;
    try { request = JSON.parse(line); } catch { return stream.destroy(); }
    if (request?.jsonrpc !== '2.0' || !request.method) return stream.destroy();
    const {method, id, params} = request;
    if (method === 'notifications/cancelled') return cancel(params?.requestId);
    if (id === undefined) return;
    const reply = fields => send(stream, {jsonrpc: '2.0', id, ...fields});
    const fail = (code, message) => reply({error: {code, message}});
    if (!['string', 'number'].includes(typeof id) || ids.has(id)) return stream.destroy();
    if (method === 'ping') return reply({result: {}});
    if (method === 'initialize' && !initialized) {
      initialized = true;
      const version = params?.protocolVersion;
      const supported = ['2024-11-05', '2025-03-26', '2025-06-18', '2025-11-25'];
      return reply({result: {...handshake, capabilities: {tools: {}},
        protocolVersion: supported.includes(version) ? version : handshake.protocolVersion}});
    }
    if (!initialized || !['tools/list', 'tools/call'].includes(method)) {
      return fail(-32601, 'Unsupported method');
    }
    if (ids.size >= 32) return fail(-32000, 'Too many pending requests');
    if (locate && method === 'tools/call' && params?.name === libraryTool.name) {
      const args = params.arguments;
      if (args !== undefined && (!args || typeof args !== 'object' || Array.isArray(args) ||
          Object.keys(args).length)) return fail(-32602, 'No arguments expected');
      const key = Symbol();
      ids.set(id, key);
      const finish = result => {
        if (ids.get(id) !== key) return;
        ids.delete(id);
        reply({result:{content:[{type:'text', text:JSON.stringify(result)}],
          ...(result.state === 'located' ? {} : {isError:true})}});
      };
      locate().then(finish, () => finish({state:'unavailable'}));
      return;
    }
    const token = nextId();
    ids.set(id, token);
    pending.set(token, response => {
      ids.delete(id);
      if (locate && method === 'tools/list' && !params?.cursor && response.result?.tools) {
        response.result.tools.push(libraryTool);
      }
      // Structured responses are needed only for the internal page matcher.
      if (locate && method === 'tools/call' && response.result) delete response.result.structuredContent;
      reply(response.error ? {error: response.error} : {result: response.result});
    });
    send(backend, {jsonrpc: '2.0', id: token, method, params});
  });
}

function serve() {
  privateDir(runtime);
  const profile = join(home, 'profile');
  const workspace = join(home, 'workspace');
  for (const dir of [profile, workspace]) {
    mkdirSync(dir, {recursive: true, mode: 0o700});
    privateDir(dir);
  }
  const entry = loadLibrary();
  const server = createServer();
  const pending = new Map();
  let counter = 0;
  const nextId = () => ++counter;
  let stopping = false;
  const mcp = spawn(process.execPath, [
    join(home, 'node_modules/.bin/chrome-devtools-mcp'),
    '--userDataDir=' + profile, '--filesystemRoot=' + workspace,
    '--executablePath=' + process.argv[3],
    '--ignoreDefaultChromeArg=--password-store=basic',
    '--ignoreDefaultChromeArg=--use-mock-keychain',
    ...(entry ? ['--experimentalStructuredContent'] : []),
    '--no-usage-statistics', '--no-performance-crux', '--redact-network-headers',
  ], {cwd: workspace, stdio: ['pipe', 'pipe', 'ignore'],
      env: {...process.env, CHROME_DEVTOOLS_MCP_NO_USAGE_STATISTICS: '1',
        CHROME_DEVTOOLS_MCP_NO_UPDATE_CHECKS: '1', NO_UPDATE_NOTIFIER: '1'}});
  const failed = () => { console.error('Chrome MCP stopped'); process.exit(1); };
  mcp.once('error', failed);
  mcp.stdin.on('error', () => { if (!stopping) failed(); });
  mcp.once('exit', () => stopping ? process.exit(0) : failed());
  function stop() {
    stopping = true;
    server.close();
    mcp.stdin.end();
  }
  process.on('SIGTERM', stop);
  process.on('SIGINT', stop);
  const timer = setTimeout(failed, 20000);
  const lines = createInterface({input: mcp.stdout, crlfDelay: Infinity});
  lines.on('line', line => {
    let msg;
    try { msg = JSON.parse(line); } catch { return failed(); }
    if (msg?.method || !pending.has(msg?.id)) return;
    const resolve = pending.get(msg.id);
    pending.delete(msg.id);
    resolve(msg);
  });
  pending.set(0, response => {
    if (!response.result?.capabilities?.tools) return failed();
    clearTimeout(timer);
    send(mcp.stdin, {jsonrpc: '2.0', method: 'notifications/initialized'});
    const locate = entry ? libraryLocator(entry, backendCall(mcp.stdin, pending, nextId)) : null;
    if (locate) {
      // Start Chrome at desktop login, independently of any MCP client.
      const start = retries => locate().then(result => console.log('Library startup: ' + result.state),
        () => {
          if (stopping) return;
          if (retries) setTimeout(() => { if (!stopping) start(retries - 1); }, 5000).unref();
          else console.error('Library startup unavailable. Retry locate_library_page when online.');
        });
      start(2);
    }
    server.on('connection', socket =>
      route(mcp.stdin, response.result, socket, pending, nextId, locate));
    server.listen(endpoint, () => chmodSync(endpoint, 0o600));
  });
  send(mcp.stdin, {jsonrpc: '2.0', id: 0, method: 'initialize',
    params: {protocolVersion: '2025-11-25', capabilities: {},
      clientInfo: {name: 'undermind-review-chrome', version: '1.0.0'}}});
}

if (process.argv[2] === 'serve') serve();
if (process.argv[2] === 'connect') {
  try { connect(); } catch {
    console.error('Research browser offline. Check systemctl --user status ' + instance);
    process.exitCode = 1;
  }
}

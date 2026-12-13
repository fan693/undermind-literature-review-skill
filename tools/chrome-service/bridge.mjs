// One local Chrome DevTools MCP process owns a persistent research profile.
// Its native transport to Chrome is a pipe. There is no TCP debugging listener.
import {spawn} from 'node:child_process';
import {createConnection, createServer} from 'node:net';
import {chmodSync, lstatSync, mkdirSync, realpathSync} from 'node:fs';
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

// Forward only the tools protocol. Each client gets its own handshake and IDs.
// Never share editor roots, authentication requests or client notifications.
export function route(backend, handshake, stream, pending, nextId) {
  let initialized = false;
  const ids = new Map();
  function cancel(id) {
    const token = ids.get(id);
    if (token === undefined) return;
    ids.delete(id);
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
    const token = nextId();
    ids.set(id, token);
    pending.set(token, response => {
      ids.delete(id);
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
  const server = createServer();
  const pending = new Map();
  let counter = 0;
  let stopping = false;
  const mcp = spawn(process.execPath, [
    join(home, 'node_modules/.bin/chrome-devtools-mcp'),
    '--userDataDir=' + profile, '--filesystemRoot=' + workspace,
    '--executablePath=' + process.argv[3],
    '--ignoreDefaultChromeArg=--password-store=basic',
    '--ignoreDefaultChromeArg=--use-mock-keychain',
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
    server.on('connection', socket =>
      route(mcp.stdin, response.result, socket, pending, () => ++counter));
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

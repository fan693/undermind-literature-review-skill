import {test} from 'node:test';
import assert from 'node:assert/strict';
import {Duplex} from 'node:stream';
import {once} from 'node:events';
import {route, libraryURL, libraryLocator} from './bridge.mjs';

class Peer extends Duplex {
  messages = [];
  _read() {}
  _write(data, _, next) { this.messages.push(JSON.parse(data)); next(); }
  async request(method, id, params) {
    this.push(JSON.stringify({jsonrpc: '2.0', id, method, params}) + '\n');
    await new Promise(resolve => setImmediate(resolve));
  }
}
function fixture(locate) {
  const backend = new Peer(), pending = new Map();
  let counter = 0;
  const fresh = () => {
    const peer = new Peer();
    route(backend, {protocolVersion:'2025-11-25'}, peer, pending, () => ++counter, locate);
    return peer;
  };
  return {backend, pending, fresh};
}

test('connections with equal request IDs have separate replies', async () => {
  const {backend, pending, fresh} = fixture();
  const a = fresh(), b = fresh();
  for (const client of [a, b]) {
    await client.request('initialize', 1, {protocolVersion:'2025-06-18'});
    assert.equal(client.messages[0].result.protocolVersion, '2025-06-18');
    await client.request('tools/list', 2);
  }
  const [one, two] = backend.messages;
  assert.notEqual(one.id, two.id);
  pending.get(two.id)({result:'second'});
  pending.get(one.id)({result:'first'});
  assert.equal(a.messages.at(-1).result, 'first');
  assert.equal(b.messages.at(-1).result, 'second');
  assert.equal(a.messages.at(-1).id, 2);
});

test('cancellation and disconnect are scoped to the originating connection', async () => {
  const {backend, pending, fresh} = fixture();
  const a = fresh(), b = fresh();
  for (const c of [a,b]) {
    await c.request('initialize', 0);
    await c.request('tools/call', 'x', {name:'list_pages'});
  }
  await a.request('notifications/cancelled', undefined, {requestId:'x'});
  assert.equal(backend.messages[2].params.requestId, backend.messages[0].id);
  assert.equal(pending.size, 1);
  b.destroy();
  await once(b, 'close');
  assert.equal(pending.size, 0);
});

test('uninitialized access and unsolicited roots updates never reach Chrome', async () => {
  const {backend, fresh} = fixture();
  const c = fresh();
  await c.request('tools/call', 1, {});
  assert.equal(c.messages[0].error.code, -32601);
  await c.request('initialize', 2);
  await c.request('notifications/roots/list_changed');
  await c.request('unsupported', 3);
  assert.equal(backend.messages.length, 0);
  assert.equal(c.messages.at(-1).error.code, -32601);
});

const entry = libraryURL('https://library.example.edu/index');
const listed = pages => ({structuredContent:{pages}});

test('only stable public entry URLs are accepted', () => {
  for (const url of ['http://library.example.edu', 'https://localhost', 'https://127.0.0.1',
    entry.href + '?code=private', entry.href + '#secret', entry.href + '/..',
    'https://a@library.example.edu/', 'https://library.example.edu:8000/']) {
    assert.throws(() => libraryURL(url));
  }
  assert.equal(libraryURL(entry.origin).href, entry.origin + '/');
});

test('concurrent startup reuses the sole blank page, then rechecks the ID after login', async () => {
  let pages = [{id:1, url:'about:blank'}], navigations = 0;
  const locate = libraryLocator(entry, async (name, args) => {
    if (name === 'list_pages') return listed(pages);
    assert.equal(name, 'navigate_page');
    assert.equal(args.pageId, 1);
    assert.equal(args.url, entry.href);
    navigations++;
    pages = [{id:1, url:entry.href}];
  });
  const [a,b] = await Promise.all([locate(), locate()]);
  assert.equal(navigations, 1);
  assert.deepEqual(a,b);
  assert.equal(a.pageId, 1);
  pages = [{id:9, url:entry.origin + '/search?private=1', title:'sensitive'}];
  assert.deepEqual(await locate(), {state:'located', pageId:9, origin:entry.origin});
  assert.equal(navigations, 1);
});

test('do not redirect an SSO page, use a lookalike or overwrite a multi-tab session', async () => {
  const spoof = {id:2, url:entry.origin + '.invalid/', title:entry.href};
  for (const pages of [[], [spoof], [{id:1, url:'about:blank'}, spoof],
    [{id:1, url:'https://login.example.edu/'}], [{id:1, url:'blob:' + entry.href}],
    [{id:1, url:entry.href, isolatedContext:'guest'}], [{id:1, url:'about:blank', isolatedContext:'x'}]]) {
    const locate = libraryLocator(entry, async name => {
      assert.equal(name, 'list_pages');
      return listed(pages);
    });
    assert.deepEqual(await locate(), {state:'not_found'});
  }
});

test('multiple library pages require a clear match, failed startup is retryable', async () => {
  let first = true;
  const pages = [{id:3, url:entry.href}, {id:4, url:entry.href}];
  const locate = libraryLocator(entry, async () => {
    if (first) { first = false; throw new Error('offline'); }
    return listed(pages);
  });
  await assert.rejects(locate(), /offline/);
  assert.equal((await locate()).state, 'ambiguous');
  pages[1].url = entry.origin + '/search';
  assert.equal((await locate()).pageId, 3);
  pages[1].selected = true;
  assert.equal((await locate()).pageId, 4);
});

test('only an opted-in service offers the locator, with no URL override', async () => {
  const name = 'locate_library_page';
  for (const enabled of [true,false]) {
    const {backend, pending, fresh} = fixture(enabled ? async () => ({state:'located', pageId:4}) : null);
    const client = fresh();
    await client.request('initialize', 1);
    await client.request('tools/list', 2, {});
    pending.get(backend.messages[0].id)({result:{tools:[]}});
    assert.equal(client.messages.at(-1).result.tools.some(t => t.name === name), enabled);
    if (!enabled) continue;
    await client.request('tools/call', 3, {name, arguments:{url:entry.href}});
    assert.equal(client.messages.at(-1).error.code, -32602);
    await client.request('tools/call', 4, {name, arguments:{}});
    assert.equal(JSON.parse(client.messages.at(-1).result.content[0].text).pageId, 4);
    assert.equal(backend.messages.length, 1);
    await client.request('tools/call', 5, {name:'list_pages'});
    pending.get(backend.messages[1].id)({result:{content:[], structuredContent:{pages:[]}}});
    assert.deepEqual(client.messages.at(-1).result, {content:[]});
  }
});

test('cancelling one lookup does not leak a late reply or block other callers', async () => {
  let finish;
  const result = new Promise(resolve => { finish = resolve; });
  const {fresh} = fixture(() => result);
  const a = fresh(), b = fresh();
  for (const client of [a,b]) {
    await client.request('initialize', 0);
    await client.request('tools/call', 1, {name:'locate_library_page'});
  }
  await a.request('notifications/cancelled', undefined, {requestId:1});
  finish({state:'not_found'});
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(a.messages.length, 1);
  assert.equal(b.messages.at(-1).result.isError, true);
});

test('CQU locator returns only the original library tab and ignores sign-in and lookalike sites', async () => {
  const cqu = libraryURL('https://lib.cqu.edu.cn/index');
  const other = [{id: 3, url: 'https://lib.cqu.edu.cn.example.org/index'},
    {id: 5, url: 'https://login.example.org/', selected: true}];
  let pages = other;
  const locate = libraryLocator(cqu, async name => {
    assert.equal(name, 'list_pages');
    return listed(pages);
  });
  assert.deepEqual(await locate(), {state: 'not_found'});
  pages = [...other, {id: 9, url: cqu.origin + '/index?example=private'}];
  assert.deepEqual(await locate(), {state: 'located', pageId: 9, origin: cqu.origin});
  pages.push({id: 12, url: cqu.origin + '/example'});
  assert.deepEqual(await locate(), {state: 'ambiguous'});
});

test('a same-origin rejection is neither a search page nor a reason to navigate again', async () => {
  const entry = libraryURL('https://lib.cqu.edu.cn/index');
  let title, inspections = 0;
  const locate = libraryLocator(entry, async name => {
    assert.equal(name, 'list_pages');
    inspections++;
    return listed([{id: 1, title, url: entry.href}]);
  });
  for (title of ['403 Forbidden', '401 Unauthorized', '429 Too Many Requests']) {
    assert.deepEqual(await locate(), {state: 'access_denied'});
  }
  assert.equal(inspections, 3);
  title = '重庆大学图书馆';
  assert.deepEqual(await locate(), {state: 'located', pageId: 1, origin: entry.origin});
});

import {test} from 'node:test';
import assert from 'node:assert/strict';
import {Duplex} from 'node:stream';
import {once} from 'node:events';
import {route} from './bridge.mjs';

class Peer extends Duplex {
  messages = [];
  _read() {}
  _write(data, _, next) { this.messages.push(JSON.parse(data)); next(); }
  async request(method, id, params) {
    this.push(JSON.stringify({jsonrpc: '2.0', id, method, params}) + '\n');
    await new Promise(resolve => setImmediate(resolve));
  }
}
function fixture() {
  const backend = new Peer(), pending = new Map();
  let counter = 0;
  const fresh = () => {
    const peer = new Peer();
    route(backend, {protocolVersion:'2025-11-25'}, peer, pending, () => ++counter);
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

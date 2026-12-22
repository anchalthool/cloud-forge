import assert from 'node:assert/strict';
import { test } from 'node:test';
import worker from './worker.mjs';

test('serves chat assets under the existing /ui prefix', async () => {
  let path;
  const response = await worker.fetch(new Request('https://chat.example/ui/chat.html'), {
    ASSETS: { fetch: async (request) => { path = new URL(request.url).pathname; return new Response('chat'); } },
  });
  assert.equal(path, '/chat.html');
  assert.equal(await response.text(), 'chat');
});

test('requires a configured HTTPS backend and rejects unrelated paths', async () => {
  for (const origin of [undefined, 'http://backend.example', 'https://user:pass@backend.example']) {
    const response = await worker.fetch(new Request('https://chat.example/conversations'), { API_ORIGIN: origin });
    assert.equal(response.status, 503);
  }
  assert.equal((await worker.fetch(new Request('https://chat.example/unknown'), {})).status, 404);
});

test('forwards auth and body only to the configured backend without following redirects', async () => {
  const original = globalThis.fetch;
  let forwarded;
  globalThis.fetch = async (url, options) => {
    forwarded = { url: String(url), ...options };
    return Response.json({ conversation_id: 'saved' }, { status: 201 });
  };
  try {
    const response = await worker.fetch(new Request('https://chat.example/conversations', {
      method: 'POST', headers: { 'X-API-Key': 'test-key', Cookie: 'private-cookie' }, body: '{}',
    }), { API_ORIGIN: 'https://backend.example' });
    assert.equal(forwarded.url, 'https://backend.example/conversations');
    assert.equal(forwarded.headers.get('X-API-Key'), 'test-key');
    assert.equal(forwarded.headers.has('Cookie'), false);
    assert.equal(forwarded.redirect, 'manual');
    assert.equal(await new Response(forwarded.body).text(), '{}');
    assert.equal(response.headers.get('Cache-Control'), 'no-store');
    assert.equal(response.status, 201);
  } finally { globalThis.fetch = original; }
});

test('root opens the main console and /ui/ resolves index.html', async () => {
  const redirect = await worker.fetch(new Request('https://chat.example/'), {});
  assert.equal(redirect.headers.get('Location'), 'https://chat.example/ui/index.html');
  let path;
  await worker.fetch(new Request('https://chat.example/ui/'), {
    ASSETS: { fetch: async (request) => { path = new URL(request.url).pathname; return new Response('console'); } },
  });
  assert.equal(path, '/index.html');
});

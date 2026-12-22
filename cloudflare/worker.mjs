// Cloudflare hosts the UI and routes API calls to the existing Python service.
// The user's API key is forwarded; no shared server secret is exposed or injected.
export default {
  async fetch(request, env) {
    const url = new URL(request.url);
    if (url.pathname === '/') return Response.redirect(`${url.origin}/ui/index.html`, 302);
    if (url.pathname.startsWith('/ui/')) {
      const asset = new URL(request.url);
      asset.pathname = asset.pathname.slice(3) || '/';
      if (asset.pathname === '/') asset.pathname = '/index.html';
      return env.ASSETS.fetch(new Request(asset, request));
    }
    if (!/^\/(health|templates|conversations)(\/|$)/.test(url.pathname)) {
      return new Response('Not found', { status: 404 });
    }
    let origin;
    try { origin = new URL(env.API_ORIGIN); } catch {
      return new Response('API_ORIGIN is not configured', { status: 503 });
    }
    if (origin.protocol !== 'https:' || origin.username || origin.password || origin.pathname !== '/') {
      return new Response('API_ORIGIN must be an HTTPS origin', { status: 503 });
    }
    const target = new URL(url.pathname + url.search, origin);
    const headers = new Headers();
    for (const name of ['content-type', 'x-api-key']) {
      if (request.headers.has(name)) headers.set(name, request.headers.get(name));
    }
    try {
      const upstream = await fetch(target, {
        method: request.method, headers,
        body: ['GET', 'HEAD'].includes(request.method) ? undefined : request.body,
        redirect: 'manual',
      });
      const responseHeaders = new Headers({ 'Cache-Control': 'no-store' });
      responseHeaders.set('Content-Type', upstream.headers.get('Content-Type') || 'application/json');
      return new Response(upstream.body, { status: upstream.status, headers: responseHeaders });
    } catch {
      return Response.json({ detail: 'CloudForge API is unreachable' }, { status: 502 });
    }
  },
};

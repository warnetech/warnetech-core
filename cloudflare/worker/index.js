export default {
  async fetch(request, env) {
    const url = new URL(request.url);
    if (url.pathname === "/health" || url.pathname === "/") {
      return Response.json({
        ok: true,
        service: "warnetech-core-edge",
        upstream: env.UPSTREAM_URL || null,
        ts: new Date().toISOString(),
      });
    }
    if (!env.UPSTREAM_URL) {
      return Response.json({ error: "UPSTREAM_URL is not configured" }, { status: 503 });
    }
    const upstream = new URL(url.pathname + url.search, env.UPSTREAM_URL);
    const headers = new Headers(request.headers);
    headers.delete("host");
    if (env.UPSTREAM_TOKEN) headers.set("authorization", `Bearer ${env.UPSTREAM_TOKEN}`);
    return fetch(upstream.toString(), {
      method: request.method,
      headers,
      body: ["GET", "HEAD"].includes(request.method) ? undefined : request.body,
      redirect: "manual",
    });
  },
};

const BACKEND_URL = "https://cosmic-backend-api-production.up.railway.app";

module.exports = async function handler(req, res) {
  if (req.method === "OPTIONS") {
    res.statusCode = 204;
    return res.end();
  }
  const requestedPath = req.query && req.query.path;
  if (typeof requestedPath !== "string" || !requestedPath.startsWith("/api/") || requestedPath.startsWith("//")) {
    res.statusCode = 400;
    res.setHeader("Content-Type", "application/json");
    return res.end(JSON.stringify({ detail: "Invalid proxy path" }));
  }
  let target;
  try {
    target = new URL(requestedPath, BACKEND_URL);
    if (target.origin !== BACKEND_URL || !target.pathname.startsWith("/api/")) throw new Error("Invalid target");
  } catch {
    res.statusCode = 400;
    res.setHeader("Content-Type", "application/json");
    return res.end(JSON.stringify({ detail: "Invalid proxy target" }));
  }
  try {
    const headers = { "Content-Type": req.headers["content-type"] || "application/json" };
    if (req.headers.authorization) headers.Authorization = req.headers.authorization;
    if (req.headers.cookie) headers.Cookie = req.headers.cookie;
    if (req.headers["x-real-ip"]) headers["X-Real-IP"] = req.headers["x-real-ip"];
    const init = { method: req.method, headers };
    if (!["GET", "HEAD"].includes(req.method)) {
      const chunks = [];
      for await (const chunk of req) chunks.push(chunk);
      if (chunks.length) init.body = Buffer.concat(chunks);
    }
    const upstream = await fetch(target.toString(), init);
    res.statusCode = upstream.status;
    upstream.headers.forEach((value, key) => {
      if (!["transfer-encoding", "content-encoding", "connection", "set-cookie"].includes(key.toLowerCase())) res.setHeader(key, value);
    });
    const cookies = upstream.headers.getSetCookie?.() || [];
    if (cookies.length) res.setHeader("Set-Cookie", cookies);
    if (upstream.status === 204 || req.method === "HEAD") return res.end();
    res.end(Buffer.from(await upstream.arrayBuffer()));
  } catch {
    res.statusCode = 502;
    res.setHeader("Content-Type", "application/json");
    res.end(JSON.stringify({ detail: "Backend proxy unavailable" }));
  }
};

import { NextRequest } from "next/server";

export const dynamic = "force-dynamic";
type RouteContext = { params: Promise<{ path: string[] }> };

// Only forward the analyst API. The browser never chooses an upstream URL.
async function forward(request: NextRequest, context: RouteContext) {
  const { path } = await context.params;
  const route = path.join("/");
  const host = request.headers.get("host") || "";
  const origin = request.headers.get("origin");
  if (
    !/^(localhost|127\.0\.0\.1|\[::1\])(:\d+)?$/.test(host) ||
    (origin && origin !== "http://" + host && origin !== "https://" + host)
  ) {
    return Response.json(
      { detail: "Use the local analyst app." },
      { status: 403 },
    );
  }
  if (
    !/^(status|refresh(?:\/jobs(?:\/[a-f0-9]{32})?)?|demo|parse|reports(?:\/[A-Za-z0-9_-]+(?:\/export)?)?)$/.test(
      route,
    )
  ) {
    return new Response(null, { status: 404 });
  }
  const writing = request.method !== "GET";
  if (
    writing &&
    !request.headers.get("content-type")?.startsWith("application/json")
  ) {
    return Response.json({ detail: "Expected JSON." }, { status: 415 });
  }
  const target = new URL(
    "/api/" + route,
    process.env.BACKEND_URL || "http://127.0.0.1:8000",
  );
  target.search = request.nextUrl.search;
  try {
    const upstream = await fetch(target, {
      method: request.method,
      headers: writing ? { "Content-Type": "application/json" } : {},
      body: writing ? await request.text() : undefined,
      cache: "no-store",
      redirect: "error",
    });
    const headers = new Headers({ "Cache-Control": "no-store" });
    for (const name of ["content-type", "content-disposition"]) {
      const value = upstream.headers.get(name);
      if (value) headers.set(name, value);
    }
    return new Response(upstream.body, { status: upstream.status, headers });
  } catch {
    return Response.json(
      {
        detail:
          "The reporting service is unavailable. Check the backend container.",
      },
      { status: 502 },
    );
  }
}
export { forward as GET, forward as POST, forward as PATCH };

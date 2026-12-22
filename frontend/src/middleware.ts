import { NextResponse, type NextRequest } from "next/server";

/**
 * Route guard. Reads the lightweight `smarttrip-session` presence cookie (set
 * by AuthStateListener / authStore alongside Firebase IndexedDB persistence)
 * to protect every authenticated module consistently without storing JWTs in
 * cookies. Client-side `DashboardAuthGuard` waits for Firebase hydration and
 * refreshes the session cookie whenever Firebase reports an active user.
 */
const PUBLIC_AUTH_ROUTES = ["/login", "/signup", "/forgot-password"];
const PROTECTED_PREFIXES = [
  "/home",
  "/dashboard",
  "/trip-planner",
  "/navigation",
  "/tour-guide",
  "/explore",
  "/chat",
  "/saved-trips",
  "/trips",
  "/diary",
  "/analytics",
  "/memory",
  "/cognitive-memory",
  "/profile",
];

export function middleware(request: NextRequest) {
  const { pathname } = request.nextUrl;
  const hasSession = request.cookies.has("smarttrip-session");

  const isProtected = PROTECTED_PREFIXES.some((prefix) => pathname.startsWith(prefix));
  const isPublicAuthRoute = PUBLIC_AUTH_ROUTES.some((route) => pathname.startsWith(route));

  if (isProtected && !hasSession) {
    const loginUrl = new URL("/login", request.url);
    loginUrl.searchParams.set("redirectTo", pathname);
    return NextResponse.redirect(loginUrl);
  }

  if (isPublicAuthRoute && hasSession) {
    const requestedTarget = request.nextUrl.searchParams.get("redirectTo");
    const safeTarget =
      requestedTarget &&
      requestedTarget.startsWith("/") &&
      !requestedTarget.startsWith("//") &&
      !PUBLIC_AUTH_ROUTES.some((route) => requestedTarget.startsWith(route))
        ? requestedTarget
        : "/home";
    return NextResponse.redirect(new URL(safeTarget, request.url));
  }

  return NextResponse.next();
}

export const config = {
  matcher: ["/((?!api|_next/static|_next/image|favicon.ico).*)"],
};

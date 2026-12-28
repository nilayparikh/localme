// Adapt the official Cognee UI 1.6.21 source to Caddy's canonical subpath:
// 1. Next.js basePath so generated assets and router links stay under it.
// 2. Hardcoded window.location local-mode paths that bypass Next's basePath.
const fs = require("fs");

const basePath = process.env.UI_BASE_PATH;
if (!basePath || !basePath.startsWith("/")) {
  throw new Error("UI_BASE_PATH must be an absolute path");
}

function patch(file, replacements) {
  let s = fs.readFileSync(file, "utf8");
  for (const [from, to] of replacements) {
    if (!s.includes(from)) {
      throw new Error(`Expected text missing in ${file}: ${from}`);
    }
    s = s.split(from).join(to);
  }
  fs.writeFileSync(file, s);
}

patch("next.config.ts", [
  [
    "const nextConfig: NextConfig = {\n",
    `const nextConfig: NextConfig = {\n  basePath: ${JSON.stringify(basePath)},\n`,
  ],
]);

const loginPath = `${basePath}/local-login`;
patch("src/utils/handleServerErrors.ts", [
  ['window.location.href = "/local-login"', `window.location.href = ${JSON.stringify(loginPath)}`],
]);
patch("src/modules/tenant/LocalProvider.tsx", [
  ['window.location.pathname === "/local-login"', `window.location.pathname === ${JSON.stringify(loginPath)}`],
  ['window.location.href = "/local-login"', `window.location.href = ${JSON.stringify(loginPath)}`],
]);
patch("src/app/(auth)/local-login/partials/LocalSignInForm.tsx", [
  ['window.location.href = "/"', `window.location.href = ${JSON.stringify(basePath)}`],
]);
patch("src/app/(auth)/local-signout/page.tsx", [
  ['navigateTo("/local-login")', `navigateTo(${JSON.stringify(loginPath)})`],
]);
patch("src/utils/sessionRoutes.ts", [
  ['"/local-login"', JSON.stringify(loginPath)],
]);

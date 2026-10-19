// Vercel build step: write web/config.js from environment variables.
// Only the public "anon" key belongs here; row-level security protects data.
import { readFileSync, writeFileSync } from "node:fs";

const url = process.env.SUPABASE_URL || process.env.PW_SUPABASE_URL || "";
const anonKey =
  process.env.SUPABASE_ANON_KEY || process.env.PW_SUPABASE_ANON_KEY || "";
if (!url || !anonKey) {
  console.error(
    "SUPABASE_URL and SUPABASE_ANON_KEY must be set (Vercel → Project → Settings → Environment Variables).",
  );
  process.exit(1);
}
if (
  anonKey.startsWith("sb_secret_") ||
  /service_role/.test(
    Buffer.from(anonKey.split(".")[1] || "", "base64").toString(),
  )
) {
  console.error(
    "Refusing to publish a service_role key: use the anon (public) key.",
  );
  process.exit(1);
}
// Which version this deployment is (Issue #180): the VERSION file plus the commit Vercel built.
let version = "0.0.0";
try {
  version =
    readFileSync(new URL("../VERSION", import.meta.url), "utf8").trim() ||
    version;
} catch {
  /* keep default */
}
const build = {
  version,
  commit: (
    process.env.VERCEL_GIT_COMMIT_SHA ||
    process.env.PW_BUILD_COMMIT ||
    ""
  ).slice(0, 7),
  branch:
    process.env.VERCEL_GIT_COMMIT_REF || process.env.PW_BUILD_BRANCH || "",
  env: process.env.VERCEL_ENV || "",
};
writeFileSync(
  new URL("./config.js", import.meta.url),
  `window.PW_CONFIG = ${JSON.stringify({ supabaseUrl: url.replace(/\/$/, ""), anonKey, build })};\n`,
);
writeFileSync(
  new URL("./version.json", import.meta.url),
  JSON.stringify({ ...build, builtAt: new Date().toISOString() }) + "\n",
);
console.log(
  "web/config.js and web/version.json written for",
  url,
  `(v${version} ${build.commit})`,
);

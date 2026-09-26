// Vercel build step: write web/config.js from environment variables.
// Only the public "anon" key belongs here; row-level security protects data.
import { writeFileSync } from "node:fs";

const url = process.env.SUPABASE_URL || process.env.PW_SUPABASE_URL || "";
const anonKey = process.env.SUPABASE_ANON_KEY || process.env.PW_SUPABASE_ANON_KEY || "";
if (!url || !anonKey) {
  console.error("SUPABASE_URL and SUPABASE_ANON_KEY must be set (Vercel → Project → Settings → Environment Variables).");
  process.exit(1);
}
if (anonKey.startsWith("sb_secret_") ||
    /service_role/.test(Buffer.from((anonKey.split(".")[1] || ""), "base64").toString())) {
  console.error("Refusing to publish a service_role key: use the anon (public) key.");
  process.exit(1);
}
writeFileSync(new URL("./config.js", import.meta.url),
  `window.PW_CONFIG = ${JSON.stringify({ supabaseUrl: url.replace(/\/$/, ""), anonKey })};\n`);
console.log("web/config.js written for", url);

// Encrypts a status JSON file into the envelope the HUD decrypts (src/ipc.web.ts).
// Usage: STATUS_PASSWORD=... node tools/encrypt_status.mjs <plain.json> [out.enc.json]
// Password only from env (argv is visible in `ps`). Node built-ins only.
import { randomBytes, pbkdf2Sync, createCipheriv } from "node:crypto";
import { readFileSync, writeFileSync } from "node:fs";

const [inPath, outPath] = process.argv.slice(2);
const password = process.env.STATUS_PASSWORD;
if (!inPath) {
  console.error("usage: node tools/encrypt_status.mjs <plain.json> [out.enc.json]");
  process.exit(2);
}
if (!password) {
  console.error("error: STATUS_PASSWORD is not set");
  process.exit(2);
}

const plain = readFileSync(inPath, "utf8");
try {
  JSON.parse(plain);
} catch {
  console.error(`error: ${inPath} is not valid JSON`);
  process.exit(1);
}

const ITER = 600000; // OWASP 2023 guidance for PBKDF2-HMAC-SHA256
const salt = randomBytes(16);
const iv = randomBytes(12);
const key = pbkdf2Sync(Buffer.from(password, "utf8"), salt, ITER, 32, "sha256");
const cipher = createCipheriv("aes-256-gcm", key, iv);
const ct = Buffer.concat([cipher.update(plain, "utf8"), cipher.final(), cipher.getAuthTag()]);

const envelope = JSON.stringify({
  v: 1,
  alg: "AES-256-GCM",
  kdf: "PBKDF2-SHA256",
  iter: ITER,
  salt: salt.toString("base64"),
  iv: iv.toString("base64"),
  ct: ct.toString("base64"),
}) + "\n";
if (outPath) writeFileSync(outPath, envelope);
else process.stdout.write(envelope);

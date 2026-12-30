import fs from "node:fs";
import path from "node:path";

const dist = process.argv[2];
const BEFORE = "params.useEnvProxyForEligibleUrls === true && !canUseManagedProxy)";
const AFTER = `(params.useEnvProxyForEligibleUrls === true || process.env.NODE_USE_ENV_PROXY === "1") && !canUseManagedProxy)`;

const occurrences = (text) =>
  fs
    .readdirSync(dist)
    .filter((name) => name.endsWith(".js"))
    .flatMap((name) => {
      const count = fs.readFileSync(path.join(dist, name), "utf8").split(text).length - 1;
      return Array(count).fill(name);
    });

if (occurrences(AFTER).length !== 1) {
  const matches = occurrences(BEFORE);
  if (matches.length !== 1) {
    throw new Error(`Expected the guarded fetch proxy condition once, found ${matches.length}; review the egress proxy patch.`);
  }
  const target = path.join(dist, matches[0]);
  fs.writeFileSync(target, fs.readFileSync(target, "utf8").replace(BEFORE, AFTER));
}

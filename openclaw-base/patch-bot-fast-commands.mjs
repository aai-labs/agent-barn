import fs from "node:fs";
import path from "node:path";

const dist = process.argv[2];
const PATCHES = [
  {
    entry: "async function tryFastAbortFromMessage(params) {\n",
    guard: "\tif (params.ctx.SenderIsBot === true) return { handled: false, aborted: false };\n",
  },
  {
    entry: "async function tryFastApproveFromMessage(params) {\n",
    guard: "\tif (params.ctx.SenderIsBot === true) return { handled: false };\n",
  },
];

for (const { entry, guard } of PATCHES) {
  const matches = fs
    .readdirSync(dist)
    .filter((name) => name.endsWith(".js"))
    .filter((name) => fs.readFileSync(path.join(dist, name), "utf8").includes(entry));
  if (matches.length !== 1) {
    throw new Error(`Expected ${entry.trim()} in one file, found ${matches.length}; review the bot fast-commands patch.`);
  }
  const target = path.join(dist, matches[0]);
  const source = fs.readFileSync(target, "utf8");
  if (source.includes(entry + guard)) continue;
  if (source.split(entry).length !== 2) throw new Error(`${entry.trim()} is defined more than once.`);
  fs.writeFileSync(target, source.replace(entry, entry + guard));
}

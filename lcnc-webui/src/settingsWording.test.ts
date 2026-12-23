// The toolsetter's form moved from Probing to Settings (package 5b): no text,
// message, example or guide may still send the operator to the old place.
// Records of what was decided and reviewed keep their wording.
import { execFileSync } from "node:child_process";
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { expect, it } from "vitest";

const ROOT = join(import.meta.dirname, "../..");
const OLD = /Probing\W{0,3}(›|→|->|>)\W{0,3}Toolsetter|Probing['’]s Toolsetter/;
const RECORDS = /^docs\/(decisions\.md|reviews\/|inventory\/)|^lcnc-webui\/src\/settingsWording\.test\.ts$/;

it("nothing names Probing as the toolsetter's place", () => {
  const files = execFileSync("git", ["ls-files", "-z", "*.ts", "*.vue", "*.py", "*.md", "*.hal", "*.ini", "*.ngc", "*.json", "*.sh"],
    { cwd: ROOT, encoding: "utf8", maxBuffer: 1 << 26 }).split("\0").filter(f => f && !RECORDS.test(f));
  expect(files.length).toBeGreaterThan(500);
  const found = files.flatMap(f => readFileSync(join(ROOT, f), "utf8").split("\n")
    .flatMap((l, i) => OLD.test(l) ? [`${f}:${i + 1}`] : []));
  expect(found).toEqual([]);
});

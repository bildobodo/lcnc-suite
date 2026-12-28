// The gateway's own source as ONE text, for the tests that read a list or a
// word out of it: it lies in gateway.py and its parts (gw_*.py), and a name
// moves between them (CLAUDE.md, "Architecture"). gateway_source.py puts them
// together; it imports nothing of the gateway.
import { execFileSync } from "node:child_process";
import { fileURLToPath } from "node:url";

const GATEWAY = fileURLToPath(new URL("../../lcnc-gateway", import.meta.url));

export const gatewayText = (): string => execFileSync("python3", ["-I", "-c",
  `import sys; sys.path.insert(0, ${JSON.stringify(GATEWAY)}); import gateway_source; sys.stdout.reconfigure(encoding="utf-8"); sys.stdout.write(gateway_source.text())`],
  { encoding: "utf8", maxBuffer: 2e7 });

# Security and privacy

## Public edition

Deploy only `web/`. It contains original synthetic repositories and authored/schema-validated simulated AI examples. The Web adapter has no repository API, local-model connection or fetch operation. The delivered CSP specifies `connect-src 'none'`; assets use relative paths. Playground source is scanned within the browser using bounded string/regex logic; no `eval`, interpreter, compilation, upload, storage or source execution. Manual exports and clipboard operations are under the user's control. A first-time tour preference is the only new browser persistence. No telemetry or analytics are included.

## Local edition

Use trusted local repositories and a trusted browser. The Python process binds to IPv4 loopback, enforces exact Host and Origin and requires a random session bearer token for POST operations. Repository IDs come only from launch-selected roots. The playground accepts exactly language/source fields; it does not accept a filename, directory or executable instruction. JSON bodies are bounded, duplicate keys/nonstandard numeric constants rejected, operations serialized, and text validated. The playground has a separate 256 KiB JSON framing limit to accommodate escaping of its 32 KiB source limit; existing operations retain their 8 KiB body bound. All source is analyzed as data and no analyzed code executes. No local snippet is passed to inference. Git operations remain read-only. No model downloads, configuration changes, automatic Git writes or shell execution paths have been added.

The frozen credential scanner gates repository inference but is heuristic and incomplete; it does not remove every possible credential. Local reports may contain paths, private diffs or model-generated text. Protect the private launcher URL and exported files. The backend does not log requests, tokens or raw exception messages. The session token is held in sessionStorage, not sent in initial URL query strings. Local-only Ollama configuration must be confirmed independently; loopback metadata alone cannot prove cloud features are disabled.

All displayed code, findings and report text are DOM text nodes, not executable markup. Printable HTML is built with an inert document, static CSS and a restrictive CSP, with untrusted text escaped by DOM serialization. It has no scripts or external resources. The command builder deliberately allows only a shell-safe ASCII model-name subset for copyable commands, never executes them, and leaves the frozen engine's more general identifier policy untouched.

## Limits and reporting

This is not a sandbox for arbitrary hostile Git configuration, browser extensions, malware or other local processes. Index reads are not atomic; regex/AST checks are not complete analysis. Treat unknown source and AI claims as untrusted. For engineering review, report reproducible defects using synthetic repositories, sanitized diagnostics and exact archive fingerprints. Do not submit real credentials, private source, session tokens or unredacted reports. No public vulnerability contact or license is assigned until owner approval.

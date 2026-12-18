# Studio 2.1 architecture

```
                      Shared workstation UI
           source editor / diff / review / export / guide
                 /                             \
       Web static adapter                Local HTTP adapter
            |                                  |
  synthetic repo fixtures               IPv4 loopback server
  browser lexical playground            session + Host/Origin boundary
            |                                  |
  no inference, network or Git            explicit selected repository
                                          |                   |
                                 frozen verified index   pasted snippet
                                          |                   |
                                 credential gate        frozen AST/lexical
                                   /       \\                 |
                               static    local AI             |
                                   \\       /                 |
                               validated report    pattern observations
```

`studio/frontend/` is shared source. `tools/build_frontend.py` concatenates the standalone `playground.js` module with `app.js` into the existing `app.js` asset; it copies the selected adapter, stylesheet, historical evidence and HTML. Web receives synthetic fixtures and no Local adapter. Local receives no demonstration fixture asset. No dependency manager or bundler is needed. Both editions share the approved Obsidian/Graphite/Emerald shell, existing diff pipeline and navigation. The playground scanner is a separate lexical module; it never evaluates submitted source. Local invokes frozen `analysis.python_findings` or `analysis.cpp_findings` with an explicitly constructed in-memory source record, marking every submitted line eligible and changing only the companion's returned location label. No Git command or model call is involved in snippet analysis.

The exact RC1 ZIP and its 61 extracted files remain unchanged in the engineering delivery. Repository workflows use the unchanged engine: fixed read-only Git commands → staged object and patch verification → heuristic credential screening → deterministic and/or local Ollama inference → strict schema and location validation → grouped report with provenance. Static remains available without Ollama. Partial and failed analysis is distinguished from completed review; a new review clears its previous displayed result while the new operation is pending.

## Local API contracts

All sensitive requests use POST with exact Host/Origin and session authorization. A single operation runs at a time. Repository operations use opaque IDs assigned at startup and snapshot revision checks; no arbitrary path input is accepted through the API.

| Route | Fields / behavior |
|---|---|
| `/api/repos` | Empty object; explicitly selected roots |
| `/api/snapshot` | repo; actual staged index patch, counts, static report |
| `/api/review` | repo, revision, mode, model, confirm |
| `/api/commit` | repo, revision, model, confirm |
| `/api/model` | model, confirm; local metadata only |
| `/api/playground` | language (`python`/`cpp`), source; no repository or model |

The snippet limit is 32 KiB decoded UTF-8 and 256 KiB framed JSON; existing routes retain their 8 KiB limit. Source, errors and reports are not persisted by the server. Public scanner source stays in page memory, and public CSP disallows network connections. HTML reports are generated as an inert text-only document with fixed CSS/CSP, then downloaded; printing is a browser action. Guided tour preference uses localStorage; the private authorization token retains sessionStorage behavior. See [SECURITY.md](SECURITY.md), [PLAYGROUND.md](PLAYGROUND.md) and [KNOWN_LIMITATIONS.md](KNOWN_LIMITATIONS.md).

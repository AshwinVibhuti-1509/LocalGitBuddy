# GitHub Pages deployment

This repository contains a manually triggered workflow, `.github/workflows/pages.yml`, which uploads **only `web/`**. It will not deploy on push. Do not use the repository root as the Pages source. The public edition is a static demonstration; no backend or inference service is needed.

## Publish the repository

1. Confirm you own or have permission to publish the included source, screenshots and synthetic fixtures. No license has been assigned; choose one only with owner approval.
2. Clone your existing GitHub repository to a new directory. Copy the **contents** of the publication ZIP into that clone, including `.github/`, `.gitignore` and `.gitattributes`. Do not copy over the `.git` directory or upload the ZIP itself. Review `git status` and commit the intended files. Push normally; never force-push existing history. If the repository contains more than starter files, reconcile any conflicting files before committing.
3. In GitHub, open Settings → Pages. Under Build and deployment, set Source to GitHub Actions (if available for your repository).
4. Open Actions → Studio Web Pages (manual) → Run workflow. Select the default branch.
5. Inspect the completed deployment and open the URL shown by GitHub in Settings → Pages. Test Overview, scenario switching, Code Playground, report exports and mobile navigation.
6. Optionally add the actual working URL to the README and the repository About section.

The CI workflow separately runs offline regression and evaluation checks on Linux and Windows. Hosted CI and Pages have not been run during preparation. Actual hosted browser/CSP behavior still requires verification.

## Local preview

Double-click `START-DEMO.cmd`, or run `python -B studio/demo_server.py`. Python is required for the preview server only. The static files have relative assets and a CSP denying connections. Real HTTP retrieval of all six entry-point assets passed under a nested repository-style path. Direct Chromium navigation was blocked by the audit environment; this does not establish hosted browser behavior.

## Privacy and limitations

Deploy only `web/`, never the local backend or private engineering archive. The public adapter does not contact Ollama or the Studio API. Demo AI output is simulated and labelled. The playground uses a limited browser scanner and never executes entered source. No app telemetry is included; hosting providers may maintain access logs. Actual Qwen inference, Windows source rebuilding and native Studio Local acceptance remain unverified.

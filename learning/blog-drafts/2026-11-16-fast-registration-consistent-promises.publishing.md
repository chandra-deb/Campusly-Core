# Publishing preparation: fast registration

Checked 16 November 2026 against the local `chandra-deb.github.io` checkout and
the remote `_config.yml`, `_layouts/default.html`, and `WRITING.md`.

The site uses Jekyll, kramdown, Rouge, `Asia/Shanghai`, and `/:title/` permalinks.
It has no Mermaid renderer. The seven static SVG visuals need no renderer or
layout changes. Each SVG is under 6 KB, has a descriptive title, and is embedded
with alt text in the article.

The user explicitly authorized copying and publishing on 16 November 2026.
The article, seven diagrams, timing JSON, and measurement harness were copied to
the blog repository and pushed to `main` in commit
`23a10b4ccfaee1c0194e59f49b3e4591d3b0c0b6`.

Published post source: `_posts/2026-11-16-fast-registration-consistent-promises.md`.
Public URL: <https://chandra-deb.github.io/fast-registration-consistent-promises/>.
GitHub Pages build: <https://github.com/chandra-deb/chandra-deb.github.io/actions/runs/43846732279>.

## Applied post formatting

Destination: `_posts/2026-11-16-fast-registration-consistent-promises.md`.
The article's first H1 was removed because the post layout supplies it, and this
front matter was prepended:

```yaml
---
layout: post
title: "Fast registration is easy to acknowledge. Consistent promises are harder."
description: "Redis, queues, and the promises behind a registration result: failure experiments, measured service timings, and recovery designs from CAMS."
tags:
  - backend
  - fastapi
  - redis
  - distributed-systems
---
```

These path translations were applied:

| CAMS source | Blog destination |
| --- | --- |
| `learning/blog-drafts/assets/fast-registration-consistent-promises/*.svg` | `assets/images/fast-registration-consistent-promises/*.svg` |
| `docs/reviews/evidence/registration-service-timing-2026-11-16.json` | `assets/files/fast-registration-consistent-promises/timing-results.json` |
| `docs/reviews/evidence/measure_registration_service.py` | `assets/files/fast-registration-consistent-promises/measure-registration-service.py` |

Image and evidence links use the corresponding absolute site paths. The local
editorial-source comment was omitted from the published article. The timing harness
requires the complete CAMS checkout and its test dependencies; it is not a
standalone downloaded example.

The publication date is 16 November 2026 in the site's `Asia/Shanghai` timezone.
The post URL is `/fast-registration-consistent-promises/`.

## Validation completed

- Eight observation checks passed with disposable PostgreSQL and FakeRedis.
- The timing harness completed three runs: 20 warmup and 200 measured operations
  each, with real Redis and PostgreSQL and actual database commits.
- Seven diagrams were rendered for visual inspection; an overlapping label was
  corrected. SVG XML and all nine local article links were validated.
- All six fenced snippets have language labels. Python snippets parse, the
  watermark example executes, and the proposed JSON response parses.
- Timing results contain 600 samples per stage and per-run outcome assertions.
- Front matter follows the site's writing rules. The GitHub Pages Jekyll build
  and deployment succeeded for commit `23a10b4`; Ruby and Bundler were not needed
  on this host.
- The live article, home page, tags, seven SVGs, timing JSON, and downloadable
  harness all returned HTTP 200. The article has one H1 and alt text for all seven
  images. Live diagram and timing-data bytes match the committed files.

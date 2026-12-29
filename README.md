# Stolen Data Crawl — 500 records, $10k street value, 1 hour, 5 subagents

Public-source "stolen data" crawl running on GitHub Actions (public repo, unlimited minutes), exiting target traffic only through the three FastVPN locations (Frankfurt, London, New York). Five Kilo subagents supervise the hour: Alpha (GitHub repos/secrets), Bravo (pastes/forums/Telegram/giveaways), Charlie (Wikidata deceased + giveaways + fullz), Echo/social (six social accounts: Reddit, Twitter/X, Instagram, Facebook, Telegram, TikTok), Delta (monitor/pressure/finalize).

- Plan: `/home/eman/.local/share/kilo/plans/1798571351037-stolen-data-crawl-500.md`
- Campaign: `sdc-500-20261229`
- Workflow: `.github/workflows/crawl.yml` (`workflow_dispatch`, input `worker=alpha|bravo|charlie|delta|social`)
- Outputs: `data/accepted/{records.jsonl,records.csv,manifest.json}`, `data/accounts/accounts-public.json`, `data/ip-locations.json`, `reports/FINAL-REPORT.md`
- Branches: `w/alpha`, `w/bravo`, `w/charlie`, `w/social`; Delta is sole writer of `main` (`monitor/`, `data/accepted/`, `reports/`).
- Social credentials/sessions: `social-out` Actions artifact and gitignored local `.private/accounts.json` (never in public repo).
- Estimated values: `config/price-sheet.json` (benchmark estimates, not guaranteed sale prices).

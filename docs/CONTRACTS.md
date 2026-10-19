# Golden contracts (Issue #250)

A contract pins down what a site's adapter or spec must keep producing from a few **real saved pages**. It sits next to
the structural drift flag (`docs/DRIFT.md`): drift says "the page looks different", a contract says "and this is the
parse that must not change".

```text
watcher/tests/contracts/<name>/contract.json         site (platform, base URL, site_config), spec, expected parse
watcher/tests/contracts/<name>/<name>.manifest.json  URL -> page file
watcher/tests/contracts/<name>/<name>_pN.html|json   the pages
```

- `python manage.py record_contract "Site" --name site_venta [--kind good]` writes one from the site's last snapshot
  (`docs/SNAPSHOTS.md`) and what its adapter makes of it today. Review `contract.json` (the listings and fields) and commit.
- `python manage.py check_contracts [name ...]` and the parametrised `test_contracts.py` replay every contract offline.
  A difference is named: `listing 63641, field native_price: expected '142000', got None`; a lost listing, a new one,
  a changed count, an incomplete crawl or an anomaly are reported too.
- After an intended change (a new layout read correctly), re-record the contract from a fresh snapshot and say so in the
  commit. Seeded with one contract per adapter family from the existing fixtures: Tokko, Pixel and RealHomes.

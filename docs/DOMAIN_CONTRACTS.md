# Domain verification

`python -m mypy` strictly checks the adapter value objects/interface, normalization
and canonical barrio modules listed in `pyproject.toml`. This is the first explicit
slice of #240: legacy adapters/services and Django models are **not yet claimed as
strictly checked**. `follow_imports = silent` uses imported types without expanding
this rollout to every Django module. There is no stored error-count baseline or
`ignore_errors` exemption. Add modules to the checked list as they become ready.

`test_adapter_contracts.py` pins all normalized fields for 12 real saved catalog
pages across Tokko's three themes, Pixel, Xintel, RealHomes and custom HTML/table/
embedded-JSON specs. It tests 117 publications without network or a database.
The expected JSON contains only ParsedListing fields, not arbitrary source data.
Review fixture/output diffs against source evidence when a parser intentionally
changes; never regenerate the manifest merely to silence a regression.

Hypothesis exercises unrecognized input at every adapter-family boundary and the
existing normalizer/attribute generated tests remain in `test_parser_properties`.
These tests run automatically in the full merge gate on Linux and Windows.

The newer site-level snapshot contracts (`watcher/contracts.py`, #250) validate
whole saved crawl enumerations for operational repair. These boundary tests
complement them: they pin every ParsedListing field on the older adapter fixture
corpus, including Xintel, embedded JSON and table layouts. Both suites remain in
the gate; neither replaces the other.

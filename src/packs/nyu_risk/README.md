# nyu_risk

Portfolio risk for PMs and risk managers, as one pack: the `nyu-portfolio-risk` bundle in `plugins/` here (five skills, a refresh script, a dashboard page and example portfolios) and the agent part that registers its skills. It has no server part, no tables and no MCP server; its quant packages are in the base sandbox image (`DEFAULT_DEPENDENCIES`, `Dockerfile.sandbox`).

## Turning it on

The committed `config.yaml` stays the upstream default (finance alone), so a deployment turns this pack on with its `APP_ENV` overlay, which replaces the list:

```yaml
# config.<APP_ENV>.yaml beside config.yaml (gitignored)
packs:
  - finance
  - nyu_risk
```

and `APP_ENV=<name>` in `.env`. It needs finance: its skills read finance's market data tools and `dashboard-page`.

## Tests

```bash
uv run pytest tests/unit/nyu_portfolio_risk                                  # script, CSVs, manifest
LANGALPHA_TEST_PACKS=finance,nyu_risk uv run pytest tests/unit/nyu_portfolio_risk   # plus registration
```

In a `finance,nyu_risk` session, upstream tests that pin the deployment to finance alone fail by design (`tests/unit/packs/test_agent_parts.py`, `test_own_data_skills.py`, `test_features_endpoint.py`).

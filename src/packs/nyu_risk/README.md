# nyu_risk

Portfolio risk for PMs and risk managers, as one pack:

- the `nyu-portfolio-risk` bundle in `plugins/` here: six skills, the refresh script and positions schema, a dashboard page and example portfolios;
- the agent part that registers the skills;
- each user's positions in the `nyu_positions` table (its own chain, `migrations/versions`), shown to the agent as `.agents/user/profile/positions.json` (`positions_file.py`). A save is checked by `skills/risk-dashboard/scripts/positions.py`, the same schema `refresh.py` reads with, which the server loads by its path because only a skill's folder reaches the computer.

No MCP server and no routes; the quant packages are in the base sandbox image (`DEFAULT_DEPENDENCIES`, `Dockerfile.sandbox`). Positions get in through the `import-portfolio` skill (any file the user attaches, or the examples).

## Turning it on

The committed `config.yaml` stays the upstream default (finance alone), so a deployment turns this pack on with its `APP_ENV` overlay, which replaces the list:

```yaml
# config.<APP_ENV>.yaml beside config.yaml (gitignored)
packs:
  - finance
  - nyu_risk
```

and `APP_ENV=<name>` in `.env`. It needs finance: its skills read finance's market data tools and `dashboard-page`. Create its table with `python -m src.packs.migrate upgrade` (`make migrate`; the Docker entrypoint runs it). A computer made before the image gained the quant packages keeps its old image until it is recreated.

## Tests

```bash
uv run pytest tests/unit/nyu_portfolio_risk                                  # scripts, schema, profile file, manifest
LANGALPHA_TEST_PACKS=finance,nyu_risk uv run pytest tests/unit/nyu_portfolio_risk   # plus registration
```

In a `finance,nyu_risk` session, upstream tests that pin the deployment to finance alone fail by design (`tests/unit/packs/test_agent_parts.py`, `test_own_data_skills.py`, `test_features_endpoint.py`).

# Evaluation datasets

Dataset fixtures are synthetic, versioned offline inputs. Each scenario embeds the current
production `InvestigationContext` contract and keeps ground truth in sibling offline-only
fields. Do not place root-cause labels, explanations, expected citations, or credentials in
the context.

`v1/scenarios.json` has ten pipeline-reliability cases, stable evidence UUIDs, a
`pipeline-root-causes-v1` taxonomy, and explicit uncertainty/lineage annotations where
available. Validate changes using `python -m app.evaluation.runner` from `backend/` with a
valid prediction fixture, or call `load_dataset` directly. The production investigator can
be run against this dataset with `python -m app.evaluation.live_runner --preflight`, followed
by the command documented in `docs/evaluation/live-runner.md` after configuring provider
credentials. Preflight itself does not make model calls. Dataset changes that alter
labels, evidence, or category semantics require a new dataset version rather than silently
changing previous benchmark meaning.

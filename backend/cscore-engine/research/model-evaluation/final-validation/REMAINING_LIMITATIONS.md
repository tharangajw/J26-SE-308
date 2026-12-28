# Remaining Limitations

1. **Synthetic Training Dataset (`dataset_v2.csv`):** The production `LogisticRegression` model was trained on 10,000 synthetic principle-based rows (`66.40%` test accuracy, `0.2858` MCC), not real historical production deployment failures.
2. **Git Co-Change Proxy (`co_deploy_rate`):** Production Phase 1 computes a 30-day Git co-change ratio (`git_co_change_proxy`), not actual production deployment co-occurrence.
3. **Synthetic Probe Error Rate (`error_rate_pct`):** Phase 3 measures HTTP 5xx/failure rates over synthetic canary probes (`probe_derived`), not production user traffic.
4. **Structural Downstream Count (`downstream_count`):** Compose/K8s/Helm/Terraform edges represent potential structural consumers rather than endpoint-level verified runtime callers (`confirmed_consumer_count = 0`).
5. **Live GitHub PR Execution:** Blocked in this environment by sandbox network isolation (`NameResolutionError` for `api.github.com`); requires external execution outside the sandbox with branch protection configured to require `C-Score`.

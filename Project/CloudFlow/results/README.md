# results/

This folder holds **real evidence captured on the FABRIC cluster**. The test scripts write
timestamped logs here (`<test>_<YYYYmmdd_HHMMSS>.log`) by piping all of their output through `tee`:

| Script (run on node1 from `Project/CloudFlow`) | Report test IDs | Log prefix |
|---|---|---|
| `./scripts/deploy.sh` | S1 baseline | `deploy_` |
| `./scripts/smoke_test.sh` | S4, S5 | `smoke_test_` |
| `./scripts/test_scaling.sh` | S1, S2 | `test_scaling_` |
| `./scripts/test_self_healing.sh` | S3, S3a, S4 | `test_self_healing_` |
| `./scripts/test_persistence.sh` | P1-P4 | `test_persistence_` |
| `./scripts/build_images.sh`, `./scripts/import_images.sh` | build evidence | `build_images_`, `import_images_<host>_` |

No result files are committed yet: the pipeline has **not** been run on FABRIC at the time of
writing, and nothing in this folder is simulated. After a run, copy the logs back to your laptop
(e.g. with fablib `node.download_file(...)` or `scp`), review them for anything sensitive, commit
them, and copy the observed values into Tables 4 and 5 of the final report.

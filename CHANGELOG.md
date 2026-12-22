# Changelog

## 7.0.12 / 2026-12-22

### Fixed
* fix(dashboards): fail on read-only update instead of cloning by @riyazsh in https://github.com/DataDog/datadog-sync-cli/pull/791


**Full Changelog**: https://github.com/DataDog/datadog-sync-cli/compare/7.0.11...7.0.12

## 7.0.11 / 2026-12-22

### Fixed
* Stop creating authentication mappings after the destination mapping limit by @nathantournant in https://github.com/DataDog/datadog-sync-cli/pull/788
* Compare only managed user attributes to avoid no-op updates by @nathantournant in https://github.com/DataDog/datadog-sync-cli/pull/783
### Added
* minimize-reads: allow --id-file state scoping for synthetics_tests by @nathantournant in https://github.com/DataDog/datadog-sync-cli/pull/784


**Full Changelog**: https://github.com/DataDog/datadog-sync-cli/compare/7.0.10...7.0.11

## 7.0.10 / 2026-12-15

### Fixed
* Avoid no-op updates for logs indexes and synthetics tests with self-referencing variables by @nathantournant in https://github.com/DataDog/datadog-sync-cli/pull/779
* monitors: remap RUM application ids in queries by @nathantournant in https://github.com/DataDog/datadog-sync-cli/pull/776
* Fail loudly when the destination pipeline list cannot be read by @nathantournant in https://github.com/DataDog/datadog-sync-cli/pull/777
### Added
* Log the changed attribute paths when a resource is updated by @nathantournant in https://github.com/DataDog/datadog-sync-cli/pull/778


**Full Changelog**: https://github.com/DataDog/datadog-sync-cli/compare/7.0.9...7.0.10

## 7.0.9 / 2026-12-11

### Fixed
* minimize-reads: scope bulk loads and skip unchanged cache writes by @nathantournant in https://github.com/DataDog/datadog-sync-cli/pull/773
### Added
* Stage synthetics binaries in the state bucket at import by @nathantournant in https://github.com/DataDog/datadog-sync-cli/pull/774


**Full Changelog**: https://github.com/DataDog/datadog-sync-cli/compare/7.0.8...7.0.9

## 7.0.8 / 2026-12-10

### Fixed
* Recognize already-matching metric percentile settings after declined toggles by @riyazsh in https://github.com/DataDog/datadog-sync-cli/pull/771
* Scope logs_restriction_queries state loads with --id-file by @nathantournant in https://github.com/DataDog/datadog-sync-cli/pull/768
* Scope logs_indexes state loads with --id-file by @nathantournant in https://github.com/DataDog/datadog-sync-cli/pull/769
### Changed
* Skip destination role and user listings that a sync run does not need by @nathantournant in https://github.com/DataDog/datadog-sync-cli/pull/767
* Look up destination roles by name and retry failing pages without shrinking them by @nathantournant in https://github.com/DataDog/datadog-sync-cli/pull/770


**Full Changelog**: https://github.com/DataDog/datadog-sync-cli/compare/7.0.7...7.0.8

## 7.0.7 / 2026-12-08

### Fixed
* Preserve simple-alert settings for grouped formula monitor variables by @riyazsh in https://github.com/DataDog/datadog-sync-cli/pull/765


**Full Changelog**: https://github.com/DataDog/datadog-sync-cli/compare/7.0.6...7.0.7

## 7.0.6 / 2026-12-08

### Fixed
* Format positional arguments in JSON log messages by @nathantournant in https://github.com/DataDog/datadog-sync-cli/pull/763
* Scope metric_percentiles state loads with --id-file by @nathantournant in https://github.com/DataDog/datadog-sync-cli/pull/762


**Full Changelog**: https://github.com/DataDog/datadog-sync-cli/compare/7.0.5...7.0.6

## 7.0.5 / 2026-12-07

### Fixed
* Fix shared mobile samples and query-grouped service-check monitors by @riyazsh in https://github.com/DataDog/datadog-sync-cli/pull/759
* Fix CI for fork pull requests by @riyazsh in https://github.com/DataDog/datadog-sync-cli/pull/760
* fix(monitors): restore query-grouped service-check monitors by @YousefHadder in https://github.com/DataDog/datadog-sync-cli/pull/751

## New Contributors
* @YousefHadder made their first contribution in https://github.com/DataDog/datadog-sync-cli/pull/751

**Full Changelog**: https://github.com/DataDog/datadog-sync-cli/compare/7.0.4...7.0.5

## 7.0.4 / 2026-12-07

### Fixed
* Preserve pagination offsets when reducing page size by @nathantournant in https://github.com/DataDog/datadog-sync-cli/pull/757
### Added
* Fail closed on incomplete destination role maps by @nathantournant in https://github.com/DataDog/datadog-sync-cli/pull/756

## New Contributors
* @AliDatadog made their first contribution in https://github.com/DataDog/datadog-sync-cli/pull/753

**Full Changelog**: https://github.com/DataDog/datadog-sync-cli/compare/7.0.3...7.0.4

## 7.0.3 / 2026-11-30

### Fixed
* Support batch-scoped users sync state by @nathantournant in https://github.com/DataDog/datadog-sync-cli/pull/754


**Full Changelog**: https://github.com/DataDog/datadog-sync-cli/compare/7.0.2...7.0.3

## 7.0.2 / 2026-11-13

### Fixed
* fix(dashboard_lists): drop host dashboards before syncing list members by @lbassin in https://github.com/DataDog/datadog-sync-cli/pull/747
* fix(dashboard_lists): stop duplicating lists when adding members fails by @lbassin in https://github.com/DataDog/datadog-sync-cli/pull/748
### Added
* feat(dashboards): add --sync-dashboards-with-missing-dependencies flag by @lbassin in https://github.com/DataDog/datadog-sync-cli/pull/745

## New Contributors
* @lbassin made their first contribution in https://github.com/DataDog/datadog-sync-cli/pull/745

**Full Changelog**: https://github.com/DataDog/datadog-sync-cli/compare/7.0.1...7.0.2

## 7.0.1 / 2026-10-20

### Changed
* Lower logs retention override minimum to 7 days by @michael-richey in https://github.com/DataDog/datadog-sync-cli/pull/739


**Full Changelog**: https://github.com/DataDog/datadog-sync-cli/compare/7.0.0...7.0.1

## 7.0.0 / 2026-09-28

### Fixed
* Clarify that import reads the source org into local state and writes to no org by @aaronherrmann in https://github.com/DataDog/datadog-sync-cli/pull/713
* fix(sensitive_data_scanner_rules): align description with linked standard pattern on write by @michael-richey in https://github.com/DataDog/datadog-sync-cli/pull/726
### Added
* Emit a terminal NDJSON summary event for --json runs (2/5) by @aaronherrmann in https://github.com/DataDog/datadog-sync-cli/pull/709
* Add --read-only, --non-interactive, and --yes root flags (3/5) by @aaronherrmann in https://github.com/DataDog/datadog-sync-cli/pull/710
* Add repeatable --resource/--worker-limit, --no-<flag> negations, and --filter-file (4/5) by @aaronherrmann in https://github.com/DataDog/datadog-sync-cli/pull/711
* Add offline schema and completions commands and categorized help (5/5) by @aaronherrmann in https://github.com/DataDog/datadog-sync-cli/pull/712
### Changed
* Return deterministic exit codes and structured error events from the CLI (1/5) by @aaronherrmann in https://github.com/DataDog/datadog-sync-cli/pull/708

## New Contributors
* @aaronherrmann made their first contribution in https://github.com/DataDog/datadog-sync-cli/pull/708

**Full Changelog**: https://github.com/DataDog/datadog-sync-cli/compare/6.3.0...7.0.0

## 6.3.0 / 2026-09-23

### Fixed
* fix: reconcile state.destination on skip-without-write outcomes by @michael-richey in https://github.com/DataDog/datadog-sync-cli/pull/705


**Full Changelog**: https://github.com/DataDog/datadog-sync-cli/compare/6.2.0...6.3.0

## 6.2.0 / 2026-09-23

### Added
* feat: add --alter-logs-indexes-retention-days flag by @michael-richey in https://github.com/DataDog/datadog-sync-cli/pull/703


**Full Changelog**: https://github.com/DataDog/datadog-sync-cli/compare/6.1.0...6.2.0

## 6.1.0 / 2026-09-17

### Changed
* fix(slo): probe destination metrics before creating metric SLOs by @michael-richey in https://github.com/DataDog/datadog-sync-cli/pull/695
* fix(metric_percentiles): probe destination metric before toggle by @michael-richey in https://github.com/DataDog/datadog-sync-cli/pull/696


**Full Changelog**: https://github.com/DataDog/datadog-sync-cli/compare/6.0.0...6.1.0

## 6.0.0 / 2026-09-09

### Changed
* metric_percentiles: move to a documented public API for managing percentiles by @chuck in https://github.com/DataDog/datadog-sync-cli/pull/691

## New Contributors
* @chuck made their first contribution in https://github.com/DataDog/datadog-sync-cli/pull/691

**Full Changelog**: https://github.com/DataDog/datadog-sync-cli/compare/5.2.0...6.0.0

## 5.2.0 / 2026-09-01

### Added
* feat(id-file): support dashboards in import and sync state loading by @michael-richey in https://github.com/DataDog/datadog-sync-cli/pull/686


**Full Changelog**: https://github.com/DataDog/datadog-sync-cli/compare/5.1.0...5.2.0

## 5.1.0 / 2026-08-31

### Fixed
* Repair metric tag config metadata type conflicts by @riyazsh in https://github.com/DataDog/datadog-sync-cli/pull/681
* Fix powerpack dependency ID remapping by @riyazsh in https://github.com/DataDog/datadog-sync-cli/pull/682
* Skip integration dashboards in dashboard lists by @riyazsh in https://github.com/DataDog/datadog-sync-cli/pull/683


**Full Changelog**: https://github.com/DataDog/datadog-sync-cli/compare/5.0.0...5.1.0

## 5.0.0 / 2026-08-28

### Changed
* fix(import): classify and budget transient fetch failures by @michael-richey in https://github.com/DataDog/datadog-sync-cli/pull/678


**Full Changelog**: https://github.com/DataDog/datadog-sync-cli/compare/4.23.0...5.0.0

## 4.23.0 / 2026-08-27

### Fixed
* fix(notebooks): sanitize 400-rejecting time/sort payloads without mutating state by @michael-richey in https://github.com/DataDog/datadog-sync-cli/pull/676
* Fix metric metadata bootstrap and sync edge cases by @riyazsh in https://github.com/DataDog/datadog-sync-cli/pull/677


**Full Changelog**: https://github.com/DataDog/datadog-sync-cli/compare/4.22.0...4.23.0

## 4.22.0 / 2026-08-26

### Fixed
* Handle metric tag configuration destination conflicts by @riyazsh in https://github.com/DataDog/datadog-sync-cli/pull/669
### Added
* feat(monitors): skip monitors with restricted roles by @riyazsh in https://github.com/DataDog/datadog-sync-cli/pull/672


**Full Changelog**: https://github.com/DataDog/datadog-sync-cli/compare/4.21.0...4.22.0

## 4.21.0 / 2026-08-13

### Fixed
* fix: preserve recurring downtime cadence by @michael-richey in https://github.com/DataDog/datadog-sync-cli/pull/664
### Added
* feat(logs_indexes): allow flex retention override by @michael-richey in https://github.com/DataDog/datadog-sync-cli/pull/665


**Full Changelog**: https://github.com/DataDog/datadog-sync-cli/compare/4.20.2...4.21.0

## 4.20.2 / 2026-08-07

### Fixed
* Fix ID-targeted state load dropping resources with regex-escaped filter values by @michael-richey in https://github.com/DataDog/datadog-sync-cli/pull/660


**Full Changelog**: https://github.com/DataDog/datadog-sync-cli/compare/4.20.0...4.20.2

## 4.20.1 / 2026-08-06

### Fixed
* Fix ID-targeted state load dropping resources with regex-escaped filter values by @michael-richey in https://github.com/DataDog/datadog-sync-cli/pull/660


**Full Changelog**: https://github.com/DataDog/datadog-sync-cli/compare/4.20.0...4.20.1

## 4.20.0 / 2026-08-05

### Fixed
* fix(synthetics_tests): remap mobile test principals under options.bindings by @michael-richey in https://github.com/DataDog/datadog-sync-cli/pull/658


**Full Changelog**: https://github.com/DataDog/datadog-sync-cli/compare/4.19.0...4.20.0

## 4.19.0 / 2026-08-04

### Fixed
* fix(downtime_schedules): reconcile destination conflicts by @michael-richey in https://github.com/DataDog/datadog-sync-cli/pull/656


**Full Changelog**: https://github.com/DataDog/datadog-sync-cli/compare/4.18.0...4.19.0

## 4.18.0 / 2026-07-30

### Fixed
* fix(config): allow --minimize-reads type-scoped mode with --cleanup by @riyazsh in https://github.com/DataDog/datadog-sync-cli/pull/653


**Full Changelog**: https://github.com/DataDog/datadog-sync-cli/compare/4.17.0...4.18.0

## 4.17.0 / 2026-07-30

### Fixed
* fix(slo_corrections): strip null-valued mutually-exclusive fields before POST by @riyazsh in https://github.com/DataDog/datadog-sync-cli/pull/649
* fix(spans_metrics): fall back to update on 409 during create by @riyazsh in https://github.com/DataDog/datadog-sync-cli/pull/650
* fix(state): delete stale per-record cache files on dump_state by @riyazsh in https://github.com/DataDog/datadog-sync-cli/pull/651


**Full Changelog**: https://github.com/DataDog/datadog-sync-cli/compare/4.16.0...4.17.0

## 4.16.0 / 2026-07-27

### Fixed
* feat(users): create service-account users via the service_accounts endpoint by @michael-richey in https://github.com/DataDog/datadog-sync-cli/pull/644
* feat(users): backfill destination email via a second PATCH when handle differs by @michael-richey in https://github.com/DataDog/datadog-sync-cli/pull/645
### Added
* feat(sync): extend --id-file to source state-load ID-targeting under --minimize-reads by @riyazsh in https://github.com/DataDog/datadog-sync-cli/pull/646
### Removed
* Remove --use-v1-user-api flag and v1 user-creation path by @michael-richey in https://github.com/DataDog/datadog-sync-cli/pull/640


**Full Changelog**: https://github.com/DataDog/datadog-sync-cli/compare/4.14.0...4.16.0

## 4.14.0 / 2026-07-20

### Added
* feat(users): preserve handles and role assignments via v1 by @michael-richey in https://github.com/DataDog/datadog-sync-cli/pull/635


**Full Changelog**: https://github.com/DataDog/datadog-sync-cli/compare/4.13.0...4.14.0

## 4.13.0 / 2026-07-15

### Fixed
* fix(monitors): drop notify_by=["*"] when query has no by-group clause by @riyazsh in https://github.com/DataDog/datadog-sync-cli/pull/625
* fix(downtime_schedules): rewrite past `end` on create path by @riyazsh in https://github.com/DataDog/datadog-sync-cli/pull/626
* fix(sensitive_data_scanner_rules): align name with linked standard pattern on write by @riyazsh in https://github.com/DataDog/datadog-sync-cli/pull/627
* fix(downtime_schedules): request `include=created_by` on source fetches by @riyazsh in https://github.com/DataDog/datadog-sync-cli/pull/628
* fix(metrics_metadata): skip distribution-typed metrics in update path by @riyazsh in https://github.com/DataDog/datadog-sync-cli/pull/633
### Added
* feat: --drop-unresolvable-principals flag + drop-aware connection scaffolding (1/4) by @michael-richey in https://github.com/DataDog/datadog-sync-cli/pull/629


**Full Changelog**: https://github.com/DataDog/datadog-sync-cli/compare/4.12.0...4.13.0

## 4.12.0 / 2026-07-13

### Fixed
* fix(roles): surface source ids on sync failure + paginated-list truncation by @riyazsh in https://github.com/DataDog/datadog-sync-cli/pull/614
* Port restriction_policy remap to synthetics_tests by @riyazsh in https://github.com/DataDog/datadog-sync-cli/pull/616
* Filter metrics_metadata by destination-existence by @riyazsh in https://github.com/DataDog/datadog-sync-cli/pull/617
* fix(monitors): apply schema migrations for custom_schedule and warning_recovery by @riyazsh in https://github.com/DataDog/datadog-sync-cli/pull/619
* fix(dashboards): clone on read-only PUT conflict; skip unmodified suggested presets by @riyazsh in https://github.com/DataDog/datadog-sync-cli/pull/621
### Added
* feat(sync): --refresh-destination-state-before-apply flag by @riyazsh in https://github.com/DataDog/datadog-sync-cli/pull/618
* feat(sync): per-resource-type worker cap via --max-workers-per-type by @riyazsh in https://github.com/DataDog/datadog-sync-cli/pull/623
### Changed
* Scope current_user lookup to policy-carrying resources by @riyazsh in https://github.com/DataDog/datadog-sync-cli/pull/622


**Full Changelog**: https://github.com/DataDog/datadog-sync-cli/compare/4.11.0...4.12.0

## 4.11.0 / 2026-07-09

### Added
* feat(http): support HTTP proxy via --http-client-trust-env (HAMR-393) by @nathantournant in https://github.com/DataDog/datadog-sync-cli/pull/615


**Full Changelog**: https://github.com/DataDog/datadog-sync-cli/compare/4.10.0...4.11.0

## 4.10.0 / 2026-07-07

### Fixed
* fix(logs_pipelines): skip update on read-only integration pipelines by @riyazsh in https://github.com/DataDog/datadog-sync-cli/pull/604
* fix(metric_percentiles): use PATCH percentiles/{enable,disable} endpoints by @riyazsh in https://github.com/DataDog/datadog-sync-cli/pull/602
* fix(sorter): skip transitive dep-only nodes not in --resources by @riyazsh in https://github.com/DataDog/datadog-sync-cli/pull/610
### Added
* [HAMR-392] feat(monitors): per-type concurrency cap, overload backoff, error logging by @riyazsh in https://github.com/DataDog/datadog-sync-cli/pull/603
### Changed
* feat(sync): add --force-missing-dependencies to import command by @michael-richey in https://github.com/DataDog/datadog-sync-cli/pull/550


**Full Changelog**: https://github.com/DataDog/datadog-sync-cli/compare/4.9.0...4.10.0

## 4.9.0 / 2026-06-11

### Fixed
* fix(http): apply per-read socket timeout to bound body-stall hangs by @nathantournant in https://github.com/DataDog/datadog-sync-cli/pull/590
* Add support for Synthetics Private Locations for DDR in dd-sync-cli by @melkouri in https://github.com/DataDog/datadog-sync-cli/pull/526
### Added
* feat(id-file): enable authn_mappings + team_memberships by @michael-richey in https://github.com/DataDog/datadog-sync-cli/pull/594


**Full Changelog**: https://github.com/DataDog/datadog-sync-cli/compare/4.8.1...4.9.0

## 4.8.1 / 2026-06-03

### Added
* feat(sync_report): emit failure_class on ResourceOutcome for HTTP errors by @nathantournant in https://github.com/DataDog/datadog-sync-cli/pull/587


**Full Changelog**: https://github.com/DataDog/datadog-sync-cli/compare/4.8.0...4.8.1

## 4.8.0 / 2026-06-02

### Fixed
* fix(notebooks): surface exception type on empty-message failures by @nathantournant in https://github.com/DataDog/datadog-sync-cli/pull/581
* fix(host_tags): skip 404 "Host doesn't exist" instead of failing the resource by @nathantournant in https://github.com/DataDog/datadog-sync-cli/pull/582


**Full Changelog**: https://github.com/DataDog/datadog-sync-cli/compare/4.7.0...4.8.0

## 4.7.0 / 2026-05-26

### Added
* feat: add --destination-logs-intake-url flag by @michael-richey in https://github.com/DataDog/datadog-sync-cli/pull/579


**Full Changelog**: https://github.com/DataDog/datadog-sync-cli/compare/4.6.0...4.7.0

## 4.6.0 / 2026-05-22

### Fixed
* fix(roles): reconcile source state when destination silently drops permissions by @nathantournant in https://github.com/DataDog/datadog-sync-cli/pull/572
* Make TaggingConfig.add_default_tags idempotent by @nathantournant in https://github.com/DataDog/datadog-sync-cli/pull/571


**Full Changelog**: https://github.com/DataDog/datadog-sync-cli/compare/4.5.0...4.6.0

## 4.5.0 / 2026-05-21

### Added
* fix(sync): log ResourceConnectionError at ERROR with missing-connections detail by @michael-richey in https://github.com/DataDog/datadog-sync-cli/pull/565
### Changed
* feat(notebooks): lightweight LIST + per-id GET by @riyazsh in https://github.com/DataDog/datadog-sync-cli/pull/567


**Full Changelog**: https://github.com/DataDog/datadog-sync-cli/compare/4.4.0...4.5.0

## 4.4.0 / 2026-05-15

### Fixed
* fix(roles): guard built-in Datadog roles from create and update by @michael-richey in https://github.com/DataDog/datadog-sync-cli/pull/562
* fix(synthetics_global_variables): key on (name, type) to resolve 409 conflict by @michael-richey in https://github.com/DataDog/datadog-sync-cli/pull/564


**Full Changelog**: https://github.com/DataDog/datadog-sync-cli/compare/4.3.0...4.4.0

## 4.3.0 / 2026-05-13

### Added
* feat(storage): add list_filenames, delete, delete_many primitives by @michael-richey in https://github.com/DataDog/datadog-sync-cli/pull/553
* feat(state): add compute_stale_files and delete_stale_files helpers by @michael-richey in https://github.com/DataDog/datadog-sync-cli/pull/554
* feat(cli): add prune command for orphaned state-file cleanup by @michael-richey in https://github.com/DataDog/datadog-sync-cli/pull/555
* feat(import): add ImportState + --skip-state-load flag for write-only import by @riyazsh in https://github.com/DataDog/datadog-sync-cli/pull/560


**Full Changelog**: https://github.com/DataDog/datadog-sync-cli/compare/4.2.0...4.3.0

## 4.2.0 / 2026-05-11

### Fixed
* Fixing rum sync by @michael-richey in https://github.com/DataDog/datadog-sync-cli/pull/552
### Added
* feat(import): add --id-file for ID-targeted monitor import by @riyazsh in https://github.com/DataDog/datadog-sync-cli/pull/557
* feat(state): `compute_stale_files` and `delete_stale_files` helpers on `State` — internal API supporting an upcoming `prune` command.
* feat(cli): new `prune` command for deleting orphaned per-resource state files when source resources are removed upstream. Requires `--resource-per-file` and explicit `--resources`. Supports `--dry-run`, `--force`, and `--json` modes.
### Changed
* refactor(cli): extract --force-missing-dependencies into its own option group by @michael-richey in https://github.com/DataDog/datadog-sync-cli/pull/549
* Exclude new field for now by @michael-richey in https://github.com/DataDog/datadog-sync-cli/pull/556

## New Contributors
* @riyazsh made their first contribution in https://github.com/DataDog/datadog-sync-cli/pull/557

**Full Changelog**: https://github.com/DataDog/datadog-sync-cli/compare/4.1.0...4.2.0

## 4.1.0 / 2026-04-27

### Fixed
* fix(storage): standardize filename sanitization across all backends by @michael-richey in https://github.com/DataDog/datadog-sync-cli/pull/543
* fix(sync): bulk-load synthetics_tests for full-scan lookups in minimize-reads mode by @michael-richey in https://github.com/DataDog/datadog-sync-cli/pull/547
### Added
* feat(sync): add --minimize-reads with type-scoped storage loading by @michael-richey in https://github.com/DataDog/datadog-sync-cli/pull/544
### Changed
* feat(sync): add ID-targeted loading and per-dependency lazy loading by @michael-richey in https://github.com/DataDog/datadog-sync-cli/pull/545


**Full Changelog**: https://github.com/DataDog/datadog-sync-cli/compare/4.0.1...4.1.0

## 4.0.1 / 2026-04-22

### Fixed
* fix: handle org: principal remapping failure in restriction_policies [DRALLSTSBX-49] by @michael-richey in https://github.com/DataDog/datadog-sync-cli/pull/540
* feat: remap restriction_policy principals in monitors connect_id [DRALLSTSBX-49] by @michael-richey in https://github.com/DataDog/datadog-sync-cli/pull/541


**Full Changelog**: https://github.com/DataDog/datadog-sync-cli/compare/4.0.0...4.0.1

## 4.0.0 / 2026-04-20

### Changed
* feat: add map_existing_resources infrastructure by @michael-richey in https://github.com/DataDog/datadog-sync-cli/pull/527
* feat: migrate logs_indexes, metric_tag_configurations, synthetics_global_variables, teams, users to map_existing_resources by @michael-richey in https://github.com/DataDog/datadog-sync-cli/pull/528
* feat: migrate logs_metrics, roles, security_monitoring_rules, team_memberships to map_existing_resources by @michael-richey in https://github.com/DataDog/datadog-sync-cli/pull/538
### Fixed
* fix: skip custom check monitors missing options/groupby at sync time by @michael-richey in https://github.com/DataDog/datadog-sync-cli/pull/539
* fix: skip metric SLOs missing .as_count() modifier at sync time by @michael-richey in https://github.com/DataDog/datadog-sync-cli/pull/534
* fix: skip SDS rules with missing standard patterns; strip null included_keywords by @michael-richey in https://github.com/DataDog/datadog-sync-cli/pull/535


**Full Changelog**: https://github.com/DataDog/datadog-sync-cli/compare/3.2.0...4.0.0

## 3.2.0 / 2026-04-14

### Changed
* perf: filter resources before building dependency graph by @michael-richey in https://github.com/DataDog/datadog-sync-cli/pull/524


**Full Changelog**: https://github.com/DataDog/datadog-sync-cli/compare/3.1.5...3.2.0

## 3.1.5 / 2026-04-08

### Fixed
* Add logic to replicate file content of Synthetics Tests with file uploads by @melkouri in https://github.com/DataDog/datadog-sync-cli/pull/477
### Added
* fix: include endpoint path in paginated request error log by @michael-richey in https://github.com/DataDog/datadog-sync-cli/pull/506
### Changed
* perf: move filter check before deepcopy in _apply_resource_cb by @michael-richey in https://github.com/DataDog/datadog-sync-cli/pull/518

## New Contributors
* @hazrac made their first contribution in https://github.com/DataDog/datadog-sync-cli/pull/502
* @gh-worker-campaigns-3e9aa4[bot] made their first contribution in https://github.com/DataDog/datadog-sync-cli/pull/505

**Full Changelog**: https://github.com/DataDog/datadog-sync-cli/compare/3.1.0...3.1.5

## 3.1.4 / 2026-04-07

### Fixed
* Add logic to replicate file content of Synthetics Tests with file uploads by @melkouri in https://github.com/DataDog/datadog-sync-cli/pull/477
### Added
* fix: include endpoint path in paginated request error log by @michael-richey in https://github.com/DataDog/datadog-sync-cli/pull/506

## New Contributors
* @hazrac made their first contribution in https://github.com/DataDog/datadog-sync-cli/pull/502
* @gh-worker-campaigns-3e9aa4[bot] made their first contribution in https://github.com/DataDog/datadog-sync-cli/pull/505

**Full Changelog**: https://github.com/DataDog/datadog-sync-cli/compare/3.1.0...3.1.4

## 3.1.3 / 2026-04-07

### Fixed
* Add logic to replicate file content of Synthetics Tests with file uploads by @melkouri in https://github.com/DataDog/datadog-sync-cli/pull/477
### Added
* fix: include endpoint path in paginated request error log by @michael-richey in https://github.com/DataDog/datadog-sync-cli/pull/506

## New Contributors
* @hazrac made their first contribution in https://github.com/DataDog/datadog-sync-cli/pull/502
* @gh-worker-campaigns-3e9aa4[bot] made their first contribution in https://github.com/DataDog/datadog-sync-cli/pull/505

**Full Changelog**: https://github.com/DataDog/datadog-sync-cli/compare/3.1.0...3.1.3

## 3.1.2 / 2026-04-07

### Fixed
* Add logic to replicate file content of Synthetics Tests with file uploads by @melkouri in https://github.com/DataDog/datadog-sync-cli/pull/477
### Added
* fix: include endpoint path in paginated request error log by @michael-richey in https://github.com/DataDog/datadog-sync-cli/pull/506

## New Contributors
* @hazrac made their first contribution in https://github.com/DataDog/datadog-sync-cli/pull/502
* @gh-worker-campaigns-3e9aa4[bot] made their first contribution in https://github.com/DataDog/datadog-sync-cli/pull/505

**Full Changelog**: https://github.com/DataDog/datadog-sync-cli/compare/3.1.0...3.1.2

## 3.1.1 / 2026-04-06

### Fixed
* Add logic to replicate file content of Synthetics Tests with file uploads by @melkouri in https://github.com/DataDog/datadog-sync-cli/pull/477
### Added
* fix: include endpoint path in paginated request error log by @michael-richey in https://github.com/DataDog/datadog-sync-cli/pull/506

## New Contributors
* @hazrac made their first contribution in https://github.com/DataDog/datadog-sync-cli/pull/502
* @gh-worker-campaigns-3e9aa4[bot] made their first contribution in https://github.com/DataDog/datadog-sync-cli/pull/505

**Full Changelog**: https://github.com/DataDog/datadog-sync-cli/compare/3.1.0...3.1.1

## 3.1.0 / 2026-03-27

### Fixed
* Support Synthetics Test Suites by @melkouri in https://github.com/DataDog/datadog-sync-cli/pull/478
* Fix Rum sessions in synthetics browser tests by @melkouri in https://github.com/DataDog/datadog-sync-cli/pull/483
* fix: handle GCS stale generation and NotFound during state loading by @michael-richey in https://github.com/DataDog/datadog-sync-cli/pull/499
### Added
* NDJSON stack 1/4: ResourceOutcome model, shared writer, --json flag, and outcome emission by @nathantournant in https://github.com/DataDog/datadog-sync-cli/pull/484
* NDJSON stack 2/4: Log class NDJSON mode by @nathantournant in https://github.com/DataDog/datadog-sync-cli/pull/489
* NDJSON stack 3/4: Wire emit_json into Log and disable progress bar by @nathantournant in https://github.com/DataDog/datadog-sync-cli/pull/486

## New Contributors
* @moezein0 made their first contribution in https://github.com/DataDog/datadog-sync-cli/pull/488

**Full Changelog**: https://github.com/DataDog/datadog-sync-cli/compare/3.0.3...3.1.0

## 3.0.3 / 2026-03-17

### Fixed
* Add support for Synthetics Network tests by @melkouri in https://github.com/DataDog/datadog-sync-cli/pull/473
* The users api endpoint was modified with a uuid by @michael-richey in https://github.com/DataDog/datadog-sync-cli/pull/475


**Full Changelog**: https://github.com/DataDog/datadog-sync-cli/compare/3.0.2...3.0.3

## 3.0.2 / 2026-03-09

### Fixed
* Obfuscated variables with public_id @melkouriin https://github.com/DataDog/datadog-sync-cli/pull/465
### Added
* Support for GCS and Azure buckets by @michael-richey in https://github.com/DataDog/datadog-sync-cli/pull/467


**Full Changelog**: https://github.com/DataDog/datadog-sync-cli/compare/3.0.1...3.0.2

## 3.0.1 / 2026-03-02

## New Contributors
* @melkouri made their first contribution in https://github.com/DataDog/datadog-sync-cli/pull/455

**Full Changelog**: https://github.com/DataDog/datadog-sync-cli/compare/3.0.0...3.0.1

## 3.0.0 / 2026-02-18

### Fixed
* New field in staging that isn't supported yet by @michael-richey in https://github.com/DataDog/datadog-sync-cli/pull/451
### Changed
* feat(SYNTH-24202): set synthetics tests as paused by default and manage dr metadata during sync by @aletournel in https://github.com/DataDog/datadog-sync-cli/pull/447

## New Contributors
* @aletournel made their first contribution in https://github.com/DataDog/datadog-sync-cli/pull/447
* @campaigner-prod[bot] made their first contribution in https://github.com/DataDog/datadog-sync-cli/pull/449

**Full Changelog**: https://github.com/DataDog/datadog-sync-cli/compare/2.1.4...3.0.0

## 2.1.4 / 2026-02-05

### Fixed
* Exclude assets field from monitors by @michael-richey in https://github.com/DataDog/datadog-sync-cli/pull/438
* topological order for deletes by @michael-richey in https://github.com/DataDog/datadog-sync-cli/pull/439
### Added
* Add more logging for JWT debugging by @michael-richey in https://github.com/DataDog/datadog-sync-cli/pull/446


**Full Changelog**: https://github.com/DataDog/datadog-sync-cli/compare/2.1.3...2.1.4

## 2.1.3 / 2026-01-13

### Added
* Use JWTs with sync-cli by @michael-richey in https://github.com/DataDog/datadog-sync-cli/pull/434


**Full Changelog**: https://github.com/DataDog/datadog-sync-cli/compare/2.1.2...2.1.3

## 2.1.2 / 2026-01-07

### Fixed
* Allow lockout when creating restriction policies by @michael-richey in https://github.com/DataDog/datadog-sync-cli/pull/432


**Full Changelog**: https://github.com/DataDog/datadog-sync-cli/compare/2.1.1...2.1.2

## 2.1.1 / 2026-01-05

### Fixed
* Paging for when there's more than 1000 resources by @michael-richey in https://github.com/DataDog/datadog-sync-cli/pull/426


**Full Changelog**: https://github.com/DataDog/datadog-sync-cli/compare/2.1.0...2.1.1

## 2.1.0 / 2025-12-01

### Added
* Michael.richey/allow partial permissions by @michael-richey in https://github.com/DataDog/datadog-sync-cli/pull/421


**Full Changelog**: https://github.com/DataDog/datadog-sync-cli/compare/2.0.10...2.1.0

## 2.0.10 / 2025-11-26

### Fixed
* Allow users without names by @michael-richey in https://github.com/DataDog/datadog-sync-cli/pull/418


**Full Changelog**: https://github.com/DataDog/datadog-sync-cli/compare/2.0.9...2.0.10

## 2.0.9 / 2025-11-24

### Added
* First pass at skipping certs by @michael-richey in https://github.com/DataDog/datadog-sync-cli/pull/416


**Full Changelog**: https://github.com/DataDog/datadog-sync-cli/compare/2.0.8...2.0.9

## 2.0.8 / 2025-11-13

### Changed
* Allow other types of AWS auth by @michael-richey in https://github.com/DataDog/datadog-sync-cli/pull/412


**Full Changelog**: https://github.com/DataDog/datadog-sync-cli/compare/2.0.7...2.0.8

## 2.0.7 / 2025-11-11

### Added
* Add a flag for showing the progress bar by @michael-richey in https://github.com/DataDog/datadog-sync-cli/pull/407
* Deal w/ new field in the public API by @michael-richey in https://github.com/DataDog/datadog-sync-cli/pull/410


**Full Changelog**: https://github.com/DataDog/datadog-sync-cli/compare/2.0.6...2.0.7

## 2.0.6 / 2025-11-04


**Full Changelog**: https://github.com/DataDog/datadog-sync-cli/compare/2.0.5...2.0.6

## 2.0.5 / 2025-11-04


**Full Changelog**: https://github.com/DataDog/datadog-sync-cli/compare/2.0.4...2.0.5

## 2.0.4 / 2025-10-24

### Fixed
* Fix Issue 399, hand edited composite query id replacements by @michael-richey in https://github.com/DataDog/datadog-sync-cli/pull/400

## New Contributors
* @dependabot[bot] made their first contribution in https://github.com/DataDog/datadog-sync-cli/pull/372

**Full Changelog**: https://github.com/DataDog/datadog-sync-cli/compare/2.0.3...2.0.4

## 2.0.3 / 2025-10-22

### Changed
* Changed synthetics test resource by @michael-richey in https://github.com/DataDog/datadog-sync-cli/pull/389
* Added hard retry limit by @michael-richey in https://github.com/DataDog/datadog-sync-cli/pull/379
* Change the retry error condition by @michael-richey in https://github.com/DataDog/datadog-sync-cli/pull/380
* Fixes for migrations of resources by @michael-richey in https://github.com/DataDog/datadog-sync-cli/pull/384
* Skip resources that we don't have permissions to by @michael-richey in https://github.com/DataDog/datadog-sync-cli/pull/395
* Fix some problems with connected resources by @michael-richey in https://github.com/DataDog/datadog-sync-cli/pull/396
* Security updates by @michael-richey in https://github.com/DataDog/datadog-sync-cli/pull/394

## New Contributors
* @drichards-87 made their first contribution in https://github.com/DataDog/datadog-sync-cli/pull/385

**Full Changelog**: https://github.com/DataDog/datadog-sync-cli/compare/2.0.2...2.0.3

## 2.0.2 / 2025-08-18

### Fixed
* Fix an error with a paging endpoint by @michael-richey in https://github.com/DataDog/datadog-sync-cli/pull/364
* Fix remaining calc if there's an error by @michael-richey in https://github.com/DataDog/datadog-sync-cli/pull/365

## New Contributors
* @xopham made their first contribution in https://github.com/DataDog/datadog-sync-cli/pull/362

**Full Changelog**: https://github.com/DataDog/datadog-sync-cli/compare/2.0.1...2.0.2

## 2.0.1 / 2025-07-22

### Changed
* Changed Docker base image by @michael-richey in https://github.com/DataDog/datadog-sync-cli/pull/356


**Full Changelog**: https://github.com/DataDog/datadog-sync-cli/compare/2.0.0...2.0.1

## 2.0.0 / 2025-07-21

### Fixed
* Fix for skipping resource connections and API changes. This is a breaking change because the behavior of `--skip-failed-resource-connections` is now correct and users may have been working around it by passing in the incorrect value by @michael-richey in https://github.com/DataDog/datadog-sync-cli/pull/354


**Full Changelog**: https://github.com/DataDog/datadog-sync-cli/compare/1.4.6...2.0.0

## 1.4.6 / 2025-06-17

### Fixed
* Fix log pipelines resource requests by @michael-richey in https://github.com/DataDog/datadog-sync-cli/pull/351


**Full Changelog**: https://github.com/DataDog/datadog-sync-cli/compare/1.4.5...1.4.6

## 1.4.5 / 2025-05-30

### Fixed
* Fix from PR337 to resolve AWS prefix issue by @michael-richey in https://github.com/DataDog/datadog-sync-cli/pull/349


**Full Changelog**: https://github.com/DataDog/datadog-sync-cli/compare/1.4.4...1.4.5

## 1.4.4 / 2025-05-21

### Fixed

* Fix team membership paging by @michael-richey in https://github.com/DataDog/datadog-sync-cli/pull/347


**Full Changelog**: https://github.com/DataDog/datadog-sync-cli/compare/1.4.3...1.4.4

## 1.4.3 / 2025-05-09

### Fixed
* Support migration of log indexes without Flex tier by @k4ji in https://github.com/DataDog/datadog-sync-cli/pull/333
* Pin the pytest-recording library to resolve a windows build issue by @michael-richey in https://github.com/DataDog/datadog-sync-cli/pull/344
### Added
* Adding more python versions to testing by @michael-richey in https://github.com/DataDog/datadog-sync-cli/pull/326
* Michael.richey/team members by @michael-richey in https://github.com/DataDog/datadog-sync-cli/pull/336
* Produce an arm64 image by @michael-richey in https://github.com/DataDog/datadog-sync-cli/pull/319
### Changed
* Changes to make the tests run more reliably by @michael-richey in https://github.com/DataDog/datadog-sync-cli/pull/325
* Narrow the scope of DDR checking based on the command by @michael-richey in https://github.com/DataDog/datadog-sync-cli/pull/335
* Split resource files into multiple files by @michael-richey in https://github.com/DataDog/datadog-sync-cli/pull/339
* Tests updated to be more independent and test multiple files by @michael-richey in https://github.com/DataDog/datadog-sync-cli/pull/341

## New Contributors
* @k4ji made their first contribution in https://github.com/DataDog/datadog-sync-cli/pull/334

**Full Changelog**: https://github.com/DataDog/datadog-sync-cli/compare/1.4.2...1.4.3

## 1.4.2 / 2025-02-13

### Fixed
* Fixed the dashboard synchronization by @michael-richey in https://github.com/DataDog/datadog-sync-cli/pull/321


**Full Changelog**: https://github.com/DataDog/datadog-sync-cli/compare/1.4.1...1.4.2

## 1.4.1 / 2025-02-12

### Fixed
* Add pagination support for downtime_schedules by @skarimo in https://github.com/DataDog/datadog-sync-cli/pull/314

## New Contributors
* @mateo-villa made their first contribution in https://github.com/DataDog/datadog-sync-cli/pull/315

**Full Changelog**: https://github.com/DataDog/datadog-sync-cli/compare/1.4.0...1.4.1

## 1.4.0 / 2025-01-13

### Fixed
* Fixed the security monitoring rules since the API has changed by @michael-richey in https://github.com/DataDog/datadog-sync-cli/pull/311
* Fixed log pipelines for new non-nullable fields and meta by @michael-richey in https://github.com/DataDog/datadog-sync-cli/pull/312
### Added
* Added support for writing to an S3 bucket by @michael-richey in https://github.com/DataDog/datadog-sync-cli/pull/310


**Full Changelog**: https://github.com/DataDog/datadog-sync-cli/compare/1.3.0...1.4.0

## 1.3.0 / 2024-12-12

### Fixed
* Fixed a bug with sending metrics by @michael-richey in https://github.com/DataDog/datadog-sync-cli/pull/307


**Full Changelog**: https://github.com/DataDog/datadog-sync-cli/compare/1.2.0...1.3.0

## 1.2.0 / 2024-12-10

### Fixed
* Remove `public_id` from synthetics sub step by @skarimo in https://github.com/DataDog/datadog-sync-cli/pull/302
### Added
* Add metric to mark when a command starts by @michael-richey in https://github.com/DataDog/datadog-sync-cli/pull/300
* Add a reset command to remove destination resources by @michael-richey in https://github.com/DataDog/datadog-sync-cli/pull/293
* Add security rules as a resource by @michael-richey in https://github.com/DataDog/datadog-sync-cli/pull/304
### Changed
* Cleanup logging by @michael-richey in https://github.com/DataDog/datadog-sync-cli/pull/303


**Full Changelog**: https://github.com/DataDog/datadog-sync-cli/compare/1.1.1...1.2.0

## 1.1.1 / 2024-11-04

### Fixed
* Fix bugs found in tests that relate to API changes by @michael-richey in https://github.com/DataDog/datadog-sync-cli/pull/298


**Full Changelog**: https://github.com/DataDog/datadog-sync-cli/compare/1.1.0...1.1.1

## 1.1.0 / 2024-10-30

### Fixed
* Fix subdomain for integration log pipelines by @michael-richey in https://github.com/DataDog/datadog-sync-cli/pull/296
### Added
* Allow the resources directories to be passed in by @michael-richey in https://github.com/DataDog/datadog-sync-cli/pull/292


**Full Changelog**: https://github.com/DataDog/datadog-sync-cli/compare/1.0.0...1.1.0

## 1.0.0 / 2024-10-07

### Changed
* Check DDR status in order to run by @michael-richey in https://github.com/DataDog/datadog-sync-cli/pull/289
* Change the default value of `--create-global-downtime` by @michael-richey in https://github.com/DataDog/datadog-sync-cli/pull/290


**Full Changelog**: https://github.com/DataDog/datadog-sync-cli/compare/0.13.0...1.0.0

## 0.13.0 / 2024-09-27

### Fixed
* Update browser test variables ID by @romainberger in https://github.com/DataDog/datadog-sync-cli/pull/276
### Added
* Inject resource context into logs by @skarimo in https://github.com/DataDog/datadog-sync-cli/pull/282
* Add support for SDS resources by @skarimo in https://github.com/DataDog/datadog-sync-cli/pull/284
* Add support for logs_archives resource by @skarimo in https://github.com/DataDog/datadog-sync-cli/pull/270
* Add observability metrics to sync-cli by @michael-richey in https://github.com/DataDog/datadog-sync-cli/pull/283

## New Contributors
* @romainberger made their first contribution in https://github.com/DataDog/datadog-sync-cli/pull/276
* @jack-edmonds-dd made their first contribution in https://github.com/DataDog/datadog-sync-cli/pull/277

**Full Changelog**: https://github.com/DataDog/datadog-sync-cli/compare/0.12.2...0.13.0

## 0.12.2 / 2024-09-10

### Changed
* Copy the trigger logic for building the artifacts to building and publishing the docker image by @michael-richey in https://github.com/DataDog/datadog-sync-cli/pull/279


**Full Changelog**: https://github.com/DataDog/datadog-sync-cli/compare/0.12.1...0.12.2

## 0.12.1 / 2024-09-06

### Added
* HAMR-179 Build the Docker image and push it to GitHub's registry by @michael-richey in https://github.com/DataDog/datadog-sync-cli/pull/274


**Full Changelog**: https://github.com/DataDog/datadog-sync-cli/compare/0.12.0...0.12.1

## 0.12.0 / 2024-09-05

### Fixed
* HAMR-179 Add pyproject.toml to fix docker build by @michael-richey in https://github.com/DataDog/datadog-sync-cli/pull/271
### Added
* Add support for `authn_mappings` by @skarimo in https://github.com/DataDog/datadog-sync-cli/pull/255
### Changed
* Add support for dedicated storage handler by @skarimo in https://github.com/DataDog/datadog-sync-cli/pull/265
* Remove percentile filter in `metric_percentile` by @skarimo in https://github.com/DataDog/datadog-sync-cli/pull/266

## New Contributors
* @michael-richey made their first contribution in https://github.com/DataDog/datadog-sync-cli/pull/271

**Full Changelog**: https://github.com/DataDog/datadog-sync-cli/compare/0.11.0...0.12.0

## 0.11.0 / 2024-06-27

### Fixed
* Fix endless process spawn when "frozen" by @skarimo in https://github.com/DataDog/datadog-sync-cli/pull/259
### Changed
* Use `certifi` certs by default by @skarimo in https://github.com/DataDog/datadog-sync-cli/pull/258


**Full Changelog**: https://github.com/DataDog/datadog-sync-cli/compare/0.10.0...0.11.0

## 0.10.0 / 2024-06-24

### Fixed
* Handle complex source queries for Logs integration pipeline syncing by @skarimo in https://github.com/DataDog/datadog-sync-cli/pull/247
* Ensure only valid indexes are imported for `logs_indexes_order` by @skarimo in https://github.com/DataDog/datadog-sync-cli/pull/246
* Ensure clean exit on invalid keys by @skarimo in https://github.com/DataDog/datadog-sync-cli/pull/250
* Cleanup deprecation function and remove dead fn call by @skarimo in https://github.com/DataDog/datadog-sync-cli/pull/252
### Added
* [APITL-856] Add support for logs-indexes-order by @skarimo in https://github.com/DataDog/datadog-sync-cli/pull/238
* [APITL-862] Add support for moving index to end of order list during deletion by @skarimo in https://github.com/DataDog/datadog-sync-cli/pull/233
* [APITL-855] Add support for enabling logs integration pipelines by @skarimo in https://github.com/DataDog/datadog-sync-cli/pull/237
* Add support for Powerpacks by @skarimo in https://github.com/DataDog/datadog-sync-cli/pull/245
* Add support for metrics metadata syncing by @skarimo in https://github.com/DataDog/datadog-sync-cli/pull/249
* Add support for metric percentiles syncing by @skarimo in https://github.com/DataDog/datadog-sync-cli/pull/251
* Handle invalid integration pipelines by @skarimo in https://github.com/DataDog/datadog-sync-cli/pull/254


**Full Changelog**: https://github.com/DataDog/datadog-sync-cli/compare/0.9.3...0.10.0

## 0.9.3 / 2024-05-02

### Fixed
* Fix logs index creation request by @skarimo in https://github.com/DataDog/datadog-sync-cli/pull/243


**Full Changelog**: https://github.com/DataDog/datadog-sync-cli/compare/0.9.2...0.9.3

## 0.9.2 / 2024-04-29

### Fixed
* Make sure `Lock` object is initialized in the same event loop by @skarimo in https://github.com/DataDog/datadog-sync-cli/pull/241


**Full Changelog**: https://github.com/DataDog/datadog-sync-cli/compare/0.9.1...0.9.2

## 0.9.1 / 2024-04-25

### Fixed
* Ensure we dump synced resources before exiting when interupted by @skarimo in https://github.com/DataDog/datadog-sync-cli/pull/232
* Acquire lock before filter by @skarimo in https://github.com/DataDog/datadog-sync-cli/pull/239
### Added
* Add support for UrlObject by @skarimo in https://github.com/DataDog/datadog-sync-cli/pull/234


**Full Changelog**: https://github.com/DataDog/datadog-sync-cli/compare/0.9.0...0.9.1

## 0.9.0 / 2024-04-24

### Fixed
* Move permission retrieval into import step by @skarimo in https://github.com/DataDog/datadog-sync-cli/pull/210
* Handle when import `id` is changed during dependency resolution by @skarimo in https://github.com/DataDog/datadog-sync-cli/pull/220
### Added
* Handle host remapping in get call by @skarimo in https://github.com/DataDog/datadog-sync-cli/pull/206
* Add support for `restricted_roles` connection in synthetics private location by @skarimo in https://github.com/DataDog/datadog-sync-cli/pull/209
* Refactor abstract methods so they are not called directly by @skarimo in https://github.com/DataDog/datadog-sync-cli/pull/207
* Add support for teams by @skarimo in https://github.com/DataDog/datadog-sync-cli/pull/214
* Inject default tags to supported resources by @skarimo in https://github.com/DataDog/datadog-sync-cli/pull/211
* Add support for `restriction_policies` by @skarimo in https://github.com/DataDog/datadog-sync-cli/pull/213
* Add progress bar for get_resources and debug logging for paginated requests by @skarimo in https://github.com/DataDog/datadog-sync-cli/pull/230
* Ensure progress bar is continuously updated by @skarimo in https://github.com/DataDog/datadog-sync-cli/pull/231
### Changed
* Migrate ThreadPoolUsage to `asyncio` by @skarimo in https://github.com/DataDog/datadog-sync-cli/pull/222
* Update dependencies by @skarimo in https://github.com/DataDog/datadog-sync-cli/pull/229

## New Contributors
* @tim-chaplin-dd made their first contribution in https://github.com/DataDog/datadog-sync-cli/pull/223

**Full Changelog**: https://github.com/DataDog/datadog-sync-cli/compare/0.8.0...0.9.0

## 0.8.0 / 2024-01-10

### Fixed
* Minor fix for the User Resource and correction in find_attr by @aldrickdev in https://github.com/DataDog/datadog-sync-cli/pull/196
* Fix `downtime_schedule` one time schedule syncing by @aldrickdev in https://github.com/DataDog/datadog-sync-cli/pull/197
* Adds the editor attribute to the exclude  by @aldrickdev in https://github.com/DataDog/datadog-sync-cli/pull/198
### Added
* Added support for the "Not" Operator by @aldrickdev in https://github.com/DataDog/datadog-sync-cli/pull/195

## New Contributors
* @aldrickdev made their first contribution in https://github.com/DataDog/datadog-sync-cli/pull/196

**Full Changelog**: https://github.com/DataDog/datadog-sync-cli/compare/0.7.0...0.8.0

## 0.7.0 / 2023-11-14

### Fixed
* Pin `setuptools_scm` to < 8 by @skarimo in https://github.com/DataDog/datadog-sync-cli/pull/184
* Pass all keyword/ arguments to avoid panics with `setuptools_scm` > 8 by @skarimo in https://github.com/DataDog/datadog-sync-cli/pull/187
### Added
* Add `downtime_schedules` resource and deprecate `downtimes` by @skarimo in https://github.com/DataDog/datadog-sync-cli/pull/192

## New Contributors
* @alai97 made their first contribution in https://github.com/DataDog/datadog-sync-cli/pull/190

**Full Changelog**: https://github.com/DataDog/datadog-sync-cli/compare/0.6.1...0.7.0

## 0.6.1 / 2023-09-19

### Fixed
* Fix monitors ID resolution and add support for new `burn_rate` SLO queries by @skarimo in https://github.com/DataDog/datadog-sync-cli/pull/182


**Full Changelog**: https://github.com/DataDog/datadog-sync-cli/compare/0.6.0...0.6.1

## 0.6.0 / 2023-09-18

### Added
* Add new `logs_pipelines` resource and deprecate `logs_custom_pipelines` by @skarimo in https://github.com/DataDog/datadog-sync-cli/pull/176
* Add support for `logs_pipelines_order` resource by @skarimo in https://github.com/DataDog/datadog-sync-cli/pull/179


**Full Changelog**: https://github.com/DataDog/datadog-sync-cli/compare/0.5.1...0.6.0

## 0.5.1 / 2023-09-13

### Fixed
* Bump PyInstaller and add tests by @skarimo in https://github.com/DataDog/datadog-sync-cli/pull/174


**Full Changelog**: https://github.com/DataDog/datadog-sync-cli/compare/0.5.0...0.5.1

## 0.5.0 / 2023-08-24

### Added
* Add support for paginated monitors by @skarimo in https://github.com/DataDog/datadog-sync-cli/pull/167


**Full Changelog**: https://github.com/DataDog/datadog-sync-cli/compare/0.4.2...0.5.0

## 0.4.2 / 2023-08-23

### Fixed
* Dump synthetics private location config data on create by @skarimo in https://github.com/DataDog/datadog-sync-cli/pull/164


**Full Changelog**: https://github.com/DataDog/datadog-sync-cli/compare/0.4.1...0.4.2

## 0.4.1 / 2023-07-17
The release contents are same as `v0.4.0`. It includes the executables missing from version `v0.4.0`

Note: This release also drops the prefix `v` from release tag.

**Full Changelog**: https://github.com/DataDog/datadog-sync-cli/compare/v0.3.1...0.4.1

## 0.4.0 / 2023-07-17

### Added
* Add filtering support to sync command by @skarimo in https://github.com/DataDog/datadog-sync-cli/pull/147
* Add support for syncing slo alert monitors by @skarimo in https://github.com/DataDog/datadog-sync-cli/pull/149
* Add support for `restricted_roles` in synthetics and add additional readOnly fields by @skarimo in https://github.com/DataDog/datadog-sync-cli/pull/153
### Changed
* Switch to use `scm_version` versioning by @skarimo in https://github.com/DataDog/datadog-sync-cli/pull/148

## New Contributors
* @abbasalizaidi made their first contribution in https://github.com/DataDog/datadog-sync-cli/pull/151

**Full Changelog**: https://github.com/DataDog/datadog-sync-cli/compare/v0.3.1...v0.4.0

## 0.3.1 / 2023-06-27

### Fixed
* Bump python base image in Dockerfile by @skarimo in https://github.com/DataDog/datadog-sync-cli/pull/139
* Import `exit` before usage by @skarimo in https://github.com/DataDog/datadog-sync-cli/pull/142


**Full Changelog**: https://github.com/DataDog/datadog-sync-cli/compare/v0.3.0...v0.3.1

## 0.3.0 / 2023-05-17

### Added
* Make request timeout configurable by @skarimo in https://github.com/DataDog/datadog-sync-cli/pull/136


**Full Changelog**: https://github.com/DataDog/datadog-sync-cli/compare/v0.2.0...v0.3.0

## 0.2.0 / 2023-05-09

### Fixed
* Fix syncing synthetics_tests with global variables by @skarimo in https://github.com/DataDog/datadog-sync-cli/pull/128
* Cleanup and update typing by @skarimo in https://github.com/DataDog/datadog-sync-cli/pull/129
* Fixes for `roles` and `synthetics_test` resources by @skarimo in https://github.com/DataDog/datadog-sync-cli/pull/130
### Added
* Add support for `spans_metrics` resource by @skarimo in https://github.com/DataDog/datadog-sync-cli/pull/131
### Changed
* Add formal sync order by @skarimo in https://github.com/DataDog/datadog-sync-cli/pull/115

## New Contributors
* @nkzou made their first contribution in https://github.com/DataDog/datadog-sync-cli/pull/125

**Full Changelog**: https://github.com/DataDog/datadog-sync-cli/compare/v0.1.0...v0.2.0

## 0.1.0 / 2023-03-21

* [Added] Initial beta release of the datadog-sync cli tool

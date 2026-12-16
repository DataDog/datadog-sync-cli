# datadog-sync-cli
Datadog cli tool to sync resources across organizations.

# Table of Contents
- [Quick Start](#quick-start)
- [Purpose](#purpose)
- [Installing](#installing)
  - [Installing from source](#installing-from-source)
  - [Installing from Releases](#installing-from-releases)
    - [MacOS and Linux](#macos-and-linux)
    - [Windows](#windows)
  - [Using docker and building the image](#using-docker-and-building-the-image)
  - [Using a personal access token](#using-a-personal-access-token)
    - [Set the environment variables](#set-the-environment-variables)
    - [Build the docker image](#build-the-docker-image)
    - [Run the commands](#run-the-commands)
- [Usage](#usage)
  - [API URL](#api-url)
  - [Filtering](#filtering)
    - [Top resources level filtering](#top-resources-level-filtering)
    - [Per resource level filtering](#per-resource-level-filtering)
      - [SubString and ExactMatch Deprecation](#substring-and-exactmatch-deprecation)
  - [Config file](#config-file)
  - [Cleanup flag](#cleanup-flag)
  - [Verify DDR Status Flag](#verify-ddr-status-flag)
  - [Sync dashboards with missing dependencies flag](#sync-dashboards-with-missing-dependencies-flag)
  - [State Files](#state-files)
  - [Supported resources](#supported-resources)
  - [Scripting and agent integration](#scripting-and-agent-integration)
    - [Discovering the CLI schema](#discovering-the-cli-schema)
    - [Safety flags](#safety-flags)
    - [Exit codes](#exit-codes)
    - [NDJSON event stream](#ndjson-event-stream)
    - [Shell completions](#shell-completions)
    - [Piping output](#piping-output)
- [Best practices](#best-practices)

## Quick Start

See [Installing](#installing) section for guides on how to install and setup the tool.

Run the `import` command to read the specified resources from the source organization and store them locally into JSON files in the directory `resources/source`. `import` does not create, update, or delete resources in any Datadog organization; only `sync`, `migrate`, and `reset` do. By default it still sends sync-cli usage metrics; pass `--no-send-metrics` or the root `--read-only` flag to turn them off.

Then, you can run the `sync` command which will use the stored files from previous `import` command (unless `--force-missing-dependencies` flag is passed) to create/modify the resources on the destination organization. The pushed resources are saved in the directory `resources/destination`.

The `migrate` command will run an `import` followed immediately by a `sync`.

The `reset` command will delete resources at the destination; however, by default it backs up those resources first and fails if it cannot. You can (but probably shouldn't) skip the backup by using the `--do-not-backup` flag.

The `prune` command deletes per-resource state files (in `resources/source/` and `resources/destination/`) for resources that are no longer present in the source organization. It is intended for use with `--resource-per-file` mode, where deleted upstream resources otherwise leave orphaned files on disk indefinitely. `prune` requires explicit `--resources` and refuses to run with `--filters` set. Supports `--dry-run` to preview deletions and `--force` to skip the interactive confirmation.

*Note*: The tool uses the `resources` directory as the source of truth for determining what resources need to be created and modified. Hence, this directory should not be removed or corrupted.

**Example Usage**

Set credentials as environment variables rather than command-line flags. Flags remain supported for every credential option, but flag values are visible in process listings (e.g. `ps`) and can be written to shell history, so the environment variable form is the recommended default:

```bash
export DD_SOURCE_API_KEY="..."
export DD_SOURCE_APP_KEY="..."
export DD_SOURCE_API_URL="https://api.datadoghq.com"
export DD_DESTINATION_API_KEY="..."
export DD_DESTINATION_APP_KEY="..."
export DD_DESTINATION_API_URL="https://api.datadoghq.eu"

# Import resources from parent organization and store them locally
$ datadog-sync import

> 2024-03-14 14:53:54,280 - INFO - Starting import...
> ...
> 2024-03-14 15:00:46,100 - INFO - Finished import

# diffs previews the mutations that sync would make, without writing to the destination organization
$ datadog-sync diffs

> 2024-03-14 15:46:22,014 - INFO - Starting diffs...
> ...
> 2024-03-14 14:51:15,379 - INFO - Finished diffs

# Sync the resources to the child organization from locally stored files and save the output locally
$ datadog-sync sync

> 2024-03-14 14:55:56,535 - INFO - Starting sync...
> ...
> 2024-03-14 14:56:00,797 - INFO - Finished sync: 1 successes, 0 errors
```

## Purpose

The purpose of the datadog-sync-cli package is to provide an easy way to sync Datadog resources across Datadog organizations.

***Note:*** this tool does not, nor is intended, for migrating intake data such as **ingested** logs, metrics, etc.

The source organization will not be modified, but the destination organization will have resources created and updated by the `sync` command.

## Installing

### Installing from source

***Note:***: Instlling from source requires Python >= v3.9

1) Clone the project repo and CD into the directory `git clone https://github.com/DataDog/datadog-sync-cli.git; cd datadog-sync-cli`
2) Install datadog-sync-cli tool using pip `pip install .`
3) Invoke the cli tool using `datadog-sync <command> <options>`

### Installing from Releases

#### MacOS and Linux

1) Download the executable from the [Releases page](https://github.com/DataDog/datadog-sync-cli/releases)
2) Provide the executable with executable permission `chmod +x datadog-sync-cli-{system-name}-{machine-type}`
3) Move the executable to your bin directory `sudo mv datadog-sync-cli-{system-name}-{machine-type} /usr/local/bin/datadog-sync`
4) Invoke the CLI tool using `datadog-sync <command> <options>`

#### Windows

1) Download the executable with extension `.exe` from the [Releases page](https://github.com/DataDog/datadog-sync-cli/releases)
2) Add the directory containing the `exe` file to your [path](https://learn.microsoft.com/en-us/windows-server/administration/windows-commands/path)
3) Invoke the CLI tool in cmd/powershell using the file name and omitting the extension: `datadog-sync-cli-windows-amd64 <command> <options>`

### Using docker and building the image
1) Clone the project repo and CD into the directory `git clone https://github.com/DataDog/datadog-sync-cli.git; cd datadog-sync-cli`
2) Build the provided Dockerfile `docker build . -t datadog-sync`
3) Run the Docker image using entrypoint below:
```
docker run --rm -v <PATH_TO_WORKING_DIR>:/datadog-sync:rw \
  -e DD_SOURCE_API_KEY=<DATADOG_API_KEY> \
  -e DD_SOURCE_APP_KEY=<DATADOG_APP_KEY> \
  -e DD_SOURCE_API_URL=<DATADOG_API_URL> \
  -e DD_DESTINATION_API_KEY=<DATADOG_API_KEY> \
  -e DD_DESTINATION_APP_KEY=<DATADOG_APP_KEY> \
  -e DD_DESTINATION_API_URL=<DATADOG_API_URL> \
  datadog-sync:latest <command> <options>
```

The `docker run` command mounts a specified `<PATH_TO_WORKING_DIR>` working directory to the container.

### Using a personal access token

You can authenticate with Datadog personal access tokens (`ddpat_...`) instead of an API key and APP key pair.

#### Set the environment variables

Put each token in the APP key variable, and set the API key variable to any placeholder value:

```
export DD_SOURCE_API_KEY="unused"
export DD_SOURCE_APP_KEY="<source ddpat_ token>"
export DD_SOURCE_API_URL="https://api.datadoghq.com"
export DD_DESTINATION_API_KEY="unused"
export DD_DESTINATION_APP_KEY="<destination ddpat_ token>"
export DD_DESTINATION_API_URL="https://api.datadoghq.com"
```

Why the placeholder? sync-cli only sends `DD_*_APP_KEY` when `DD_*_API_KEY` is also set (see `build_config` in `datadog_sync/utils/configuration.py`). Without it, the log shows `No credentials provided` and most calls return `401 Unauthorized`. When a valid token is in the `dd-application-key` header, Datadog authenticates with the token alone and ignores `dd-api-key`, so any value works.

Export these variables in the same terminal where you run `docker run`. The `-e VAR` flags below only pass variables that are already exported in that shell.

#### Build the docker image

On macOS, the CLI installed directly doesn't work, so use the docker image. From the root of this repo, run:

```
docker build . -t datadog-sync
```

#### Run the commands

Run the full commands in this order. Replace `<PATH_TO_WORKING_DIR>` with the absolute path to the directory where sync-cli should store its state files (for example, `/Users/you/migration`):

```
docker run --rm -v <PATH_TO_WORKING_DIR>:/datadog-sync:rw \
  -e DD_SOURCE_API_KEY -e DD_SOURCE_APP_KEY -e DD_SOURCE_API_URL \
  -e DD_DESTINATION_API_KEY -e DD_DESTINATION_APP_KEY -e DD_DESTINATION_API_URL \
  datadog-sync:latest import --no-verify-ddr-status --no-validate --no-send-metrics

docker run --rm -v <PATH_TO_WORKING_DIR>:/datadog-sync:rw \
  -e DD_SOURCE_API_KEY -e DD_SOURCE_APP_KEY -e DD_SOURCE_API_URL \
  -e DD_DESTINATION_API_KEY -e DD_DESTINATION_APP_KEY -e DD_DESTINATION_API_URL \
  datadog-sync:latest diffs --no-verify-ddr-status --no-validate --no-send-metrics

docker run --rm -v <PATH_TO_WORKING_DIR>:/datadog-sync:rw \
  -e DD_SOURCE_API_KEY -e DD_SOURCE_APP_KEY -e DD_SOURCE_API_URL \
  -e DD_DESTINATION_API_KEY -e DD_DESTINATION_APP_KEY -e DD_DESTINATION_API_URL \
  datadog-sync:latest sync --no-verify-ddr-status --no-validate --no-send-metrics
```

Why the three extra flags:

- `--no-verify-ddr-status` skips the disaster-recovery safety check. Before using these commands, independently confirm that neither organization is in an ACTIVE or FAILOVER DDR state. Omit this flag when DDR verification works with your credentials so the CLI retains that protection.
- `--no-validate` skips the startup check against `/api/v1/validate`. That endpoint checks the API key, which is now a placeholder.
- `--no-send-metrics` turns off sync-cli's own usage metrics. They go to `/api/v2/series`, which needs a real API key.

A successful start logs `Source authentication: Using API Key + App Key` and `API Key present: True, App Key present: True`.


## Usage

#### API URL

Available URL's for the source and destination API URLs are:

- `https://api.datadoghq.com`
- `https://api.datadoghq.eu`
- `https://api.us5.datadoghq.com`
- `https://api.us3.datadoghq.com`
- `https://api.ddog-gov.com`
- `https://api.ap1.datadoghq.com`

For all available regions, see [Getting Started with Datadog Sites](https://docs.datadoghq.com/getting_started/site/).

#### Filtering

Filtering is done on two levels, at top resources level and per individual resource level using `--resources` and `--filter` respectively.

##### Top resources level filtering

By default all resources are imported, synced, etc. If you would like to perform actions on a specific top level resource, or subset of resources, use `--resources` option. For example, the command `datadog-sync import --resources="dashboard_lists,dashboards"` will import ALL dashboards and dashboard lists in your Datadog organization.

##### Per resource level filtering

Individual resources can be further filtered using the `--filter` flag. For example, the following command `datadog-sync import --resources="dashboards,dashboard_lists" --filter='Type=dashboard_lists;Name=name;Value=My custom list'`, will import ALL dashboards and ONLY dashboard lists with the `name` attribute equal to `My custom list`.

Filter option (`--filter`) accepts a string made up of `key=value` pairs separated by `;`.
```
--filter 'Type=<resource>;Name=<attribute_name>;Value=<attribute_value>;Operator=<operator>'
```
Available keys:

- `Type`: Resource such as Monitors, Dashboards, and more. [required]
- `Name`: Attribute key to filter on. This can be any attribute represented in dot notation (such as `attributes.user_count`). [required]
- `Value`: Regex to filter attribute value by. Note: special regex characters need to be escaped if filtering by raw string. [required]
- `Operator`: Available operators are below. All invalid operator's default to `ExactMatch`.
  - `Not`: Match not equal to `Value`.
  - `SubString` (*Deprecated*): Sub string matching. (This operator will be removed in future releases. See [SubString and ExactMatch Deprecation](#substring-and-exactmatch-deprecation)  section.)
  - `ExactMatch` (*Deprecated*): Exact string match. (This operator will be removed in future releases. See [SubString and ExactMatch Deprecation](#substring-and-exactmatch-deprecation)  section.)

By default, if multiple filters are passed for the same resource, `OR` logic is applied to the filters. This behavior can be adjusted using the `--filter-operator` option.

##### SubString and ExactMatch Deprecation

In future releases the `SubString` and `ExactMatch` Operator will be removed. This is because the `Value` key supports regex so both of these scenarios are covered by just writing the appropriate regex.  Below is an example:

Let's take the scenario where you would like to filter for monitors that have the `filter test` in the `name` attribute:

| Operator | Command |
| :-: | :-: |
| `SubString` | `--filter 'Type=monitors;Name=name;Value=filter test;Operator=SubString'` |
| Using `Value` | `--filter 'Type=monitors;Name=name;Value=.*filter test.*` |
| `ExactMatch` | `--filter 'Type=monitors;Name=name;Value=filter test;Operator=ExactMatch'` |
| Using `Value` | `--filter 'Type=monitors;Name=name;Value=^filter test$` |

#### Config file

A Custom config text file can be passed in place of options. 

This is an example config file:

```
# config

destination_api_url="https://api.datadoghq.eu"
destination_api_key="<API_KEY>"
destination_app_key="<APP_KEY>"
source_api_key="<API_KEY>"
source_app_key="<APP_KEY>"
source_api_url="https://api.datadoghq.com"
filter=["Type=Dashboards;Name=title;Value=Test screenboard", "Type=Monitors;Name=tags;Value=sync:true"]
```

Then, run: `datadog-sync import --config config`

#### Cleanup flag

The tools `sync` command provides a cleanup flag (`--cleanup`). Passing the cleanup flag will delete resources from the destination organization which have been removed from the source organization. The resources to be deleted are determined based on the difference between the state files of source and destination organization.

For example, `ResourceA` and `ResourceB` are imported and synced, followed by deleting `ResourceA` from the source organization. Running the `import` command will update the source organizations state file to only include `ResourceB`. The following `sync --cleanup=Force` command will now delete `ResourceA` from the destination organization.

#### Verify DDR status flag

By default all commands check the Datadog Disaster Recovery (DDR) status of both the source and destination organizations before running. This behavior is controlled by the boolean flag `--verify-ddr-status` or the environment variable `DD_VERIFY_DDR_STATUS`. 


#### Sync dashboards with missing dependencies flag

By default, the `sync`, `diffs` and `migrate` commands skip a dashboard when one of its widgets references a monitor (`alert_id`) or SLO (`slo_id`) that is absent from both the source and destination state (for example, because it was deleted or is not part of the synced resource set). Passing `--sync-dashboards-with-missing-dependencies` syncs those dashboards instead: the unresolved monitor/SLO IDs are kept unchanged, a warning is logged per dashboard, and the affected dashboard IDs are listed in the end-of-run sync summary. Dashboards referencing a missing powerpack are still skipped, since the Datadog API rejects them. This flag only affects dashboards; it is off by default and is unrelated to `--skip-failed-resource-connections` and `--drop-unresolvable-principals`.

#### Running behind an HTTP proxy

By default the tool's HTTP client ignores the environment and talks to Datadog directly. To run it behind a proxy, set `--http-client-trust-env true` (or the environment variable `DD_HTTP_CLIENT_TRUST_ENV=true`). When enabled, the underlying HTTP client honors the standard `HTTP_PROXY`, `HTTPS_PROXY`, and `NO_PROXY` environment variables, as well as credentials from `.netrc`. This option is off by default. Note that when enabled, the configured proxy can observe all Datadog API traffic — including the `DD-API-KEY`, `DD-APPLICATION-KEY`, or JWT headers if it terminates TLS — and `.netrc` credentials may be automatically attached for matching hosts, so only enable this for a proxy you trust.


#### State files

By default, a `resources` directory is generated in the current working directory of the user. This directory contains `json` mapping of resources between the source and destination organization. To avoid duplication and loss of mapping, this directory should be retained between tool usage. To override these directories use the `--source-resources-path` and `--destination-resource-path`.

When running againts multiple destination organizations, a seperate working directory should be used to ensure seperation of data. 

#### Supported resources

| Resource                               | Description                                                          |
|----------------------------------------|----------------------------------------------------------------------|
| authn_mappings                         | Sync Datadog authn mappings.                                         |
| dashboard_lists                        | Sync Datadog dashboard lists.                                        |
| dashboards                             | Sync Datadog dashboards.                                             |
| downtime_schedules                     | Sync Datadog downtimes.                                              |
| downtimes (**deprecated**)             | Sync Datadog downtimes.                                              |
| host_tags                              | Sync Datadog host tags.                                              |
| logs_archives                          | Sync Datadog logs archives. Requires GCP, Azure, or AWS integration. |
| logs_archives_order                    | Sync Datadog logs archives order.                                    |
| logs_custom_pipelines (**deprecated**) | Sync Datadog logs custom pipelines.                                  |
| logs_indexes                           | Sync Datadog logs indexes.                                           |
| logs_indexes_order                     | Sync Datadog logs indexes order.                                     |
| logs_metrics                           | Sync Datadog logs metrics.                                           |
| logs_pipelines                         | Sync Datadog logs OOTB integration and custom pipelines.             |
| logs_pipelines_order                   | Sync Datadog logs pipelines order.                                   |
| logs_restriction_queries               | Sync Datadog logs restriction queries.                               |
| metric_percentiles                     | Sync Datadog metric percentiles.                                     |
| metric_tag_configurations              | Sync Datadog metric tags configurations.                             |
| metrics_metadata                       | Sync Datadog metric metadata.                                        |
| monitors                               | Sync Datadog monitors.                                               |
| notebooks                              | Sync Datadog notebooks.                                              |
| powerpacks                             | Sync Datadog powerpacks.                                             |
| restriction_policies                   | Sync Datadog restriction policies.                                   |
| roles                                  | Sync Datadog roles.                                                  |
| sensitive_data_scanner_groups          | Sync SDS groups                                                      |
| sensitive_data_scanner_groups_order    | Sync SDS groups order                                                |
| sensitive_data_scanner_rules           | Sync SDS rules                                                       |
| service_level_objectives               | Sync Datadog SLOs.                                                   |
| slo_corrections                        | Sync Datadog SLO corrections.                                        |
| spans_metrics                          | Sync Datadog spans metrics.                                          |
| synthetics_global_variables            | Sync Datadog synthetic global variables.                             |
| synthetics_private_locations           | Sync Datadog Synthetics Private Locations. See [DDR guide](docs/synthetics-private-locations.md). |
| synthetics_tests                       | Sync Datadog synthetic tests.                                        |
| teams                                  | Sync Datadog teams (excluding permissions).                          |
| team_memberships                       | Sync Datadog team memberships.                                       |
| users                                  | Sync Datadog users.                                                  |

***Note:*** `logs_custom_pipelines` resource has been deprecated in favor of `logs_pipelines` resource which supports both logs OOTB integration and custom pipelines. To migrate to the new resource, rename the existing state files from `logs_custom_pipelines.json` to `logs_pipelines.json` for both source and destination files.

#### Scripting and agent integration

The CLI exposes a machine-readable contract intended for scripts and automated (agent) callers, in addition to its interactive, human-facing behavior. This contract is stable across runs: output, help text, confirmation prompts, and safety checks never change based on whether the caller is detected to be a human or an automated agent.

##### Discovering the CLI schema

`datadog-sync schema` prints a JSON description of every command's options (flags, types, defaults, whether a value is sensitive, required/conflicting options, and env var names) without making any network calls or reading local state:

```
datadog-sync schema --compact
datadog-sync schema sync
```

`--compact` omits help text and produces single-line JSON; passing a command name limits the output to that command instead of the full CLI.

##### Safety flags

Three root-level flags let a script constrain what an invocation is allowed to do, regardless of which subcommand is used:

- `--read-only` rejects any command capable of writing to Datadog APIs before it runs.
- `--non-interactive` rejects any invocation that would otherwise prompt for confirmation.
- `--yes` answers destructive confirmation prompts affirmatively instead of prompting.

```
datadog-sync --read-only diffs ...
datadog-sync --non-interactive --yes reset ...
```

##### Opt-in user role membership removal

By default, user synchronization only adds role memberships. For `sync` and `migrate`,
`--user-role-removal-mode=off|dry-run|apply` (default `off`) can also remove extra
memberships in destination roles tracked by sync state. Destination-only roles are
retained. Users must be selected in `--resources`; dependency-only users and `diffs`
do not activate removal.

Preview first, inspect the logged destination user/role IDs and cap decision, then
explicitly opt in to apply with the same selection and percentage:

```sh
datadog-sync sync --resources users --user-role-removal-mode=dry-run
datadog-sync sync --resources users --user-role-removal-mode=apply
```

`--user-role-removal-max-percent` is an integer from 0 to 100, default **5**. Before
any removal, the tool plans the full selected existing user population after filters
and ID scoping, including unchanged and handle-matched existing users but excluding
new creates. The cap is `floor(selected existing users × percentage / 100)` distinct
affected users, not memberships: at 5%, 19 users allow zero, 20 allow one, and 216
allow ten. This cap is **per invocation**, not aggregated across CLI processes.
An exceeded cap or incomplete/invalid membership plan blocks all removals and exits
with status 1, including in `dry-run`; ordinary attribute updates and additions may
still proceed. **Dry-run previews removals only, not ordinary sync writes.**

Planning uses fresh destination user detail reads. Apply rechecks memberships after
additions, can only shrink the frozen removal candidates, and never removes a final
role. Empty desired roles, unmapped original source roles, failed additions, or a
failed/invalid recheck prevent that user's removals. Confirmed operations and fresh
memberships are retained in state; failed deletions remain for retry. Reads and
deletes are not atomic against concurrent external changes, so a race remains;
avoid concurrent membership edits during apply. These options do not delete users
or roles, and do not change release or deployment behavior.

##### Exit codes

| Exit code | Meaning |
| :-: | :-- |
| `0` | Success |
| `1` | Runtime failure |
| `2` | Invalid usage (bad arguments/options) |
| `130` | Interrupted (e.g. Ctrl-C, or aborted confirmation) |

##### NDJSON event stream

Passing `--json` (or setting the `DD_SYNC_JSON` environment variable) switches output to newline-delimited JSON, with one event per line. There are four event types: `outcome` (a per-resource result), `log` (a log line), `error` (a command-level failure), and `summary` (the invocation's final result, including `status`, `counts`, `duration_ms`, and `exit_code`). Every invocation emits exactly one terminal event (`summary` or `error`), regardless of how it succeeds or fails, so a script can reliably wait for a single terminating line to know the invocation is complete.

##### Shell completions

`datadog-sync completions` prints a shell-specific completion script generated from the CLI's own option metadata:

```
datadog-sync completions bash > ~/.local/share/bash-completion/completions/datadog-sync
datadog-sync completions zsh > "${fpath[1]}/_datadog-sync"
datadog-sync completions fish > ~/.config/fish/completions/datadog-sync.fish
```

##### Piping output

On Unix, the CLI restores default `SIGPIPE` handling at process start, so piping into a command that closes the stream early (e.g. `datadog-sync sync --json | head`) terminates cleanly instead of printing a `BrokenPipeError` traceback.

## Best practices

Many Datadog resources are interdependent. For example, some Datadog resource can reference `roles` and `dashboards`, which includes widgets that may use Monitors or Synthetics data. The datadog-sync tool syncs these resources in order to ensure dependencies are not broken.

If importing/syncing subset of resources, users should ensure that dependent resources are imported and synced as well.

See [Supported resources](#supported-resources) section below for potential resource dependencies.

| Resource                               | Dependencies                                                     |
|----------------------------------------|------------------------------------------------------------------|
| authn_mappings                         | roles, teams                                                     |
| dashboard_lists                        | dashboards                                                       |
| dashboards                             | monitors, roles, powerpacks, service_level_objectives            |
| downtime_schedules                     | monitors                                                         |
| downtimes (**deprecated**)             | monitors                                                         |
| host_tags                              | -                                                                |
| logs_archives                          | - (Requires manual setup of AWS, GCP or Azure integration)       |
| logs_archives_order                    | logs_archives                                                    |
| logs_custom_pipelines (**deprecated**) | -                                                                |
| logs_indexes                           | -                                                                |
| logs_indexes_order                     | logs_indexes                                                     |
| logs_metrics                           | -                                                                |
| logs_pipelines                         | -                                                                |
| logs_pipelines_order                   | logs_pipelines                                                   |
| logs_restriction_queries               | roles                                                            |
| metric_percentiles                     | -                                                                |
| metric_tag_configurations              | -                                                                |
| metrics_metadata                       | -                                                                |
| monitors                               | roles, rum_applications, service_level_objectives                |
| notebooks                              | -                                                                |
| powerpacks                             | monitors, service_level_objectives                               |
| restriction_policies                   | dashboards, service_level_objectives, notebooks, users, roles    |
| roles                                  | -                                                                |
| sensitive_data_scanner_groups          | -                                                                |
| sensitive_data_scanner_groups_order    | sensitive_data_scanner_groups                                    |
| sensitive_data_scanner_rules           | sensitive_data_scanner_groups                                    |
| service_level_objectives               | monitors, synthetics_tests                                       |
| slo_corrections                        | service_level_objectives                                         |
| spans_metrics                          | -                                                                |
| synthetics_global_variables            | synthetics_tests                                                 |
| synthetics_private_locations           | -                                                                |
| synthetics_tests                       | synthetics_global_variables, roles                               |
| teams                                  | -                                                                |
| team_memberships                       | teams, users                                                     |
| users                                  | roles                                                            |

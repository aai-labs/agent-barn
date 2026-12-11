# Changelog

All notable changes to Agent Barn are recorded here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and releases follow
[Semantic Versioning](https://semver.org/spec/v2.0.0.html).

Agent Barn is the open-source control plane for AI agents on your own Kubernetes
infrastructure. Each entry below is a `vX.Y.Z` git tag that pins the API and UI
images as one deployable bundle; the Helm charts and the Hermes and OpenClaw
runtime images keep their own versions, as
[the release rules](docs/guidelines/operations.md#versioning-and-releases)
describe. Every tag also has a GitHub Release with the same notes.

The repository's first commit is from 2026-04-22 and the first public tag,
`v0.1.0`, is from 2026-06-19. Versions `0.6` to `0.15` were never tagged: the
project moved from `0.5.1` to `0.16.0` when the public hosted deployment
shipped.

## How this file is kept

- A pull request that changes what someone can do with Agent Barn adds a line
  under `## [Unreleased]`, in the section that fits, written for the person using
  the product rather than the person reading the diff. Link the pull request.
- When a release is cut, the release manager renames `Unreleased` to the new
  version and date, opens a fresh `Unreleased`, and publishes that section as the
  GitHub Release body.
- `Internal` entries cover CI, tests, refactors and dependency bumps. They stay
  short because they do not change what the product does.

## [Unreleased]

### Added

- Nothing yet.

### Changed

- Nothing yet.

### Fixed

- Nothing yet.

## [0.29.0] - 2026-12-09

### Added

- Web Chat that stops for real, streams answers as they arrive, carries files and
  names its chats ([#467](https://github.com/aai-labs/agent-barn/pull/467)).
- An MCP endpoint, so Claude, Cursor and other AI apps work with your Agents over
  MCP and sign in as you ([#479](https://github.com/aai-labs/agent-barn/pull/479)).
- Organizations choose Agent storage sizes, and can move an Agent to a smaller
  size ([#434](https://github.com/aai-labs/agent-barn/pull/434)) ([#465](https://github.com/aai-labs/agent-barn/pull/465)).
- Activity review with the decision model for every Agent ([#435](https://github.com/aai-labs/agent-barn/pull/435)).
- A list view and filters on the Team page ([#475](https://github.com/aai-labs/agent-barn/pull/475)).
- Idle autostop: an Agent nobody has used for 7 days stops, with the window set per
  Organization and per platform ([#469](https://github.com/aai-labs/agent-barn/pull/469)).

### Changed

- Environment health shows how full each volume is ([#468](https://github.com/aai-labs/agent-barn/pull/468)).
- The Usage table follows the page's time filter, keeps opened rows open across
  period changes, and stays readable while a new period loads ([#462](https://github.com/aai-labs/agent-barn/pull/462)) ([#463](https://github.com/aai-labs/agent-barn/pull/463))
  ([#464](https://github.com/aai-labs/agent-barn/pull/464)).
- Playbook model pickers offer only models that can answer in JSON ([#461](https://github.com/aai-labs/agent-barn/pull/461)).
- OpenClaw bootstrap file limits are higher, and a cut `AGENTS.md` says so
  ([#426](https://github.com/aai-labs/agent-barn/pull/426)).

### Fixed

- Agent Memory recall dropped from about 14 seconds to about 2, so Agents stop
  answering without their memory ([#480](https://github.com/aai-labs/agent-barn/pull/480)).
- Hermes context compression is on, so long chat sessions keep working ([#478](https://github.com/aai-labs/agent-barn/pull/478)).
- A Hermes cron run's message is its final response, not a missing-tool complaint
  ([#466](https://github.com/aai-labs/agent-barn/pull/466)).
- Users are no longer logged out about 30 minutes after opening a second tab
  ([#471](https://github.com/aai-labs/agent-barn/pull/471)).
- Idle autostop counts only Last active, so a restart no longer keeps an idle Agent
  running ([#470](https://github.com/aai-labs/agent-barn/pull/470)).

## [0.28.0] - 2026-12-06

### Added

- Shared Transcripts: share a chat with an Agent as a public, read-only link, with
  paging, redacted emails and keys, and whole threads ([#450](https://github.com/aai-labs/agent-barn/pull/450)) ([#457](https://github.com/aai-labs/agent-barn/pull/457)) ([#459](https://github.com/aai-labs/agent-barn/pull/459)).
- Manage workflows through an Agent in Web Chat and Slack, with Slack Links,
  approval requests in Slack and Workflow Proposals ([#431](https://github.com/aai-labs/agent-barn/pull/431)) ([#432](https://github.com/aai-labs/agent-barn/pull/432)) ([#456](https://github.com/aai-labs/agent-barn/pull/456)).
- Slack users are linked to Members per workspace ([#433](https://github.com/aai-labs/agent-barn/pull/433)).
- Anomaly detection runs only where the platform, the Tier and the Organization
  allow it ([#455](https://github.com/aai-labs/agent-barn/pull/455)).

### Changed

- Chat waits for the Member's own confirmation before it creates a workflow or
  starts a run ([#445](https://github.com/aai-labs/agent-barn/pull/445)).

### Internal

- One Postgres and one Garage per API test run, and no containers for unit-only
  runs ([#453](https://github.com/aai-labs/agent-barn/pull/453)).
- Checks run alongside lint, UI end-to-end tests are split into eight shards, and
  UI lint is cached ([#458](https://github.com/aai-labs/agent-barn/pull/458)).
- `rebuild_running_agents` takes `--agent-id` ([#454](https://github.com/aai-labs/agent-barn/pull/454)).

## [0.27.1] - 2026-12-04

### Fixed

- The model-unavailable banner says the model was unavailable and that starting
  the Agent clears it ([#449](https://github.com/aai-labs/agent-barn/pull/449)).
- Scheduled jobs always keep Agent Barn's compulsory tools ([#451](https://github.com/aai-labs/agent-barn/pull/451)).

## [0.27.0] - 2026-12-03

### Added

- Approval steps in workflows: approve, request changes or reject between Agent
  steps ([#389](https://github.com/aai-labs/agent-barn/pull/389)).
- Agents answer on WhatsApp by linking a phone with a QR code ([#416](https://github.com/aai-labs/agent-barn/pull/416)).
- Organization and Agent MCP servers through the credential gateway ([#379](https://github.com/aai-labs/agent-barn/pull/379)).
- Every LLM provider is a card with its own models and prices in LiteLLM, with the
  deployment's OpenRouter key on top ([#405](https://github.com/aai-labs/agent-barn/pull/405)) ([#407](https://github.com/aai-labs/agent-barn/pull/407)).
- Platform Administrators choose which Organizations may use each LLM provider,
  which models Organizations may allow and hire on, and the platform default model
  from any provider with a key ([#413](https://github.com/aai-labs/agent-barn/pull/413)) ([#420](https://github.com/aai-labs/agent-barn/pull/420)) ([#436](https://github.com/aai-labs/agent-barn/pull/436)).
- Unusual Agent activity is detected, alerted to owners and admins, classified with
  the decision model, reviewed in an activity review, and quarantined on critical
  ([#387](https://github.com/aai-labs/agent-barn/pull/387)) ([#411](https://github.com/aai-labs/agent-barn/pull/411)) ([#418](https://github.com/aai-labs/agent-barn/pull/418)) ([#421](https://github.com/aai-labs/agent-barn/pull/421)).
- An Agent-only storage class setting ([#443](https://github.com/aai-labs/agent-barn/pull/443)).
- General Purpose agents work like coworkers ([#378](https://github.com/aai-labs/agent-barn/pull/378)).

### Changed

- A Platform Administrator can take a provider or model away; Agents that can no
  longer run it stop and say why ([#447](https://github.com/aai-labs/agent-barn/pull/447)).
- LiteLLM refuses any model an Agent is not meant to call ([#476](https://github.com/aai-labs/agent-barn/pull/476)).
- Platform Administrators can run decisions, Agent Memory and Playbook extraction
  on any connection open to all Organizations ([#441](https://github.com/aai-labs/agent-barn/pull/441)) ([#444](https://github.com/aai-labs/agent-barn/pull/444)).
- Environment health shows history, schedules, builds and idle Agents ([#375](https://github.com/aai-labs/agent-barn/pull/375)).
- Dashboard and list screens load faster: slimmer agent summaries, parallel reads,
  a larger sync thread pool, and Next.js response compression back on ([#438](https://github.com/aai-labs/agent-barn/pull/438))
  ([#400](https://github.com/aai-labs/agent-barn/pull/400)) ([#401](https://github.com/aai-labs/agent-barn/pull/401)) ([#402](https://github.com/aai-labs/agent-barn/pull/402)) ([#437](https://github.com/aai-labs/agent-barn/pull/437)).
- An open Agent's status stays current ([#422](https://github.com/aai-labs/agent-barn/pull/422)).
- Listen-in messages are screened by the decision model in shadow mode ([#442](https://github.com/aai-labs/agent-barn/pull/442)).
- Files can be attached in chat before download links are offered ([#385](https://github.com/aai-labs/agent-barn/pull/385)).

### Fixed

- Adding a Bot or Connection no longer times out: Agents stop in seconds while
  their pod boots ([#392](https://github.com/aai-labs/agent-barn/pull/392)).
- The Hermes gateway keeps its lock on `state.db` during observer polls ([#388](https://github.com/aai-labs/agent-barn/pull/388)).
- Cron sessions no longer fill Hermes Agent volumes ([#419](https://github.com/aai-labs/agent-barn/pull/419)).
- The session survives a token refresh that fails during an API outage ([#394](https://github.com/aai-labs/agent-barn/pull/394)).
- Cluster calls time out and log streams stay off the request pool ([#397](https://github.com/aai-labs/agent-barn/pull/397)).
- The API pod has a startup probe, so a slow start is not restarted ([#412](https://github.com/aai-labs/agent-barn/pull/412)).
- Isolated Custom API requests no longer fail with 502 for hosts with IPv6 records
  ([#406](https://github.com/aai-labs/agent-barn/pull/406)).
- A WhatsApp Link phone no longer saves a link with empty credentials ([#430](https://github.com/aai-labs/agent-barn/pull/430)).
- Jira and Confluence credentials cannot reach hosts outside Atlassian Cloud, and
  a wrong token type is explained ([#428](https://github.com/aai-labs/agent-barn/pull/428)) ([#424](https://github.com/aai-labs/agent-barn/pull/424)).
- Garage test containers are cleaned up ([#429](https://github.com/aai-labs/agent-barn/pull/429)).

## [0.26.0] - 2026-11-24

### Added

- Custom Slack: Hermes Agents chat on a client's self-hosted Slack ([#409](https://github.com/aai-labs/agent-barn/pull/409)).

## [0.25.0] - 2026-11-23

Promotion of `staging` to `main` with no product changes beyond `0.23.0`
([#408](https://github.com/aai-labs/agent-barn/pull/408)).

## [0.24.0] - 2026-11-23

Promotion of `staging` to `main` with no product changes beyond `0.23.0`
([#404](https://github.com/aai-labs/agent-barn/pull/404)).

## [0.23.0] - 2026-11-19

### Added

- Bots: several Hermes agents (personas) run inside one Parent Agent's pod, and
  Bots on OpenClaw Parent Agents through a multiplexed gateway ([#358](https://github.com/aai-labs/agent-barn/pull/358)) ([#369](https://github.com/aai-labs/agent-barn/pull/369)).
- Approve workflow commands live or after the session pauses ([#365](https://github.com/aai-labs/agent-barn/pull/365)).
- Agents report their own Tasks, keep a Task in progress across turns, and follow
  schedules while holding back unfinished Tasks; users see those Tasks
  ([#331](https://github.com/aai-labs/agent-barn/pull/331)) ([#347](https://github.com/aai-labs/agent-barn/pull/347)) ([#380](https://github.com/aai-labs/agent-barn/pull/380)) ([#383](https://github.com/aai-labs/agent-barn/pull/383)).
- Tiers with entitlements, holds, and Free as the trial ([#361](https://github.com/aai-labs/agent-barn/pull/361)).
- OpenRouter platform settings ([#374](https://github.com/aai-labs/agent-barn/pull/374)).
- A provider pool ([#382](https://github.com/aai-labs/agent-barn/pull/382)).
- A reusable decision model module ([#370](https://github.com/aai-labs/agent-barn/pull/370)).

### Fixed

- Hermes `state.db` growth is capped by pruning sessions older than 30 days
  ([#381](https://github.com/aai-labs/agent-barn/pull/381)).

### Internal

- Artifact file-delivery instructions are shorter ([#371](https://github.com/aai-labs/agent-barn/pull/371)).
- Staging resource quota pressure eased ([#359](https://github.com/aai-labs/agent-barn/pull/359)).

## [0.22.0] - 2026-11-11

### Added

- Per-Agent sync ([#336](https://github.com/aai-labs/agent-barn/pull/336)).
- Scheduled snapshots of running Agents, with a rolling window ([#339](https://github.com/aai-labs/agent-barn/pull/339)).
- Workflow file inputs and outputs are Agent artifacts, and sharing a file reuses
  the published artifact ([#346](https://github.com/aai-labs/agent-barn/pull/346)) ([#354](https://github.com/aai-labs/agent-barn/pull/354)).
- Ambient room on OpenClaw ([#348](https://github.com/aai-labs/agent-barn/pull/348)) ([#362](https://github.com/aai-labs/agent-barn/pull/362)).
- Hermes listen-in ([#355](https://github.com/aai-labs/agent-barn/pull/355)).
- GitLab integration ([#357](https://github.com/aai-labs/agent-barn/pull/357)).
- The agent task store ([#325](https://github.com/aai-labs/agent-barn/pull/325)).

### Fixed

- Hermes Slack channel and DM authorization ([#275](https://github.com/aai-labs/agent-barn/pull/275)).
- A snapshot that fails no longer stops the run; it continues without a backup
  ([#322](https://github.com/aai-labs/agent-barn/pull/322)).
- Credentials are validated before running Agents are stopped ([#356](https://github.com/aai-labs/agent-barn/pull/356)).
- The hire dialog's model picker is selectable ([#363](https://github.com/aai-labs/agent-barn/pull/363)).
- The Email Reminder template requires Google Workspace ([#360](https://github.com/aai-labs/agent-barn/pull/360)).

## [0.21.0] - 2026-10-29

### Added

- Private Agent artifacts and file sharing ([#328](https://github.com/aai-labs/agent-barn/pull/328)).
- Environment health page for Platform Administrators ([#327](https://github.com/aai-labs/agent-barn/pull/327)).
- Two-way file sync ([#330](https://github.com/aai-labs/agent-barn/pull/330)).
- Run again from a settled workflow run ([#335](https://github.com/aai-labs/agent-barn/pull/335)).
- OAuth2 client credentials for Custom API connections ([#333](https://github.com/aai-labs/agent-barn/pull/333)).
- Integration credentials are validated when they are added or changed ([#295](https://github.com/aai-labs/agent-barn/pull/295)).

### Changed

- Organization model settings redesigned ([#342](https://github.com/aai-labs/agent-barn/pull/342)).
- Platform navigation hierarchy reworked ([#343](https://github.com/aai-labs/agent-barn/pull/343)).
- Firecrawl memory limits are configurable ([#345](https://github.com/aai-labs/agent-barn/pull/345)).

### Fixed

- Interrupted playbook runs fail, record in-flight spend, and never leave an empty
  Skill ([#323](https://github.com/aai-labs/agent-barn/pull/323)).
- Garage bootstrap for CI deployments ([#341](https://github.com/aai-labs/agent-barn/pull/341)).

## [0.20.1] - 2026-10-26

### Added

- Prepaid credit top-ups with Stripe ([#302](https://github.com/aai-labs/agent-barn/pull/302)).
- Gmail with an app password can be offered during onboarding ([#315](https://github.com/aai-labs/agent-barn/pull/315)).
- Saved workflows can be run and their results viewed ([#326](https://github.com/aai-labs/agent-barn/pull/326)).
- Agent Sizes: a size catalog, an Organization choice, and a platform per-Agent
  override ([#329](https://github.com/aai-labs/agent-barn/pull/329)).

## [0.20.0] - 2026-10-21

### Added

- Agent Barn Telegram: one shared bot for every Organization ([#274](https://github.com/aai-labs/agent-barn/pull/274)).
- Google self-signup with a trial Organization and onboarding ([#282](https://github.com/aai-labs/agent-barn/pull/282)) ([#303](https://github.com/aai-labs/agent-barn/pull/303)).
- One-click Gmail sign-in, and OneDrive connections ([#305](https://github.com/aai-labs/agent-barn/pull/305)) ([#301](https://github.com/aai-labs/agent-barn/pull/301)).
- Custom API connections, with optional credential isolation ([#307](https://github.com/aai-labs/agent-barn/pull/307)).
- Agent-owned workflows can be created and saved ([#308](https://github.com/aai-labs/agent-barn/pull/308)).
- Playbooks: extract role playbooks and Organization conventions from an Agent's
  work ([#300](https://github.com/aai-labs/agent-barn/pull/300)).
- Merkys as an `aai-cli` agent integration ([#304](https://github.com/aai-labs/agent-barn/pull/304)).

### Changed

- UI navigation redesigned ([#316](https://github.com/aai-labs/agent-barn/pull/316)).
- A per-Agent Hermes turn limit ([#298](https://github.com/aai-labs/agent-barn/pull/298)).
- OpenClaw plugins whose files are missing at start are repaired ([#260](https://github.com/aai-labs/agent-barn/pull/260)).
- The OneDrive page explains how to enable it when the server has not ([#317](https://github.com/aai-labs/agent-barn/pull/317)).

### Fixed

- 401s on Hermes background review and curator ([#320](https://github.com/aai-labs/agent-barn/pull/320)).
- The Chat/Conversations back link goes to the Agent's Overview ([#321](https://github.com/aai-labs/agent-barn/pull/321)).
- The public Hindsight key Job can read its hash Secret ([#299](https://github.com/aai-labs/agent-barn/pull/299)).

### Internal

- PostHog events on trial signup ([#306](https://github.com/aai-labs/agent-barn/pull/306)).
- API tests parallelized, with cheap bcrypt in tests ([#318](https://github.com/aai-labs/agent-barn/pull/318)).
- The pinned Hindsight starts once per viewer contract file ([#319](https://github.com/aai-labs/agent-barn/pull/319)).

## [0.19.2] - 2026-10-16

### Fixed

- The Hindsight key hook can read its hashes Secret ([#311](https://github.com/aai-labs/agent-barn/pull/311)).

## [0.19.1] - 2026-10-16

### Fixed

- One Teams app per bot, across re-created Connections ([#310](https://github.com/aai-labs/agent-barn/pull/310)).

## [0.19.0] - 2026-10-13

### Added

- Hindsight-backed Agent and Organization Memory ([#265](https://github.com/aai-labs/agent-barn/pull/265)) ([#276](https://github.com/aai-labs/agent-barn/pull/276)).
- Credential isolation for Agent integrations ([#168](https://github.com/aai-labs/agent-barn/pull/168)).
- Self-service spend limits for Organizations and Agents ([#239](https://github.com/aai-labs/agent-barn/pull/239)) ([#264](https://github.com/aai-labs/agent-barn/pull/264)).
- Business actions are captured, with value settings and a KPI API, an
  Organization value page and a KPI board ([#244](https://github.com/aai-labs/agent-barn/pull/244)) ([#245](https://github.com/aai-labs/agent-barn/pull/245)) ([#251](https://github.com/aai-labs/agent-barn/pull/251)) ([#262](https://github.com/aai-labs/agent-barn/pull/262)).
- Usage pages: an Agent Usage page, a Resource usage tab and a Platform Resource
  Usage page ([#253](https://github.com/aai-labs/agent-barn/pull/253)) ([#277](https://github.com/aai-labs/agent-barn/pull/277)).
- Personal API keys and agent-friendly API discovery ([#255](https://github.com/aai-labs/agent-barn/pull/255)).
- Managed update: one-click runtime update with automatic backup and rollback, and
  a per-Agent runtime pin ([#272](https://github.com/aai-labs/agent-barn/pull/272)).
- Apollo integration ([#280](https://github.com/aai-labs/agent-barn/pull/280)).
- Organization owners and admins can rename Organizations ([#254](https://github.com/aai-labs/agent-barn/pull/254)).
- SharePoint access can be scoped to selected sites ([#267](https://github.com/aai-labs/agent-barn/pull/267)).

### Changed

- Costs pages refresh every minute ([#247](https://github.com/aai-labs/agent-barn/pull/247)).
- Team cards show creator and last-message details, presence avatars and recency
  cues ([#273](https://github.com/aai-labs/agent-barn/pull/273)) ([#281](https://github.com/aai-labs/agent-barn/pull/281)).
- Copied Slack manifests use the Agent's identity ([#256](https://github.com/aai-labs/agent-barn/pull/256)).
- `NO_REPLY` is the only scheduled-run silence marker ([#283](https://github.com/aai-labs/agent-barn/pull/283)).
- The spend-limit notice posts on native chat instead of the runtime's own channel
  ([#284](https://github.com/aai-labs/agent-barn/pull/284)).
- Agent Memory shows built-in memory beside long-term memory ([#288](https://github.com/aai-labs/agent-barn/pull/288)).
- The legacy Communications gateway transports are retired ([#263](https://github.com/aai-labs/agent-barn/pull/263)).

### Fixed

- Templates restore built-in snapshots without losing Organization history
  ([#266](https://github.com/aai-labs/agent-barn/pull/266)).
- The platform template page no longer errors when no Organizations exist
  ([#268](https://github.com/aai-labs/agent-barn/pull/268)).
- Starting a draft on Skills that require a provider ([#259](https://github.com/aai-labs/agent-barn/pull/259)).
- Retired Zoho and Slack provider metadata is migrated ([#293](https://github.com/aai-labs/agent-barn/pull/293)).
- The API image deploys by digest, and its tag moves after the sync ([#292](https://github.com/aai-labs/agent-barn/pull/292)).

### Internal

- Product analytics on staging and local stacks ([#271](https://github.com/aai-labs/agent-barn/pull/271)) ([#286](https://github.com/aai-labs/agent-barn/pull/286)).
- The Business Action backfill runs as a Job on every deploy ([#278](https://github.com/aai-labs/agent-barn/pull/278)).
- CI runs once per pull request, with a `ci-gate` check; Deploy skips lint and tests
  for commits that already passed CI ([#290](https://github.com/aai-labs/agent-barn/pull/290)) ([#291](https://github.com/aai-labs/agent-barn/pull/291)).
- `agentbarn-api` memory raised to 512Mi request / 1Gi limit ([#279](https://github.com/aai-labs/agent-barn/pull/279)).

## [0.18.0] - 2026-09-25

### Added

- Agent Webhooks: trigger an Agent from an external system over HTTP, with native
  runtime triggers, signing, retry and hardened ingress ([#210](https://github.com/aai-labs/agent-barn/pull/210)) ([#230](https://github.com/aai-labs/agent-barn/pull/230)).
- Agent restore points: scheduled capture, settings, and atomic configuration
  replay ([#207](https://github.com/aai-labs/agent-barn/pull/207)) ([#233](https://github.com/aai-labs/agent-barn/pull/233)) ([#236](https://github.com/aai-labs/agent-barn/pull/236)).
- LLM spend limits per Organization ([#205](https://github.com/aai-labs/agent-barn/pull/205)).
- An Agent Activity tab and a Costs tab, monthly cost aggregates and runtime
  diagnostics ([#231](https://github.com/aai-labs/agent-barn/pull/231)) ([#240](https://github.com/aai-labs/agent-barn/pull/240)).
- Agent update system ([#227](https://github.com/aai-labs/agent-barn/pull/227)).
- SharePoint by signing in on the Agent's Teams app ([#218](https://github.com/aai-labs/agent-barn/pull/218)).
- Agent provisioning failures surface in the UI ([#199](https://github.com/aai-labs/agent-barn/pull/199)).
- The Agent About page is expanded ([#222](https://github.com/aai-labs/agent-barn/pull/222)).

### Changed

- Telegram connections run through the native Hermes and OpenClaw gateways
  ([#216](https://github.com/aai-labs/agent-barn/pull/216)).
- Teams is relayed through Agent runtimes, and email ingress moved to the product
  API ([#223](https://github.com/aai-labs/agent-barn/pull/223)).
- The Costs page shows the OpenRouter balance and a credit warning, with chart
  fixes ([#212](https://github.com/aai-labs/agent-barn/pull/212)) ([#238](https://github.com/aai-labs/agent-barn/pull/238)).
- Orphan resources are reclaimed ([#220](https://github.com/aai-labs/agent-barn/pull/220)).
- Agent runtime persistence, scheduled delivery and OpenClaw startup recovery are
  hardened ([#219](https://github.com/aai-labs/agent-barn/pull/219)).
- OpenClaw npm plugin links no longer break restores ([#229](https://github.com/aai-labs/agent-barn/pull/229)).

### Fixed

- Alert spam from a flapping `AgentTargetDown` and false `LiteLLMDown` ([#235](https://github.com/aai-labs/agent-barn/pull/235)).
- Prometheus and Alertmanager require basic auth ([#241](https://github.com/aai-labs/agent-barn/pull/241)).
- The restore capture filter ([#236](https://github.com/aai-labs/agent-barn/pull/236)).
- A production email sending issue ([#221](https://github.com/aai-labs/agent-barn/pull/221)).
- A Skills and Templates contradiction ([#232](https://github.com/aai-labs/agent-barn/pull/232)).

## [0.17.5] - 2026-09-17

### Added

- Agent restore points, and native communication gateways for Slack and Discord
  with an observer plugin ([#217](https://github.com/aai-labs/agent-barn/pull/217)) ([#213](https://github.com/aai-labs/agent-barn/pull/213)) ([#214](https://github.com/aai-labs/agent-barn/pull/214)) ([#215](https://github.com/aai-labs/agent-barn/pull/215)).
- Command approval on platforms beyond Slack ([#206](https://github.com/aai-labs/agent-barn/pull/206)).
- Provider credit failures surface across communication channels ([#208](https://github.com/aai-labs/agent-barn/pull/208)).
- Friendly name suggestions with alphabetical rotation ([#197](https://github.com/aai-labs/agent-barn/pull/197)).
- One invite link per account, never replaced by adding an Organization ([#179](https://github.com/aai-labs/agent-barn/pull/179)).

### Changed

- Slack replies render with Markdown blocks ([#201](https://github.com/aai-labs/agent-barn/pull/201)).
- Hermes smart approvals route through LiteLLM ([#204](https://github.com/aai-labs/agent-barn/pull/204)).
- The obsolete Slack announce-steps setting is removed ([#203](https://github.com/aai-labs/agent-barn/pull/203)).
- Capture and restore of an Agent's volume ([#195](https://github.com/aai-labs/agent-barn/pull/195)).

### Fixed


## [0.17.4] - 2026-09-14

### Added

- Per-Agent cost trend and an Agents-by-spend table ([#190](https://github.com/aai-labs/agent-barn/pull/190)).

### Fixed

- The Organization switcher refreshes after an Organization is deleted ([#183](https://github.com/aai-labs/agent-barn/pull/183)).
- Hermes command approval ([#198](https://github.com/aai-labs/agent-barn/pull/198)).

## [0.17.3] - 2026-09-10

### Fixed

- Bridge-delivered Hermes cron jobs can target channel roots ([#192](https://github.com/aai-labs/agent-barn/pull/192)) ([#193](https://github.com/aai-labs/agent-barn/pull/193)).

## [0.17.1] - 2026-09-08

Republished tag for `0.17.0`; no code changed between the two tags.

## [0.17.2] - 2026-09-10

### Added

- Agent-initiated message delivery: explicit sends, scheduled completions and
  default delivery targets, across runtimes ([#188](https://github.com/aai-labs/agent-barn/pull/188)) ([#189](https://github.com/aai-labs/agent-barn/pull/189)).

### Changed

- The top nav collapses into a drawer on mobile and tablet ([#184](https://github.com/aai-labs/agent-barn/pull/184)).

### Fixed

- Agent lifecycle mutations are serialized, so concurrent starts no longer desync
  credentials ([#172](https://github.com/aai-labs/agent-barn/pull/172)).
- Agent analytics on staging ([#150](https://github.com/aai-labs/agent-barn/pull/150)).

### Internal

- One injector is reused in the event delivery worker ([#185](https://github.com/aai-labs/agent-barn/pull/185)).

## [0.17.0] - 2026-09-08

### Added

- Email communication platform ([#145](https://github.com/aai-labs/agent-barn/pull/145)) ([#178](https://github.com/aai-labs/agent-barn/pull/178)).
- Web Chat UI, experimental at the time ([#149](https://github.com/aai-labs/agent-barn/pull/149)).
- Own cost data: a persistent table with self-healing backfill, plus Organization
  and platform cost pages ([#155](https://github.com/aai-labs/agent-barn/pull/155)).
- Organization Template drafts adopted from platform templates ([#169](https://github.com/aai-labs/agent-barn/pull/169)).

### Changed

- Contributor guidance consolidated and corrected ([#163](https://github.com/aai-labs/agent-barn/pull/163)).
- The `aai-cli` GitHub token is no longer required ([#174](https://github.com/aai-labs/agent-barn/pull/174)).

### Fixed

- Agent DM amnesia, verbose-mode progress visibility, and delivery reclaim
  ([#167](https://github.com/aai-labs/agent-barn/pull/167)).
- Hermes PVC startup and Discord diagnostics ([#165](https://github.com/aai-labs/agent-barn/pull/165)).
- Hermes workspace Skill discovery ([#166](https://github.com/aai-labs/agent-barn/pull/166)).
- Email delivery runtime prompt handling, threading and progress relay ([#181](https://github.com/aai-labs/agent-barn/pull/181)).

## [0.16.1] - 2026-09-02

Republished tag for `0.16.0`; no code changed between the two tags.

## [0.16.2] - 2026-09-03

### Added

- Skills v2: draft and publish authoring, built-in forking, per-version deletion,
  and Agent version pinning ([#127](https://github.com/aai-labs/agent-barn/pull/127)).
- Teams plugin ([#142](https://github.com/aai-labs/agent-barn/pull/142)).
- A Discord bot install link built on demand ([#158](https://github.com/aai-labs/agent-barn/pull/158)) ([#159](https://github.com/aai-labs/agent-barn/pull/159)).

### Changed

- Rebranded from Agent Farm to Agent Barn, in the documentation and in runtime
  identifiers ([#134](https://github.com/aai-labs/agent-barn/pull/134)) ([#135](https://github.com/aai-labs/agent-barn/pull/135)).
- Discord user access defaults to allow all ([#138](https://github.com/aai-labs/agent-barn/pull/138)).

## [0.16.0] - 2026-09-02

The first tag after the open-source documentation and the public hosted
deployment landed.

### Added

- Public hosted deployment on Talos: a tag-triggered pipeline, a UI pull secret, an
  admin password gate and skip-build dispatch.
- README and a security vulnerability reporting link ([#152](https://github.com/aai-labs/agent-barn/pull/152)).

### Fixed

- The `agent-farm` namespace is labelled privileged so Talos pod security allows
  Postgres and Redis.
- k3d images import directly instead of through a tools node, and the import fails
  loudly when it did not land.
- The `gog` download is retried and verified in both base images.
- The Discord nonce is bounded to the length the API accepts.

## [0.5.1] - 2026-08-30

### Added

- A tag-triggered pipeline that deploys hosted Agent Barn to the Talos cluster.

## [0.5.0] - 2026-08-26

### Added

- Telegram support ([#74](https://github.com/aai-labs/agent-barn/pull/74)), Discord agent support ([#125](https://github.com/aai-labs/agent-barn/pull/125)), and Firecrawl ([#79](https://github.com/aai-labs/agent-barn/pull/79)).
- Permission-backed Organization and Agent RBAC ([#82](https://github.com/aai-labs/agent-barn/pull/82)), Agent General Access for
  dynamic role-based Agent visibility ([#86](https://github.com/aai-labs/agent-barn/pull/86)), shared credentials ([#85](https://github.com/aai-labs/agent-barn/pull/85)), and a
  per-Organization model allowlist ([#88](https://github.com/aai-labs/agent-barn/pull/88)).
- Agent Sharing UI ([#90](https://github.com/aai-labs/agent-barn/pull/90)).
- Event Delivery, with monitoring ([#91](https://github.com/aai-labs/agent-barn/pull/91)) ([#103](https://github.com/aai-labs/agent-barn/pull/103)).
- Domain Events, including coverage for the Security Audit Record projection
  ([#111](https://github.com/aai-labs/agent-barn/pull/111)).
- Self-service Organizations and platform oversight, replacing the
  superuser/default-Organization model with a platform admin and explicit
  Organization scoping ([#94](https://github.com/aai-labs/agent-barn/pull/94)) ([#104](https://github.com/aai-labs/agent-barn/pull/104)).
- Pipedrive ([#106](https://github.com/aai-labs/agent-barn/pull/106)) and Google Sheets with an Excel skill ([#115](https://github.com/aai-labs/agent-barn/pull/115)).
- Platform Template authoring and version synchronization ([#110](https://github.com/aai-labs/agent-barn/pull/110)), and Agent
  scoped template overrides with a new configuration page ([#119](https://github.com/aai-labs/agent-barn/pull/119)).
- Platform message and Agent activity stats ([#120](https://github.com/aai-labs/agent-barn/pull/120)).
- The first observability alerting flow ([#89](https://github.com/aai-labs/agent-barn/pull/89)).

### Changed

- Mailgun replaced with Cloudflare email services ([#121](https://github.com/aai-labs/agent-barn/pull/121)).
- LiteLLM upgraded to v1.96.2 for OpenRouter cost tracking ([#126](https://github.com/aai-labs/agent-barn/pull/126)).
- Agents are told what each integration can do, not just its `--profile` ([#122](https://github.com/aai-labs/agent-barn/pull/122)).
- `aai-cli` gains Slack channel data access for Agent Barn Agents ([#109](https://github.com/aai-labs/agent-barn/pull/109)).
- Templates can be deleted ([#92](https://github.com/aai-labs/agent-barn/pull/92)).
- Staging branch and deployment added ([#72](https://github.com/aai-labs/agent-barn/pull/72)).

### Fixed

- Bot token uniqueness is enforced ([#81](https://github.com/aai-labs/agent-barn/pull/81)).
- Predictable errors fail gracefully ([#100](https://github.com/aai-labs/agent-barn/pull/100)).
- Agents without a tag no longer ignore messages ([#114](https://github.com/aai-labs/agent-barn/pull/114)).
- Agents can no longer execute tasks outside their role ([#112](https://github.com/aai-labs/agent-barn/pull/112)).
- A telemetry push fix ([#108](https://github.com/aai-labs/agent-barn/pull/108)) and a form field fix ([#123](https://github.com/aai-labs/agent-barn/pull/123)).

### Internal

- Jira and Confluence service-account test coverage ([#73](https://github.com/aai-labs/agent-barn/pull/73)).
- Sheet and tab creation documented, and base images rebuilt against the current
  `aai-cli` ([#124](https://github.com/aai-labs/agent-barn/pull/124)).

## [0.4.0] - 2026-07-22

### Added

- Agent cost tracking ([#54](https://github.com/aai-labs/agent-barn/pull/54)).
- Multi-Organization support ([#64](https://github.com/aai-labs/agent-barn/pull/64)).
- Templates and Skills connected, so a template carries the Skills it needs
  ([#53](https://github.com/aai-labs/agent-barn/pull/53)).
- Gmail over OAuth 2.0 when the Skill is added ([#68](https://github.com/aai-labs/agent-barn/pull/68)).
- Pod logs visible in the product ([#62](https://github.com/aai-labs/agent-barn/pull/62)).
- Automatic command approval ([#61](https://github.com/aai-labs/agent-barn/pull/61)).
- Conversation and tool-call plugins ([#60](https://github.com/aai-labs/agent-barn/pull/60)).
- A configurable verbose mode for Hermes in Slack ([#63](https://github.com/aai-labs/agent-barn/pull/63)).
- The Hermes Agent workspace persists ([#76](https://github.com/aai-labs/agent-barn/pull/76)).
- An agent-facing project knowledge base ([#78](https://github.com/aai-labs/agent-barn/pull/78)).
- Email, Jira Task Helper and Documentation Agent templates ([#46](https://github.com/aai-labs/agent-barn/pull/46)) ([#77](https://github.com/aai-labs/agent-barn/pull/77)).

### Changed

- Agent default model changed from Qwen to GLM 5.2 ([#80](https://github.com/aai-labs/agent-barn/pull/80)).
- Repository names are optional for Bitbucket and GitHub ([#59](https://github.com/aai-labs/agent-barn/pull/59)).
- `aai-cli --profile` mappings are injected into the auto-loaded `AGENTS.md`
  ([#69](https://github.com/aai-labs/agent-barn/pull/69)).
- Agents stop advertising runtime chat commands ([#83](https://github.com/aai-labs/agent-barn/pull/83)).
- Non-sensitive values moved from GitHub secrets to variables ([#52](https://github.com/aai-labs/agent-barn/pull/52)).
- The app was pointed at agentbarn.dev ([#51](https://github.com/aai-labs/agent-barn/pull/51)).

### Fixed

- A Hermes home-channel bug ([#58](https://github.com/aai-labs/agent-barn/pull/58)), an OpenClaw reply-dropping bug ([#70](https://github.com/aai-labs/agent-barn/pull/70)), and
  an authentication loop ([#67](https://github.com/aai-labs/agent-barn/pull/67)).
- Transactional email configuration is wired into the API deployment ([#66](https://github.com/aai-labs/agent-barn/pull/66)).

## [0.3.2] - 2026-06-30

### Fixed

- Slack bot name validation when an integration is added ([#55](https://github.com/aai-labs/agent-barn/pull/55)).

## [0.3.1] - 2026-06-29

### Fixed

- Slack bot name validation when an integration is added ([#47](https://github.com/aai-labs/agent-barn/pull/47)).

## [0.3.0] - 2026-06-26

### Added

- Agent Skills CRUD ([#34](https://github.com/aai-labs/agent-barn/pull/34)) ([#43](https://github.com/aai-labs/agent-barn/pull/43)).
- One merged Skills file for Jira, Confluence, Bitbucket and GitHub ([#40](https://github.com/aai-labs/agent-barn/pull/40)).
- Slack setup UI and README ([#44](https://github.com/aai-labs/agent-barn/pull/44)).

## [0.2.0] - 2026-06-23

### Added

- Slack bot creation is automated ([#39](https://github.com/aai-labs/agent-barn/pull/39)).
- User management ([#41](https://github.com/aai-labs/agent-barn/pull/41)).

## [0.1.0] - 2026-06-19

The first tag: the control plane, its deployment story, and the first Agents.

### Added

- The backend and web app, with authentication, Organizations and a super-admin
  view, forked from the AAI Labs starter kit ([#1](https://github.com/aai-labs/agent-barn/pull/1)).
- Agent CRUD API, the Agent dashboard UI wired to it, and Agent configuration
  ([#9](https://github.com/aai-labs/agent-barn/pull/9)) ([#10](https://github.com/aai-labs/agent-barn/pull/10)) ([#12](https://github.com/aai-labs/agent-barn/pull/12)) ([#11](https://github.com/aai-labs/agent-barn/pull/11)).
- Agent health checks, including a fix for Agents showing as Disconnected
  ([#13](https://github.com/aai-labs/agent-barn/pull/13)) ([#15](https://github.com/aai-labs/agent-barn/pull/15)) ([#14](https://github.com/aai-labs/agent-barn/pull/14)).
- Tool-call logging ([#16](https://github.com/aai-labs/agent-barn/pull/16)) and chat history exploration ([#18](https://github.com/aai-labs/agent-barn/pull/18)).
- Slack settings and Teams connections ([#19](https://github.com/aai-labs/agent-barn/pull/19)) ([#20](https://github.com/aai-labs/agent-barn/pull/20)).
- Hermes Agents, with a Hermes base image that has `aai-cli` baked in, and
  `aai-cli` binary installation, secrets and Skills injection ([#26](https://github.com/aai-labs/agent-barn/pull/26)) ([#25](https://github.com/aai-labs/agent-barn/pull/25))
  ([#24](https://github.com/aai-labs/agent-barn/pull/24)).
- The OpenClaw worker image and its smoke test ([#4](https://github.com/aai-labs/agent-barn/pull/4)).
- Agent templates: Scrum Master, PR Reviewer, and the rest of the first set
  ([#29](https://github.com/aai-labs/agent-barn/pull/29)) ([#31](https://github.com/aai-labs/agent-barn/pull/31)) ([#33](https://github.com/aai-labs/agent-barn/pull/33)).
- Helm charts, Helmfile and a k3s deploy pipeline, plus a deployment script
  ([#3](https://github.com/aai-labs/agent-barn/pull/3)) ([#6](https://github.com/aai-labs/agent-barn/pull/6)) ([#23](https://github.com/aai-labs/agent-barn/pull/23)) ([#38](https://github.com/aai-labs/agent-barn/pull/38)).
- A Kubernetes client in the API, replacing `kubectl` calls, with unit and
  integration tests ([#5](https://github.com/aai-labs/agent-barn/pull/5)) ([#36](https://github.com/aai-labs/agent-barn/pull/36)).
- A CI pipeline ([#2](https://github.com/aai-labs/agent-barn/pull/2)).

### Changed

- Versioning moved to `appVersion` from the API and UI charts ([#32](https://github.com/aai-labs/agent-barn/pull/32)).
- The model storage class is a parameter ([#37](https://github.com/aai-labs/agent-barn/pull/37)).

### Fixed

- Ingresses point at the correct cluster issuer name ([#8](https://github.com/aai-labs/agent-barn/pull/8)).
- `gh api` calls use query parameters instead of `-f` flags ([#7](https://github.com/aai-labs/agent-barn/pull/7)).
- Deleting an Agent no longer breaks navigation ([#35](https://github.com/aai-labs/agent-barn/pull/35)).
- `HERMES_IMAGE` registry prefix, and no plaintext `.env` in the repo ([#27](https://github.com/aai-labs/agent-barn/pull/27)).

[Unreleased]: https://github.com/aai-labs/agent-barn/compare/v0.29.0...HEAD
[0.1.0]: https://github.com/aai-labs/agent-barn/releases/tag/v0.1.0
[0.2.0]: https://github.com/aai-labs/agent-barn/compare/v0.1.0...v0.2.0
[0.3.0]: https://github.com/aai-labs/agent-barn/compare/v0.2.0...v0.3.0
[0.3.1]: https://github.com/aai-labs/agent-barn/compare/v0.3.0...v0.3.1
[0.3.2]: https://github.com/aai-labs/agent-barn/compare/v0.3.1...v0.3.2
[0.4.0]: https://github.com/aai-labs/agent-barn/compare/v0.3.2...v0.4.0
[0.5.0]: https://github.com/aai-labs/agent-barn/compare/v0.4.0...v0.5.0
[0.5.1]: https://github.com/aai-labs/agent-barn/compare/v0.5.0...v0.5.1
[0.16.0]: https://github.com/aai-labs/agent-barn/compare/v0.5.1...v0.16.0
[0.16.1]: https://github.com/aai-labs/agent-barn/compare/v0.16.0...v0.16.1
[0.16.2]: https://github.com/aai-labs/agent-barn/compare/v0.16.1...v0.16.2
[0.17.0]: https://github.com/aai-labs/agent-barn/compare/v0.16.2...v0.17.0
[0.17.1]: https://github.com/aai-labs/agent-barn/compare/v0.17.0...v0.17.1
[0.17.2]: https://github.com/aai-labs/agent-barn/compare/v0.17.1...v0.17.2
[0.17.3]: https://github.com/aai-labs/agent-barn/compare/v0.17.2...v0.17.3
[0.17.4]: https://github.com/aai-labs/agent-barn/compare/v0.17.3...v0.17.4
[0.17.5]: https://github.com/aai-labs/agent-barn/compare/v0.17.4...v0.17.5
[0.18.0]: https://github.com/aai-labs/agent-barn/compare/v0.17.5...v0.18.0
[0.19.0]: https://github.com/aai-labs/agent-barn/compare/v0.18.0...v0.19.0
[0.19.1]: https://github.com/aai-labs/agent-barn/compare/v0.19.0...v0.19.1
[0.19.2]: https://github.com/aai-labs/agent-barn/compare/v0.19.1...v0.19.2
[0.20.0]: https://github.com/aai-labs/agent-barn/compare/v0.19.2...v0.20.0
[0.20.1]: https://github.com/aai-labs/agent-barn/compare/v0.20.0...v0.20.1
[0.21.0]: https://github.com/aai-labs/agent-barn/compare/v0.20.1...v0.21.0
[0.22.0]: https://github.com/aai-labs/agent-barn/compare/v0.21.0...v0.22.0
[0.23.0]: https://github.com/aai-labs/agent-barn/compare/v0.22.0...v0.23.0
[0.24.0]: https://github.com/aai-labs/agent-barn/compare/v0.23.0...v0.24.0
[0.25.0]: https://github.com/aai-labs/agent-barn/compare/v0.24.0...v0.25.0
[0.26.0]: https://github.com/aai-labs/agent-barn/compare/v0.25.0...v0.26.0
[0.27.0]: https://github.com/aai-labs/agent-barn/compare/v0.26.0...v0.27.0
[0.27.1]: https://github.com/aai-labs/agent-barn/compare/v0.27.0...v0.27.1
[0.28.0]: https://github.com/aai-labs/agent-barn/compare/v0.27.1...v0.28.0
[0.29.0]: https://github.com/aai-labs/agent-barn/compare/v0.28.0...v0.29.0

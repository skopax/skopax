# Skopax documentation

Start with the [quickstart](../README.md#quickstart) and [First run](../README.md#first-run) on the front page. These pages cover the rest.

<picture>
<source media="(prefers-color-scheme: dark)" srcset="images/board-dark.png">
<source media="(prefers-color-scheme: light)" srcset="images/board-light.png">
<img width="560" src="images/board-light.png" alt="The Skopax Board: columns of open, in progress, done and muted cards for a shop, with critical, warning and info cards and their assignees">
</picture>

- [Setup](setup.md): [The page](setup.md#the-page), [Deploys and deploy reports](setup.md#deploys-and-deploy-reports), [Settings](setup.md#settings) (with the [feature switches](setup.md#feature-switches) and the [AI provider and its key](setup.md#the-ai-provider-and-its-key)), [Add Prometheus](setup.md#add-prometheus), [Run the demo](setup.md#run-the-demo) and [Offline](setup.md#offline).
- [Configuration](configuration.md): [Settings](configuration.md#settings), [Branding](configuration.md#branding), [Settings sources](configuration.md#settings-sources) and [Languages](configuration.md#languages).
- [Sign-in](sign-in.md): [Sign in with SSO](sign-in.md#sign-in-with-sso), [Roles](sign-in.md#roles), [Local accounts and SSO](sign-in.md#local-accounts-and-sso), [MCP](sign-in.md#mcp) and [Headless setup](sign-in.md#headless-setup).
- [API](api.md): [Get a token](api.md#get-a-token), [What a token can never do](api.md#what-a-token-can-never-do), [Call the API](api.md#call-the-api), [Common tasks](api.md#common-tasks), [Free-form bodies](api.md#free-form-bodies), [The interactive reference](api.md#the-interactive-reference) and [Route index](api.md#route-index).
- [Integrations](plugins.md): [Plug-ins](plugins.md#plug-ins), [Instances](plugins.md#instances), [Observability plug-ins](plugins.md#observability-plug-ins) (with [SLOs](plugins.md#slos)), [Code, tickets and chat](plugins.md#code-tickets-and-chat), [Web, app and marketing plug-ins](plugins.md#web-app-and-marketing-plug-ins) and [Outside MCP servers](plugins.md#outside-mcp-servers).
- [Custom checks](custom-checks.md): [A check](custom-checks.md#a-check), [How a check runs](custom-checks.md#how-a-check-runs), [Bounds](custom-checks.md#bounds), [Preview](custom-checks.md#preview), [A worked example](custom-checks.md#a-worked-example) and [Presets](custom-checks.md#presets) (Couchbase, Managed Redis).
- [Extending Skopax](extending.md): [The example plug-in: Hello](extending.md#the-example-plug-in-hello) and [Writing a plug-in](extending.md#writing-a-plug-in).
- [What reaches the AI provider](privacy.md): [Where it goes](privacy.md#where-it-goes), [What is sent](privacy.md#what-is-sent), [What is embedded](privacy.md#what-is-embedded), [What is masked](privacy.md#what-is-masked), [What is not masked](privacy.md#what-is-not-masked), [What Skopax will not hand out](privacy.md#what-skopax-will-not-hand-out), [What is never read](privacy.md#what-is-never-read) and [Tracing](privacy.md#tracing).
- [Operations](operations.md): [The image](operations.md#the-image), [Upgrades](operations.md#upgrades), [Agent mode](operations.md#agent-mode), [Search by meaning](operations.md#search-by-meaning), [Probe](operations.md#probe), [Version check](operations.md#version-check), [Behind a proxy or ingress](operations.md#behind-a-proxy-or-ingress), [Outbound gateway](operations.md#outbound-gateway), [Lost setup code](operations.md#lost-setup-code) and [Lost admin password](operations.md#lost-admin-password).
- [Run on MongoDB Atlas](atlas.md): [Which tier](atlas.md#which-tier), [Create the cluster and a user](atlas.md#create-the-cluster-and-a-user), [Let Skopax reach the cluster](atlas.md#let-skopax-reach-the-cluster), [Get the address](atlas.md#get-the-address), [Backups](atlas.md#backups) and [Check that it works](atlas.md#check-that-it-works).
- [Run on a local model](local-models.md): [Pick a model](local-models.md#pick-a-model), [Serve it](local-models.md#serve-it) with vLLM or Ollama, [Connect Skopax](local-models.md#connect-skopax), [Measure it as a guard](local-models.md#measure-it-as-a-guard) and [What stays local](local-models.md#what-stays-local).
- [Run on Railway](railway.md): [Deploy it](railway.md#deploy-it), [Behind Railway's proxy](railway.md#behind-railways-proxy), [First run](railway.md#first-run), [Upgrades](railway.md#upgrades), [Backups](railway.md#backups) and [Publish as a template](railway.md#publish-as-a-template).
- [Development](development.md): [Set up](development.md#set-up), [The code](development.md#the-code), [The tests](development.md#the-tests), [Continuous integration](development.md#continuous-integration), [The licence gate](development.md#the-licence-gate) and [Releases](development.md#releases).

For contributing, security reports and the licence, see [CONTRIBUTING.md](../CONTRIBUTING.md), [SECURITY.md](../SECURITY.md) and [LICENSE](../LICENSE).

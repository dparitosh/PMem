# EIF plugins

All optional plugin packages live under this directory:

- `mbse_plugin`: MBSE API/viewer, Teamcenter/SMW mapping support and Cameo MDK configuration checks.
- `computer_oem_npi`: Computer OEM NPI and Golden Configuration module (demonstration).

Each plugin follows the layout below.

```text
plugins/
└── mbse_plugin/
    ├── mbse_plugin/              # Python service and subpackages
    │   ├── teamcenter_smw/       # offline mapping and preview
    │   └── cameo_mdk/             # native MDK preparation checks
    ├── agents/                   # agent declaration
    ├── AgentsRegistry/           # host coded-tool adapter
    ├── scripts/                  # Windows lifecycle commands
    ├── tests/
    ├── plugin.json
    └── pyproject.toml
```

Install or build from `plugins/mbse_plugin`. Generated wheels, virtual
environments, logs, and caches are intentionally excluded from source control.

## Agent catalog contract

A plugin exposes agents and tools to EIF through the `agent_catalog` section of its `plugin.json`:

- `service.url_env`: the setting that holds the plugin's base URL. `service.token_env` is optional and names the setting that holds its bearer token.
- `tools`: one entry per HTTP tool, with `id`, `method`, `path` and `mutates`. EIF calls it as service `plugin:<id>`. A tool with `mutates: true` always needs human approval before it runs.
- `agents`: agent declarations (`agents/*.yaml`) with `name`, `description`, `system_prompt` and `tools`.

EIF loads a plugin only when its id is listed in `EIF_PLUGINS_ENABLED`. A listed plugin that is missing or has no `agent_catalog` stops the catalog from loading, so a typo is never silently ignored. Actions that need a person (for example OEM NPI rule proposal and approval) are listed under `human_only` and are never exposed as tools.

# notify

- **`notify.ps1` targets Windows PowerShell 5.1** (built into Windows), not pwsh: no `??`, `?.`, ternary or `&&`. Keep `$ErrorActionPreference = 'SilentlyContinue'` and exit 0.
- **`notify.ps1` and `notify.py` share the skip rule**: skip a payload with `agent_id`, and a `Stop` while any `background_tasks` entry of type `subagent`, `workflow` or `teammate` is `running`. Change both together.
- `focus.pyw` is launched by the `claude-focus:` URL protocol that `install.py` registers under `HKCU\Software\Classes`. It runs under `pythonw`, so it has no console to print to.
- `CT_NOTIFY_DRY=1` makes `notify.py` print its decision instead of showing a notification (used by `tests/test_install.py`). `CT_SKIP_REGISTRY=1` keeps installer tests off the real registry key.

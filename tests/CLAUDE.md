# tests

Standard library `unittest` only. Run from the repo root: `python -m unittest discover -s tests -t . -v`.

- **Tests never touch the real home, registry, PATH, `claude` CLI or network.** `test_install.py` runs the installer against a temp home with `CT_SKIP_REGISTRY=1`, `CT_SKIP_PLUGIN_CLI=1` and `--no-path`; the test that runs `claude plugin validate` is opt-in through `CT_RUN_CLI_TESTS=1`.
- **`tests/tg/__init__.py` points `CT_TELEGRAM_DATA` at a throwaway sandbox** for the whole run, so a test that forgets `temp_data_dir()` can't reach the real `projects.json` (it once overwrote the user's tokens). Still use `temp_data_dir()` in every test that touches state: the sandbox is shared by all tests.
- **`tests/tg/` mirrors `telegram/bridge/`**, one `test_<module>.py` per module. Use the helpers in `tests/tg/fakes.py`: `temp_data_dir()` (sets `CT_TELEGRAM_DATA` to a temp folder), `make_payload()` for hook payloads, and `FakeApi` in place of `telegram_api.Api`.
- Hook payload samples live in `tests/tg/fixtures/`.

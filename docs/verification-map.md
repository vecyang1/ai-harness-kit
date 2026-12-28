# Verification Map

## Workflow shell safety

The patched CLI adapter and the chezmoi 1Password token helper accept command
strings from configuration, but execute them as explicit argv lists produced by
`shlex.split`. Shell syntax is not interpreted. A metacharacter regression test
uses a temporary marker file to prove that an injected `; touch <marker>` stays
an argument and produces no side effect.

### Deterministic checks

```sh
# Historical vulnerable baseline. Expected exit code: 1.
python3 -m pytest -q \
  tests/test_adapters.py::test_patched_cli_runner_does_not_execute_shell_metacharacters \
  tests/test_adapters.py::test_chezmoi_token_command_does_not_execute_shell_metacharacters

# Fixed branch. Expected exit code: 0.
python3 -m pytest -q \
  tests/test_adapters.py::test_patched_cli_runner_does_not_execute_shell_metacharacters \
  tests/test_adapters.py::test_chezmoi_token_command_does_not_execute_shell_metacharacters
```

The full verification command is `python3 -m pytest -q`. The shell safety tests
are in `tests/test_adapters.py`, and their production entry points are
`adapters/patched_cli.py:_default_cmd_runner` and
`adapters/chezmoi_1p.py:_resolve_op_token`.

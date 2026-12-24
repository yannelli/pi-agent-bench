# Methodology

Created 2026-12-24.

pi-agent-bench measures what a Pi harness and its native extensions add to an agent session. It does not measure model speed or answer quality. A loopback server replays fixed provider streams, so every build sees the same work. Each turn must complete its real tool calls and pass strict checks, or the sample fails.

## Prior art

| Project | What it measures | What this benchmark takes from it |
| --- | --- | --- |
| [zsh-bench](https://github.com/romkatv/zsh-bench) | First prompt lag, first command lag, command lag and input lag of interactive zsh across plugin configs. It drives a real terminal instead of timing `zsh -i -c exit`. | Time what a user waits for in a real session (startup and each turn), and compare fixed configurations from none to heavy. |
| VS Code: `code --disable-extensions`, **Developer: Startup Performance** and **Show Running Extensions** ([performance issues guide](https://github.com/microsoft/vscode/wiki/Performance-Issues)) | Startup with extensions off versus on, with activation time for each extension. | The `none` tier is the core-only baseline. CPU per extension process and `solo` runs attribute cost to each extension. |
| [lazy.nvim profiling](https://lazy.folke.io/usage/profiling) and `nvim --startuptime` | Plugin load time, preferring CPU time where the platform has it. | Report CPU time alongside wall time. CPU varies less with machine load. |
| [DebugBear extension studies](https://www.debugbear.com/blog/chrome-extension-performance-2024) | Added CPU time per page for thousands of Chrome extensions on fixed test pages, measured one extension at a time. | `solo` runs every extension alone against the same workload. |
| [swarms-rust-benchmark](https://github.com/The-Swarm-Corporation/swarms-rust-benchmark) and similar agent framework comparisons | Framework overhead per LLM call against a local mock of the Anthropic Messages API. | Use a local provider so only the harness's own cost remains. Mock at the HTTP layer so the provider client code runs too. |
| [Inspect AI](https://inspect.aisi.org.uk/models.html#mock-llm) `mockllm` and [τ-bench](https://github.com/sierra-research/tau-bench) | Scripted model outputs for deterministic agent runs, and checks of tool results and final state. | Script every reply. A session passes only when each tool ran and returned the expected result to the model. |
| [hyperfine](https://github.com/sharkdp/hyperfine), [pyperf](https://pyperf.readthedocs.io/en/latest/system.html), [benchstat](https://pkg.go.dev/golang.org/x/perf/cmd/benchstat) and [criterion.rs](https://bheisler.github.io/criterion.rs/book/analysis.html) | Warmup runs, many samples, medians with nonparametric intervals, and a stated rule for calling a change. | Discard warmup rounds, report the median and p95, and call a change only when its interval excludes zero. |
| Kalibera and Jones, [Rigorous benchmarking in reasonable time](https://kar.kent.ac.uk/33611/) (ISMM 2013) | How to plan repetitions so the variation between runs shows up in the results. | Run each build in a fresh process each round, in random order, so slow drift on the machine affects all builds alike. |

## Tiers

Tiers are prefixes of one ranking, so each larger tier adds load to the previous one:

| Tier | Extensions |
| --- | --- |
| `none` | No extensions. Pi alone, as with `code --disable-extensions`. |
| `popular` | `todo`, `web-search`, `subagents`, `permissions`, `hooks` |
| `10` | `popular` plus `plan-mode`, `background-tasks`, `ask-user-question`, `tool-results`, `statusline` |
| `15` | `10` plus `compactor`, `rewind`, `deferred`, `goal`, `timers` |
| `all` | Every extension in the catalog (32 on 2026-12-24) |
| `solo:<name>` | One extension alone. `--tiers solo` runs each one. |

The ranking follows how widely mainstream coding agents ship the same feature as a built-in or first-party feature:

- A task list, web search, subagents, permission rules and lifecycle hooks are in Claude Code ([tools](https://code.claude.com/docs/en/tools-reference), [hooks](https://code.claude.com/docs/en/hooks)), Codex CLI ([subagents](https://developers.openai.com/codex/subagents), [hooks](https://developers.openai.com/codex/hooks), [web search](https://developers.openai.com/codex/config-basic)), Gemini CLI ([tools](https://geminicli.com/docs/reference/tools/)) and OpenCode ([tools](https://opencode.ai/docs/tools/), [permissions](https://opencode.ai/docs/permissions/)). They form `popular`.
- Plan mode, background shells, questions to the user, large tool output handling and a status line come next, then compaction, checkpoints, tool search, goals and timers.
- The rest follow in catalog order.

No public install counts exist for each Pi extension, so the ranking is a judgment and is fixed in `catalog.py`. The ranking has to name every extension in a build's `marketplace.json`. A new extension stops the run until someone ranks it, so a tier never changes its meaning without a version change.

## Workloads

Each session gets a new temporary home, agent directory, project and `pi --mode rpc --no-session` process. Pi keeps the conversation between prompts. The model is `bench-model` with a 200,000-token context window, like current frontier models. The `deferred` extension's automatic threshold depends on that window.

`core-v1` uses only built-in tools, so it means the same thing in every tier:

| Prompt | Work | Provider requests | Tool calls |
| --- | --- | ---: | ---: |
| chat | A text answer, no tools | 1 | 0 |
| diagnose | Read two files in one response, then reproduce a failing shell test | 3 | 3 |
| fix | Edit the script and rerun the test, which now passes | 3 | 2 |
| log | Print 1,000 ANSI-colored log lines | 2 | 1 |
| notes | Write a file and read it back | 3 | 2 |
| followup | A text answer from the conversation so far | 1 | 0 |

`features-v1` exercises extension tools and runs only in tiers that load `todo` and `tool-results`. It creates, starts and lists todos, finds one line of the log through `tool_result_get` with the stored id the extension returned, completes a todo and lists the rest. If an extension such as `deferred` keeps a needed tool out of the first request, the session fails with the missing tool's name.

Both APIs replay the same replies: OpenAI Chat Completions and Anthropic Messages. Text and tool arguments arrive as 12-character stream deltas.

A session fails, and the run stops, when any of these differ:

- the number of provider requests in a prompt,
- the tool calls that ran, their error flags, or the results Pi sent back to the model,
- the edited and written files,
- the final answer, or a clean `agent_settled`,
- the set of live extension processes (exactly one per extension of the tier).

## Timing

- **Startup**: process launch to the first successful `get_state` response.
- **Turn**: sending `prompt` to `agent_settled`, including tool calls and follow-up requests. Validation between prompts and shutdown are not timed.
- **First**: sending `prompt` to the first text delta or tool call start.
- **Turns**: the sum of the six turn times in one session.
- **CPU**: schedstat time of Pi and of each extension process during the prompts, and CPU of children the extensions reaped, such as `git`.

## Comparison

Each round runs every case once in an order drawn from a fixed seed, with two discarded warmup rounds first. Rounds pair the builds: the report compares each build with the baseline by the median of the per-round differences, with a 95% percentile bootstrap interval (5,000 resamples). A result is **slower** or **faster** when the interval excludes zero, and `~` otherwise. Intervals need at least 10 rounds; the default is 20. `--fail-on-regression` exits 1 when any startup or turns result is slower.

A report makes one comparison per tier, suite, API and metric, and `solo` makes one per extension. At 95%, about 1 in 20 comparisons of builds that do not differ still comes out slower or faster. Rerun a single flagged result with more rounds (for example `--tiers solo:todo --rounds 60`) before acting on it.

Absolute times depend on the machine. Compare builds within one run. Compare across runs only through a shared baseline build.

## Limits

- Linux only: process discovery and CPU accounting read `/proc`.
- RPC mode, as used by headless clients such as Paseo. Extensions that render only in the TUI, such as `statusline`, do less work here than in a terminal.
- No network: `web-search`, `ollama` and the routers load and register their tools, but the workloads do not call them.
- Extension configs are defaults. A user with hooks, router accounts or project rules adds the work those configs cause.

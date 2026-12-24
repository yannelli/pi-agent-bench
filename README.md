# pi-agent-bench

A repeatable benchmark for [Pi](https://github.com/yannelli/pi-rust) agent sessions with and without [native extensions](https://github.com/yannelli/pi-rust-extensions). A loopback server replays fixed OpenAI and Anthropic streams, so no model or API key is involved and every build gets the same work. Each prompt makes real tool calls in a scratch project, and a session counts only when every call and answer matches.

It answers two questions:

- How much time do extensions add to startup and to each turn, from none to all of them?
- Is a new build of Pi or of the extensions faster or slower than the last one?

## Results

Pi v0.13.9 on a 16-core Graviton (Neoverse-V3), OpenAI replay, 20 paired rounds. Median ms for the six prompts of `core-v1`:

| Extensions | Startup | Turns before | Turns after | Change |
| --- | ---: | ---: | ---: | ---: |
| none | 10.5 | 14.8 | 14.8 | |
| popular (5) | 84 | 110.6 | 36.1 | −67% |
| 10 | 91 | 267.5 | 156.6 | −41% |
| 15 | 99 | 635.0 | 518.4 | −18% |
| all (32) | 143 | 1,282.8 | 1,051.9 | −18% |

"Before" is the single pi-rust-extensions binary at `aae4bbf`. "After" adds the split binaries and the event subscription work of [pi-rust-extensions](https://github.com/yannelli/pi-rust-extensions), first released in v0.5.36. Pi alone finishes the six prompts in 15 ms, so almost all of a turn's overhead comes from extensions. The [full report](docs/results/2026-12-24.md) has both APIs, the feature suite, Pi v0.9.2 and each extension alone.

## Quick start

Linux with `/proc` and Python 3.11 or later. No packages to install.

```bash
git clone https://github.com/yannelli/pi-agent-bench && cd pi-agent-bench
python3 -m pi_agent_bench fetch-pi target/pi            # Pi v0.13.9, checked against its release digest

# Build two pi-rust-extensions revisions the same way, then stage each one.
python3 -m pi_agent_bench stage ../pi-rust-extensions-old builds/old
python3 -m pi_agent_bench stage ../pi-rust-extensions builds/new

mkdir -p results
python3 -m pi_agent_bench run --pi target/pi/pi builds/old builds/new > results/run.jsonl
python3 -m pi_agent_bench report results/run.jsonl --baseline old --fail-on-regression
```

`stage` copies `pi-rust-ext`, `pi-rust-ext-extra` and `marketplace.json` from a checkout after `cargo build --release -p pi-rust-ext --bins`. Add `--target <triple>` for cross builds and `--profile debug` for debug builds. The directory name labels the build in the report.

## What runs

| Option | Values |
| --- | --- |
| `--tiers` | `none`, `popular` (5), `10`, `15`, `all` (32), `solo` (each extension alone) or `solo:<name>`. Tiers are prefixes of one popularity ranking; `python3 -m pi_agent_bench tiers` lists them. |
| `--suites` | `core`: six prompts with built-in tools only (chat, diagnose a failing test, fix it, print a 1,000-line log, write a file, follow up). `features`: todos and stored tool results, in tiers that load `todo` and `tool-results`. |
| `--apis` | `openai-completions`, `anthropic-messages` |
| `--rounds`, `--warmup` | Measured and discarded rounds; default 20 and 2. Each round runs every case once in a seeded random order. |

The report gives the median startup and turn times, the p95, and the change from the baseline build with a 95% bootstrap interval over paired rounds. It also lists CPU time of Pi and of each extension process, so a slower result shows which process used the time. A result is slower or faster only when the interval excludes zero.

See [docs/methodology.md](docs/methodology.md) for the tiers, the checks, the timing boundaries and the benchmarks this design draws on.

## Limits

Linux only. RPC mode, as used by headless clients such as Paseo. No network calls: search and router extensions load but are not called. Default extension configs. Absolute times depend on the machine, so compare builds within one run.

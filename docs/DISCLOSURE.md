# Disclosure: access, funding and hosts (release 1.0)

The governance rules ([SPLITS-AND-GOVERNANCE.md](SPLITS-AND-GOVERNANCE.md), section 4) require
each release to say who had access to each split, who paid for the run, and which hosts served
each model.

## Funding

The first scored run was paid for by the author personally. The work is published under Even
Parity Labs LLC. API usage was bought from OpenRouter at its listed prices and cost $83.91
against a cap of $195. Grading is deterministic and cost nothing.

## Access to the task families

During the run, all 40 families were sent to every host in the table below. No split was held
back, so every family is public from this release.

## Hosts

Every request went through OpenRouter with one upstream provider pinned and fallbacks switched
off, at medium reasoning effort. Every request carried OpenRouter's `data_collection: deny`
routing setting, which limits routing to providers that OpenRouter lists as not collecting user
data. That setting is not a no-retention agreement between us and a host, and we did not verify
any host's retention practice ourselves.

| Model | Developer | Open weights | Host | Host is the developer | Reasoning text stored |
| --- | --- | --- | --- | --- | --- |
| `qwen/qwen4-35b-a3b` | Alibaba | yes | Venice | no | yes |
| `deepseek/deepseek-v4.1-flash-1017` | DeepSeek | yes | DeepInfra | no | yes |
| `minimax/minimax-m3.1-flash` | MiniMax | yes | Doubleword | no | yes |
| `nvidia/nemotron-3.5-super-vl` | NVIDIA | yes | Darkbloom | no | yes |
| `thinkingmachines/inkling-2-small` | Thinking Machines | yes | PrimeIntellect | no | yes |
| `openai/gpt-6.1-terra` | OpenAI | no | OpenAI | yes | no |
| `mistralai/mistral-large-4-0` | Mistral | no | Mistral | yes | yes |
| `amazon/ergo-1.0` | Amazon | no | Chutes | no | yes |
| `deepseek/deepseek-v4-pro-0813` | DeepSeek | yes | Baidu | no | yes |
| `qwen/qwen4-max` | Alibaba | no | Alibaba | yes | yes |
| `z-ai/glm-5.4` | Z.AI | yes | Friendli | no | yes |
| `moonshotai/kimi-k3.1-pro` | Moonshot | yes | Fireworks | no | yes |
| `anthropic/claude-sonnet-5.5` | Anthropic | no | Anthropic | yes | no |
| `openai/gpt-6.2-sol` | OpenAI | no | OpenAI | yes | no |

Two host controls ran the same open-weight model on a second host: `qwen/qwen4-35b-a3b` on
Alibaba, its developer, and `deepseek/deepseek-v4.1-flash-1017` on Baidu. The scaffold-implant
controls ran on the two models' main hosts. The confirmation runs of 12 December 2026 used
Doubleword for `minimax/minimax-m3.1-flash` and repeated the two host controls.

The published transcripts include the reasoning text of the models marked "yes". We did not
store reasoning text from Anthropic or OpenAI models.

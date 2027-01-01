Speculative decoding changes where the time goes when a large language model generates text. Instead of running the large model once per token, a cheaper drafter proposes several tokens and the large model checks them together. The output distribution stays the same [S1]. What changes is the ratio of useful work to wasted work, and that ratio decides whether the technique saves money or burns it.

## Why one token at a time is slow

Autoregressive decoding is serial. The original paper puts it plainly: producing K tokens takes K runs of the model [S1]. Each run has to read the model weights from memory, but it only does a small amount of arithmetic for the single new token. On most accelerators the memory traffic, not the arithmetic, sets the pace.

That leaves compute idle. Checking five candidate tokens in one pass reads the weights once and does five tokens' worth of arithmetic, which is usually far cheaper than five separate passes. Speculative decoding exists to fill that idle capacity.

This also explains the scope in the vLLM documentation, which aims the feature at medium-to-low request rates and memory-bound workloads [S2]. When a server is already running large batches, the idle compute is gone, and every rejected draft token takes capacity from another request.

## How the verification step works

The loop has three stages: draft, verify, and accept or correct.

[[DIAGRAM]]

The drafter proposes a short run of tokens. The target model scores every proposed position in a single forward pass. Tokens are then accepted from left to right until the first rejection. At that point the algorithm samples a replacement from a corrected distribution and discards the rest of the draft.

The acceptance rule is what preserves the output distribution. For a drafted token \(x\), with target probability \(p(x)\) and draft probability \(q(x)\), the token is accepted with probability

$$\min\left(1, \frac{p(x)}{q(x)}\right)$$

If the drafter is more confident than the target, the token is sometimes rejected. If the target likes the token at least as much as the drafter did, it is always kept. The correction after a rejection fills in exactly the probability mass that the drafter missed.

## A capacity estimate you can run

Let \(\alpha\) be the chance that any one drafted token is accepted, and \(k\) the number of tokens drafted per round. Treating acceptances as independent, which is a simplification, the expected number of tokens produced per target pass is

$$E = \frac{1 - \alpha^{k+1}}{1 - \alpha}$$

The sketch below adds a cost for drafting. Each draft step is assumed to cost a fixed fraction of a target pass, and verification is assumed to cost the same as a normal pass. Both assumptions are optimistic under heavy load, so treat the results as an upper bound rather than a measurement.

```python runnable
def speedup(acceptance: float, k: int, draft_cost: float) -> float:
    """Theoretical speedup over one-token-at-a-time decoding."""
    tokens = (1 - acceptance ** (k + 1)) / (1 - acceptance)
    return tokens / (1 + k * draft_cost)


for acceptance in (0.5, 0.7, 0.9):
    best = max(range(1, 13), key=lambda k: speedup(acceptance, k, 0.1))
    print(f"acceptance={acceptance:.1f}  best k={best}  speedup={speedup(acceptance, best, 0.1):.2f}x")
```

The useful result is the shape of the curve, not the exact numbers. A weak drafter favours short drafts, because most of a long draft is thrown away. A strong drafter justifies longer ones. Choosing a draft length without knowing the acceptance rate is guesswork.

For scale, the authors report a 2X-3X acceleration on T5-XXL compared with the standard T5X implementation [S1]. That is the paper's own result on one model family. It is not a forecast for a different model, prompt mix or serving stack.

## Choosing a drafter

The drafter does not have to be a smaller model. The vLLM documentation lists several approaches and describes their expected gains qualitatively [S2].

| Method | What it needs | Reasonable first use |
|---|---|---|
| Draft model | A separate, compatible small model | Latency-sensitive chat with spare memory |
| EAGLE | A trained speculator for the target | Steady traffic on one main model |
| MTP | A target with native support | Models that ship with the feature |
| N-gram | No additional model | Summaries and edits that repeat the input |

N-gram drafting deserves more attention than it gets. It copies likely continuations from text already in the context, so it costs almost nothing to try. It works when the output repeats the input, as in code edits or document extraction, and does little for open-ended writing.

A separate draft model has the opposite profile. It can help with many kinds of output, but it takes accelerator memory that could otherwise hold cached context for more users. It also becomes a second artifact to version, deploy and monitor.

## Where it goes wrong

The most common mistake is benchmarking with one request at a time and then deploying to a busy server. The single-request test shows the best case, because all the spare compute is available. Under load, rejected tokens compete with real work, and throughput can fall while the latency chart for a quiet hour still looks good.

Acceptance rates also move with the workload. A drafter that suits English chat may do poorly on source code or another language. Sampling settings matter too: a higher temperature spreads probability across more tokens, which makes agreement between the two models less likely.

Finally, check what "the same output" means in your stack. The guarantee concerns the distribution, not a byte-for-byte match for every sampled response. Some serving systems also offer lossy verification modes that give up the guarantee for speed, so read the configuration carefully before promising that quality is unchanged.

## When to adopt it

Speculative decoding is a good candidate when latency per response matters, traffic is moderate, and the accelerator is waiting on memory. Start with n-gram drafting if the output repeats the input. Move to a trained or separate drafter only when measurements show a gap worth closing.

It is premature when the service is throughput-bound, when memory is already tight, or when nobody is measuring acceptance rates in production. In those cases larger batches, quantization or a smaller target model usually deserve attention first.

Before a rollout, compare latency and throughput at your real peak concurrency, split the acceptance rate by workload, and keep a switch that turns drafting off. That is a small amount of work, and it answers the question the headline speedup cannot: whether the idle compute you plan to use is really idle.

## Takeaways

- The technique trades extra compute for fewer serial passes, so it needs spare compute to work.
- Acceptance rate and draft cost determine the gain. Measure both on your own traffic.
- Published speedups describe the tested setup. Peak-load behaviour needs its own test.

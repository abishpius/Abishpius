---
title: When to split prefill and decode across processors, and what batch size really costs
cover_title: When to split prefill and decode across processors
slug: when-to-split-prefill-and-decode-across-processors-and-what-batch
date: '2027-01-01'
published_at: '2027-01-01T19:07:59-05:00'
description: 'A compute-versus-bandwidth model of LLM inference, worked through by hand: when a CPU/GPU handoff
  should pay off, how batching trades throughput for latency, and where the model fails.'
category: AI Engineering & Agents
tags:
- LLM inference
- Performance modeling
- Heterogeneous computing
- LLM serving
- On-device AI
keywords:
- prefill decode handoff threshold
- roofline model
- heterogeneous LLM inference
- KV cache bandwidth
- batch size latency trade-off
- chunked prefill
- Sarathi-Serve
- DistServe
- vLLM PagedAttention
- Llama-3.2-1B llama.cpp
- on-device inference
sources:
- id: S1
  title: Understanding the Principles and Techniques of Efficient LLM Inference
  url: https://arxiv.org/abs/2612.51084
  kind: Preprint, not peer reviewed
- id: S2
  title: 'DistServe: Disaggregating Prefill and Decoding for Goodput-optimized Large Language Model Serving'
  url: https://arxiv.org/abs/2401.09670
  kind: Preprint, not peer reviewed
- id: S3
  title: Efficient Memory Management for Large Language Model Serving with PagedAttention
  url: https://arxiv.org/abs/2309.06180
  kind: Preprint, not peer reviewed
- id: S4
  title: Taming Throughput-Latency Tradeoff in LLM Inference with Sarathi-Serve
  url: https://arxiv.org/abs/2403.02310
  kind: Preprint, not peer reviewed
- id: S5
  title: 'LLM Inference Unveiled: Survey and Roofline Model Insights'
  url: https://arxiv.org/abs/2402.16363
  kind: Preprint, not peer reviewed
- id: S6
  title: 'From Throughput to Deployment Decisions: Roofline-Based Diagnosis for On-Device LLM Inference'
  url: https://arxiv.org/abs/2602.11506
  kind: Preprint, not peer reviewed
diagram:
  title: Choosing where to run prefill and decode for one request
  description: 'Decision flow: measure phase throughputs, check whether different processors win each phase, compute
    the handoff budget, and split only if the measured handoff delay is below it.'
  nodes:
  - id: rates
    label: Measure 4 phase rates
    kind: input
  - id: flip
    label: Different winner per phase?
    kind: decision
  - id: budget
    label: Compute budget H*
    kind: process
  - id: lengths
    label: Prompt and output length
    kind: input
  - id: check
    label: Handoff below H*?
    kind: decision
  - id: handoff
    label: Measured handoff delay
    kind: input
  - id: split
    label: Split the phases
    kind: output
  - id: single
    label: Best single processor
    kind: output
  edges:
  - from: rates
    to: flip
    label: ''
  - from: flip
    to: budget
    label: 'yes'
  - from: flip
    to: single
    label: 'no'
  - from: lengths
    to: budget
    label: ''
  - from: budget
    to: check
    label: ''
  - from: handoff
    to: check
    label: ''
  - from: check
    to: split
    label: 'yes'
  - from: check
    to: single
    label: 'no'
review:
  overall: 88.8
  accuracy: 95
status: published
---

On a Xiaomi 17 running a four-bit Llama-3.2-1B in llama.cpp, the GPU processes the prompt at 744.0 tokens/s against the CPU's 326.8. During generation the order flips: 76.1 tokens/s on the CPU, 46.1 on the GPU. Those measurements are from Cai et al. (2026), as reported in [S1]. So neither processor is "the fast one", and the obvious idea is to use both.

A new preprint by Zhenyu Wang and Shahriar Nirjon asks when that is worth doing. It derives a handoff threshold: a maximum switching delay below which splitting the phases beats running everything on either processor [S1]. Applied to published measurements of 20 model–device configurations, 19 have a positive threshold, and 16 keep one under hypothetical throughput variations of ±5% [S1].

Can a model this simple guide real decisions? For a single request, it is a useful screening test if you feed it measured throughput. The totals and savings below are model predictions, though, not checked against a measured split run. For batching, the model gives useful bounds. For a shared server, it misses the main reason people separate the phases.

*The formulas and sizing numbers below are worked out from the paper's stated setup. They are not copied from its equations, and the paper's own formulation may differ in detail.*

## Why the two phases want different hardware

The roofline model says a kernel can't finish faster than its slower resource allows [S1]:

$$t \ge \max\left(\frac{F}{\Pi}, \frac{D}{\beta}\right)$$

Here \(F\) is the arithmetic work, \(\Pi\) the peak compute rate, \(D\) the bytes moved and \(\beta\) the memory bandwidth.

Prefill handles many prompt positions at once, so each weight loaded is reused across them [S1]. Decoding handles one new token per request but incurs a similar level of I/O. The DistServe authors describe prefill of non-trivial prompts as tending to be compute-bound, and decoding as constrained by memory bandwidth [S2].

One result shows the distinction well. Gope et al. (2024), as reported in [S1], found that a packed kernel on an Arm server nearly tripled prefill throughput for Llama-3 8B at batch size one, but improved decoding by less than two percent. At batch size 32, the same kernel more than doubled decoding throughput [S1]. Faster arithmetic does little while you are waiting on memory. Batching supplies the weight reuse that makes arithmetic matter again.

## The handoff threshold, derived

Let \(P\) be the prompt length and \(G\) the number of output tokens. Prefill produces the first output token, so decoding runs \(G-1\) steps. Let \(H\) be the handoff delay: making the GPU's KV cache available to the CPU in a compatible layout.

Write \(p_g, p_c\) for GPU and CPU prefill throughput, and \(d_g, d_c\) for decode throughput. Assuming constant rates, the three strategies cost:

$$T_{\text{GPU}} = \frac{P}{p_g} + \frac{G-1}{d_g}$$

$$T_{\text{CPU}} = \frac{P}{p_c} + \frac{G-1}{d_c}$$

$$T_{\text{split}} = \frac{P}{p_g} + H + \frac{G-1}{d_c}$$

Splitting must beat both single-processor options, so \(H\) must be below:

$$H^* = \min\left[(G-1)\left(\frac{1}{d_g}-\frac{1}{d_c}\right),\; P\left(\frac{1}{p_c}-\frac{1}{p_g}\right)\right]$$

The first term is the decode time saved compared with staying on the GPU. The second is the prefill time saved compared with staying on the CPU. **The smaller saving sets your budget.** A long prompt with a one-token answer has a budget of zero, however fast the GPU is.

[[DIAGRAM]]

### Working the phone example

With the Xiaomi figures:

- Decode saving: 1/46.1 − 1/76.1 ≈ 8.55 ms per decode step
- Prefill saving: 1/326.8 − 1/744.0 ≈ 1.72 ms per prompt token

Take a 1,000-token prompt and 100 output tokens. The predicted times are:

| Strategy | Prefill | Decode (99 steps) | Predicted total |
|---|---|---|---|
| GPU only | 1.344 s | 2.148 s | 3.492 s |
| CPU only | 3.060 s | 1.301 s | 4.361 s |
| Split | 1.344 s | 1.301 s | 2.645 s + \(H\) |

The budget is min(847 ms, 1,716 ms) = 847 ms. If the handoff takes 100 ms, the model predicts a saving of about 21% against GPU-only. If it takes a second, stay on the GPU.

The ratio of the two savings is also handy: 8.55 / 1.72 ≈ 5. On this device, when the prompt is more than about five times the decode length, GPU-only is the alternative to beat. Below that, it is CPU-only.

### Longer prompts also make the handoff dearer

KV state grows with the prompt, so a fixed \(H\) is optimistic. The paper considers a delay that grows linearly with prompt length and identifies a range of prompt lengths that favour switching [S1]. Write the delay as \(H = h_0 + h_1P\), with fixed cost \(h_0\) and per-token cost \(h_1\).

Suppose \(h_0\) = 50 ms and \(h_1\) = 0.2 ms per token. These are illustrative values, not measurements. For the same 100-token output:

- **Lower limit:** \(P\) > 50 / (1.716 − 0.2) ≈ 33 tokens, or the fixed cost isn't recovered against CPU-only.
- **Upper limit:** \(P\) < (847 − 50) / 0.2 ≈ 3,980 tokens, or transfer eats the decode saving against GPU-only.

If \(h_1\) exceeds 1.72 ms per token, no prompt length works. That makes the per-token handoff cost the first number to measure on your own device and runtime.

```python
def choose(P, G, p_gpu, p_cpu, d_gpu, d_cpu, h0, h1):
    """Rates in tokens/s; h0 in seconds; h1 in seconds per prompt token."""
    steps = G - 1
    handoff = h0 + h1 * P
    times = {
        "gpu_only": P / p_gpu + steps / d_gpu,
        "cpu_only": P / p_cpu + steps / d_cpu,
        "split": P / p_gpu + handoff + steps / d_cpu,
    }
    budget = min(steps * (1 / d_gpu - 1 / d_cpu),
                 P * (1 / p_cpu - 1 / p_gpu))
    return min(times, key=times.get), budget, times

# Throughputs: published phone figures. Handoff costs: assumptions.
for P, G in [(20, 100), (1000, 100), (1000, 2), (6000, 100)]:
    best, budget, times = choose(P, G, 744.0, 326.8, 46.1, 76.1,
                                 h0=0.050, h1=0.0002)
    shown = {k: round(v, 3) for k, v in times.items()}
    print(P, G, best, "budget_s=", round(budget, 3), shown)
```

Working the same four cases by hand from the formulas shows each way the decision can go:

| Prompt, output | Handoff \(50 + 0.2P\) | Budget \(H^*\) | Choice | Why |
|---|---|---|---|---|
| 20, 100 | 54 ms | 20 × 1.716 ≈ 34 ms | CPU-only | Too little prefill to speed up |
| 1,000, 100 | 250 ms | 99 × 8.55 ≈ 847 ms | Split | Handoff fits the budget |
| 1,000, 2 | 250 ms | 1 × 8.55 ≈ 9 ms | GPU-only | Almost no decoding to speed up |
| 6,000, 100 | 1,250 ms | 99 × 8.55 ≈ 847 ms | GPU-only | Transfer outgrows the decode saving |

## How much error the decision tolerates

**Throughput drift.** In the worst case at ±5%, the faster processor in each phase loses 5% and the slower gains 5%. The phone's decode saving falls from 8.55 to about 6.83 ms per step, so the example budget drops from 847 to 676 ms. That is a 20% cut from a 5% wobble, because the budget depends on a difference between rates.

It also gives a quick screen. The threshold stays positive only if the faster processor leads by more than 1.05 / 0.95, or about 10.5%, in *both* phases. A narrower lead in either one is too fragile to build on.

**Unknown output length.** You choose a strategy before knowing \(G\). The paper bounds the added latency from prediction errors [S1]. Under the constant-rate model here, each mispredicted token shifts the comparison with GPU-only by at most 8.55 ms, so missing by 50 tokens costs at most about 428 ms. Split and CPU-only decode at the same rate, so the error doesn't affect the choice between them.

## What batch size buys, and who pays

For decoding, let \(W\) be the weight bytes, \(K\) the KV bytes read per request per step, \(f\) the arithmetic per token and \(B\) the batch size. Each step reads the weights once but every request's KV history:

$$t(B) \ge \max\left(\frac{Bf}{\Pi}, \frac{W + BK}{\beta}\right)$$

Aggregate throughput is \(B/t(B)\), and each user waits \(t(B)\) per token. While \(W\) dominates, extra requests are nearly free. As \(BK\) grows, everyone slows down, and bandwidth-limited throughput can never exceed \(\beta/K\).

### A sizing example

The vLLM paper describes a 13B model on a 40 GB A100 with roughly 65% of memory holding weights and close to 30% holding KV state [S3]. That is about 26 GB and 12 GB. The remaining inputs are assumptions for a hypothetical accelerator:

- Effective bandwidth of 1.5 TB/s and effective compute of 150 TFLOP/s
- 26 GFLOP per token (two operations per parameter)
- 0.8 MB of KV per token, so 0.8 GB at 1,000 tokens of context

At 1,000 tokens of context, compute costs 0.17 ms per request per step and KV reads cost 0.53 ms, so this setup stays bandwidth-bound at every batch size. These are best-case bounds, not predictions:

| Context | Batch | Bytes per step | Step time floor | Aggregate ceiling |
|---|---|---|---|---|
| 1,000 | 1 | 26.8 GB | 17.9 ms | 56 tok/s |
| 1,000 | 8 | 32.4 GB | 21.6 ms | 370 tok/s |
| 1,000 | 15 (memory full) | 38.0 GB | 25.3 ms | 592 tok/s |
| 4,000 | 3 (memory full) | 35.6 GB | 23.7 ms | 126 tok/s |

Going from 1 to 15 requests raises the throughput ceiling about 10.6 times, while the per-token floor rises about 1.4 times. That is a good trade. Here capacity runs out before per-token latency becomes painful, and quadrupling the context cuts the ceiling by nearly 80%.

So KV memory management is a throughput feature. The vLLM authors' profiling found only 20.4%–38.2% of KV cache memory held actual token states in the existing systems they examined [S3]. Wasted KV space directly reduces \(B\). Leave headroom too: the table has no room for contexts to grow during generation.

### Prefill is what users notice

The table covers decode-only steps. Real servers also admit new prompts, and the Sarathi-Serve authors show generation stalls in vLLM, as evaluated in their 2024 preprint, lasting over several seconds [S4].

Take the same hypothetical accelerator with 11 running requests at 1,000 tokens each. They hold 8.8 GB of KV, leaving just enough of the 12 GB for a new 4,000-token prompt, which needs 3.2 GB. A decode step reads 26 + 8.8 = 34.8 GB, so its floor is 23.2 ms.

Prefilling the new prompt needs at least 4,000 × 26 GFLOP / 150 TFLOP/s ≈ 693 ms. If that runs as one block, the 11 users see a gap of at least 693 ms instead of about 23 ms.

Chunked prefill splits the prompt and mixes the pieces with ongoing decodes, which makes iteration latency nearly independent of total prompt length [S4]. The roofline view explains why this can be cheap: a bandwidth-bound decode step has idle compute. In 23.2 ms, the accelerator could process about 133 tokens. Eleven are decodes, leaving room for roughly 122 prefill tokens.

| Prefill policy | Step time floor | Iterations | Prefill time floor |
|---|---|---|---|
| One block | 693 ms | 1 | 693 ms |
| 512-token chunks | about 91 ms | 8 | about 0.71 s |
| 122-token chunks | about 23 ms | 33 | about 0.77 s |

In this idealised case, the small chunk protects ongoing users for about 11% more prefill time. Real chunks also re-read earlier KV state and carry per-iteration overhead, so treat 122 as a starting point for tuning.

## Where the simple model breaks

**The split prediction is unvalidated here.** The phone calculation combines throughputs measured separately for each phase and processor. It assumes those rates survive a mid-request switch and that \(H\) captures every cost of switching. Only an end-to-end split run can confirm that.

**It misses interference.** Put identical GPUs on both sides and \(H^*\) is zero: no phase runs faster elsewhere, so splitting never helps one isolated request. Yet DistServe splits across GPUs and gains. Its authors illustrate why with a 13B model on an A100, using a synthetic workload of 512 input and 64 output tokens. Measured as goodput, the request rate served at 90% attainment of the latency targets, a colocated GPU manages about 1.6 requests/s. A dedicated GPU reaches 5.6 for prefill or 10 for decoding, so two prefill GPUs plus one decode GPU would ideally give 3.3 per GPU, or 2.1 times more [S2]. The gain comes from removing contention and sizing each phase separately. For servers, use goodput under latency targets, not the handoff threshold.

**Peak specifications don't choose the processor.** Roofline gives lower bounds on time. The threshold depends on achieved rates, which shift with kernels and numerical precision, and the preprint highlights precision's role in processor selection [S1]. Changing quantization or runtime means measuring all four rates again.

**Rates aren't constant.** Decode slows as KV history grows, and sustained phone workloads may throttle. Either can move the real totals away from the constant-rate ones above. Measure at your real context lengths and after warm-up.

**The bottleneck moves.** The RooflineDiag preprint finds quantization most useful for memory-bound generation [S6]. But compressing weights can leave the KV cache as the dominant decode traffic [S1]. In the formula, shrinking \(W\) makes \(BK\) matter sooner.

**Energy is absent here.** A split that saves 300 ms but keeps two processors awake may be a poor trade on battery. This latency model can't tell you.

## What to do with this

- **On-device, mixed workloads:** measure four throughputs and the handoff cost at two or more prompt lengths. Consider splitting if the faster processor leads by well over 10% in each phase and the handoff uses less than about half the budget. The half is a judgement call to absorb drift. Then confirm with a timed end-to-end split before committing.
- **On-device, very short outputs:** skip the split. There is too little decode time to recover.
- **Single-server deployments:** fix KV waste first, then raise the batch size until inter-token latency or memory stops you, then tune the prefill chunk.
- **Multi-GPU services:** consider disaggregation when you can't meet first-token and per-token targets together. DistServe's authors call the transfer overhead insubstantial in modern GPU clusters [S2]; verify that on your own network.
- **Wait** if your runtime can't share or convert KV state between backends. Building that path is the real project, and the 19-of-20 result shows potential benefit, not that the handoff is cheap enough to collect it.

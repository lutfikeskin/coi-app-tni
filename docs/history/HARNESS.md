> Historical record, archived 2026-09-07. This is not an active implementation instruction. Paths, branch names, and status statements below describe the original work and may no longer exist. Current behavior and open gates are documented in [Architecture](../ARCHITECTURE.md), [Roadmap](../ROADMAP.md), and [Operations](../OPERATIONS.md).

# Harness

Explore → Plan → Worker → Critic → Promote.

- Isolate roles. A prompt that plans, implements, and critiques itself confuses its own objectives.
- Plans are an explicit DAG. The worker does **one node at a time**.
- Worker, Critic, and Promote spawn child threads. Explore and Plan stay here.
- Pick a provider/model per role in plugin settings, or per DAG node.
- Keep auditable outputs in `artifacts/`. TUIs share this harness.
- Prewalk: frontier for plan + first worker node + critic/promote; commodity for the rest.

Commands: `bb harness status|advance|set-phase|init|plan …`

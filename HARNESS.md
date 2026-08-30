# Harness

Explore → Plan → Worker → Critic → Promote.

- Isolate roles. A prompt that plans, implements, and critiques itself confuses its own objectives.
- Plans are an explicit DAG. The worker does **one node at a time**.
- Worker, Critic, and Promote spawn child threads. Explore and Plan stay here.
- Pick a provider/model per role in plugin settings, or per DAG node.
- Keep auditable outputs in `artifacts/`. TUIs share this harness.

Commands: `bb harness status|advance|set-phase|init|plan …`

# OKF knowledge skills

Recall is continuity within a session's lifetime. Some of what a session produces should outlive it — the choice you made and the two you rejected, the rule an incident earned, the term the work defined. Two skills write those into an [Open Knowledge Format](https://github.com/GoogleCloudPlatform/knowledge-catalog) (OKF) v0.2 bundle: a directory of markdown files whose frontmatter is the metadata and whose `.md` links are the graph edges.

| Skill | What it does | Example invocation |
|-------|--------------|--------------------|
| `okf-write` | Author or fix one document as OKF, then validate the bundle. | "add a doc about the retry policy to the knowledge base" |
| `okf-distill` | Read finished Claude Code and Codex sessions and write what should outlive them as nodes. | "distill the api-refactor session into the knowledge base" |

**Node types — three, and no fourth.**

| Type | Records | Must contain |
|------|---------|--------------|
| `Decision` | A choice the work made | what was decided, why, which alternatives were rejected |
| `Lesson` | A rule the work earned | the rule, and the incident that proves it |
| `Concept` | A thing or term the work defined | the definition, and why it matters |

There is deliberately no "current state" node. A record of where the work stands is false within days; the decision that produced it stays true. `okf-distill` rewrites such candidates as the decision behind them, or drops them.

**Provenance.** Each node records where it came from, in the fields OKF v0.2 §5 names: `sources` entries carrying a required `resource` URI — a session becomes `claude-session://<name-or-id>` or `codex-session://<name-or-id>` — and `generated: { by, at }`. `okf_node.py` writes both, so a node can always be traced back to the session it came from.

**Names.** The three roles are fixed; their names follow the bundle. A knowledge base that already calls its lessons `Finding` keeps doing so — the skill reads the existing documents first and only an empty bundle gets the default `Decision` / `Lesson` / `Concept`. Links are written file-relative so that Obsidian's graph view resolves them too; OKF accepts both forms, Obsidian only that one.

**Where the bundle lives.** `.acdc/okf.json` at the repo root holds one key:

```json
{"bundle": "docs/knowledge"}
```

Both skills read it, and write it once (after asking) when it is missing.

**Validation.** `okf-write/scripts/okf_check.sh <bundle> [--strict] [--graph]` runs a vendored copy of the [okf-conformance](https://github.com/Sudhakaran88/okf-conformance) validator (MIT © WitsCode, `scripts/vendor/`), so nothing is downloaded and nothing leaves the machine. It requires `node`; the rest of ACDC does not. The bundle's file set comes from git when the bundle sits in a repository, so ignored and local-only files are never counted. `--graph` writes `<bundle>/okf-graph.html`, a self-contained interactive view.

`okf-distill` reads transcripts, which are not sanitized. The skill strips hostnames, addresses, personal names, internal URLs and credentials before writing a node, and drops a node it cannot write without one — but a bundle you intend to publish deserves a read-through.

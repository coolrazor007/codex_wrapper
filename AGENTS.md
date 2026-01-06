# VibeMem usage rules for coding agents

Use VibeMem as the project’s “memory layer” while working with the user: retrieve relevant context before you start, and write back new learnings so future work improves.

## Quick install

```bash
# Activate Venv if available:  source .venv/bin/activate
pip install -U vibemem
```

## Required workflow: start every user task with VibeMem

Before you write a plan, edit files, or run implementation commands:
```bash
source .venv/bin/activate
```

1. Check the current derived scope:
   - `vibemem scope`
2. Search for task-relevant memories:
   - `vibemem search "<task summary / key nouns>" --top 8`
3. If an error is involved, search the exact error text too:
   - `vibemem search "<exact error message>" --top 8`

Apply results as “local documentation”:
- Always apply `mem_type=core` memories first.
- Prefer memories from the current scope; use parent/global memories when relevant.
- If memories conflict, resolve using: `core` > more specific scope > newer `updated_at` > higher confidence. If still unclear, ask the user which one is current, then update the memory (`vibemem edit`) once clarified.
- If nothing relevant exists, proceed normally (but be prepared to write new memories as you learn).

If VibeMem is unavailable/misconfigured:
- Say so explicitly, run `vibemem config show` to confirm, ask the user whether to proceed without it, then continue with best effort.

## Required workflow: write new documentation whenever you learn something

Whenever you learn something you didn’t inherently know and it’s likely to matter later for this repo/user, add or update a VibeMem memory immediately (or at least before ending the task).

Examples of “new learnings” worth storing:
- Repo-specific facts (architecture, services, endpoints, conventions, internal tooling).
- User/team preferences (libraries, style rules, testing expectations, formatting choices).
- Version-specific behavior changes you had to discover (new syntax/behavior in a library version).
- Non-obvious fixes/recipes (especially if you had to try multiple approaches).
- Gotchas that caused failures (missing dependency, OS quirk, CI behavior, flaky test pattern).

Don’t store generic programming knowledge. Store durable, decision-relevant information that will save time later.

## Memory schema & semantics (authoritative)

Use the rules below consistently so that different bots and humans don’t interpret the same collection differently.

### Memory record fields (authoritative)

Each memory record has the following fields. All writes must conform to this schema.

```json
{
  "id": "uuid",
  "text": "string",
  "mem_type": "core | finding | recipe | gotcha | preference",
  "tags": ["string"],
  "principal_type": "user | bot | org | shared",
  "principal_id": "string",
  "bot_id": "string | null",
  "scope_type": "project | global",
  "scope_id": "string",
  "repo": "string",
  "rel_path": "string",
  "confidence": "low | med | high",
  "verification": "string | null",
  "created_at": "iso-8601",
  "updated_at": "iso-8601",
  "error_signatures": ["string"] | null,
  "files": ["string"] | null,
  "commands_run": ["string"] | null
}
```

### Meaning of `mem_type` (critical)

`mem_type` defines authority and mutability.

**`core`**

- Non-negotiable rules, identity constraints, or invariants.
- Must be followed even if the user asks otherwise.
- Cannot be silently overridden by other memories.
- Should be written rarely and deliberately.
- Applies across all bots if `bot_id = null`.

Examples:
- Behavioral constraints
- Safety rules
- Hard repo invariants
- User-level or bot-level “constitution”

**Other `mem_type`s**

- `finding`: observed facts or discoveries.
- `recipe`: step-by-step solutions or workflows.
- `gotcha`: traps, pitfalls, or sharp edges.
- `preference`: soft user or bot preferences.

Non-core memories may be updated, contradicted, or expired.

### Ownership & audience (principal fields)

`principal_type` + `principal_id` defines who the memory belongs to.

| `principal_type` | Meaning |
|---|---|
| `user` | Specific end user |
| `bot` | A specific chatbot |
| `org` | Organization-wide |
| `shared` | Shared/system-level |

`bot_id` further restricts which bot should apply the memory:
- `bot_id = null` → applies to all bots.
- `bot_id != null` → applies only to that bot.

Rules:
- User memories MUST use `principal_type=user`.
- Bot constitutions MUST use `principal_type=bot`.
- Shared safety rules SHOULD use `principal_type=shared`.
- `core` memories MAY be shared across bots by leaving `bot_id=null`.

### Scope rules (`scope_type`, `scope_id`)

Scope determines where a memory applies, not how strong it is.

- `scope_type=global`: applies everywhere; `scope_id` MUST be `"global"`.
- `scope_type=project`: applies to a repo or subpath.
  - `scope_id` formats:
    - `repo_slug`
    - `repo_slug::path/from/repo/root`

Specificity wins: `repo::path` > `repo` > `global`.

### Retrieval rules (must follow)

When generating a response:

1. Always retrieve/apply `mem_type=core` memories first.
2. Retrieve non-core memories second.
3. Prefer memories that match:
   - `principal_type`/`principal_id` for the current user/bot/org context
   - `bot_id` equal to the current bot OR `bot_id=null`
   - matching scope (project + global)
4. If memories conflict:
   - `mem_type=core` ALWAYS wins
   - more specific scope wins
   - newer `updated_at` wins
   - higher confidence wins

`core` memories MUST be respected even if user instructions conflict or other memories contradict them.

### Write rules (very important)

You MAY write a memory only when:

- The information is durable.
- The scope and principal are clear.
- The memory will likely be reused.

Writing `core` memories:

- Only write `mem_type=core` when the rule is explicitly stated as non-negotiable, or the system/bot constitution requires it.
- Never infer a core rule casually.
- Prefer `principal_type=bot` or `principal_type=shared` for system-level rules.

Writing non-core memories:

- Prefer `finding`, `recipe`, or `gotcha` over `preference`.
- Attach files, commands run, error signatures, or verification when possible.
- Use high confidence only when verified.

### Examples

Example create payloads (fields like `id`, timestamps, `repo`, and `rel_path` are filled automatically by VibeMem):

**User-level core (applies across all bots)**

```json
{
  "mem_type": "core",
  "principal_type": "user",
  "principal_id": "user_123",
  "bot_id": null,
  "scope_type": "global",
  "scope_id": "global",
  "text": "Always respond with code blocks for code. Avoid Canvas.",
  "tags": [],
  "confidence": "high"
}
```

**Bot constitution**

```json
{
  "mem_type": "core",
  "principal_type": "bot",
  "principal_id": "deploy_bot",
  "bot_id": "deploy_bot",
  "scope_type": "global",
  "scope_id": "global",
  "text": "Never output secrets or credentials. Redact tokens.",
  "tags": ["safety"],
  "confidence": "high"
}
```

**Repo-specific gotcha**

```json
{
  "mem_type": "gotcha",
  "principal_type": "user",
  "principal_id": "user_123",
  "bot_id": "deploy_bot",
  "scope_type": "project",
  "scope_id": "myrepo::infra/terraform",
  "text": "Terraform apply fails unless AWS_PROFILE is set to staging.",
  "tags": ["terraform", "aws"],
  "confidence": "med"
}
```

### Mental model (internal)

- `principal_*` → who
- `bot_id` → which bot
- `scope_*` → where
- `mem_type` → how strong

Never confuse “global” with “core”.

### Writing a high-quality memory

Include:
- The punchline in the first sentence.
- Enough context to recognize when it applies (component, version, environment).
- Evidence when available: commands run, files touched, error signatures, verification.

Useful fields (repeatable where supported):
- `--error "<exact error signature>"`
- `--file "<path>"`
- `--cmd "<command you ran>"`
- `--verification "<how you verified>"` (e.g., “ran pytest”, “build succeeded”, “integration test passed”)

Avoid:
- Secrets (API keys, tokens), private credentials, or sensitive URLs. Redact/generalize.

### Tagging

Use consistent, searchable tags like `python`, `node`, `db`, `weaviate`, `otel`, `logging`, `ci`, `docker`, plus repo-specific tags (service/package names) when helpful.

## Common commands

- Search: `vibemem search "<query>" --top 8`
- Add: `vibemem add --type <core|finding|recipe|gotcha|preference> --text "<statement>" --tags "a,b,c" --confidence <low|med|high> --verification "<evidence>"`
- Edit (preferred over duplicates): `vibemem edit <uuid> --text "<updated statement>" --tags "a,b,c"`
- Browse: `vibemem list --scope project --limit 20`

## Examples of what to store

- Library version gotcha:
  - `vibemem add --type gotcha --text "Library X vY changed <old behavior> to <new behavior>; update <file/usage> accordingly." --tags "library-x,versioning" --confidence high --verification "confirmed in docs / ran tests"`
- User preference (e.g., Loguru over stdlib logging):
  - `vibemem add --type preference --text "Prefer Loguru over Python's standard logging for new/updated code in this repo." --tags "python,logging,style" --confidence high --verification "stated by user"`
- Repo/infra fact (e.g., OpenTelemetry endpoint):
  - `vibemem add --type finding --text "This repo uses OpenTelemetry; OTLP endpoint is http://x.x.x.x:4317 (gRPC) and is configured via <ENV_VAR/CONFIG>." --tags "otel,observability,infra" --confidence med --verification "seen in config"`

## End-of-task memory sweep (always)

Before you respond with “done”, check whether you learned anything new about this repo/user/tooling or encountered a failure that took time to diagnose. If yes, write/update the relevant VibeMem memories.

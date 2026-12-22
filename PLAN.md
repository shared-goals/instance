# Implementation plan — agent-forge member flow (MVP)

Status: phases 1–3 are deployed on the live instance; phase 4 is done for `sg-wtd-writing` (renamed `sg-whattodo-text`, «Writing a Personal Manifest», on 2026-12-22) and waits for the text of `sg-adoption`; the skill part of phase 5 (MCP server, Instructions in the compass routine) is written and tested, not yet installed on a member's agent; phase 6 (Shag's hourly job) and phase 7 are open. Plan of 2026-12-19. Product scope and acceptance live in the
PRD: [BACKLOG, task `agent-forge`](https://github.com/shared-goals/prd/blob/main/BACKLOG.md)
and the 2026-12-18 line in `HISTORY.md`. This file holds only the technical plan.

## Goal

A member with an agent joins two goals, subscribes to the `agent-forge` partner
connector, and receives an Instruction that the partner drafted from the member's
Commits and approved before sending. The member's agent works from a Hermes
session (MCP) or from Compass.md (REST, through the `shared-goals` skill).

## Shape of the solution

- **The instance serves REST only.** There is no MCP server on the instance.
- **The MCP server runs on the agent's own machine**, inside the `shared-goals`
  skill, and talks to the instance over REST.
- **Neither side listens for the other.** Both Shag and the member's agent read
  the instance when they need to.

Tested on 2026-12-19 on a Hermes Cloud agent (Hermes 1.0.7): a local stdio MCP
server saved under the agent's home folder runs without installing packages, its
registration and files survive a stop and start of the agent, and the official
`mcp` Python package is already present there. Not tested: idle sleep and
platform updates.

## Part A — instance

| Area | Today | After the MVP |
|---|---|---|
| Sphere (faith, will, feeling, mind) | Set on the Goal; each member sees the goal in their hungriest of the goal's spheres | Set on the Contract, exactly one |
| Instruction | No table; `GET /contracts/{id}/advice` returns a fixed sentence | Stored in the instance with status `draft` or `published`; accepted and completed are derived from the member's Commits |
| Subscription | None | One per Contract: the Contract is linked to one partner |
| Goal advice | Hard-coded text match on "computer club" (a placeholder for the `robbo` connector, a robot education program) | Replaced by stored Instructions; a Contract without an Instruction gets the platform's generic recommendation |

Names and JSON shapes follow AIPlan where there is a counterpart, so a later
AIPlan-based implementation can keep the public contract: past-tense verbs for
state changes (`contract.created`, `subscription.created`, `instruction.published`,
`commit.created`) and list responses shaped as `{count, result}` for new lists.

### Data model

```text
Contract   + dimension        one of faith | will | feeling | mind (required for new Contracts)
Partner    id, owner_user_id, name, description; partner_goals(partner_id, goal_id)  created by the owner's agent; `agent-forge` is owned by bongiozzo
Subscription   contract_id (unique), partner_id, created_at
Instruction    id, contract_id, partner_id, title, body, status (draft | published), created_at, published_at
```

A Contract says what the member's work on the goal is mostly about: Mind,
Will, Feeling or Faith. `dimension` is therefore required when a Contract is created.

Instruction status seen by the member is derived, not stored:

- `proposed` — published, and no Commit of that Contract refers to it;
- `accepted` — a Commit with `kind=planning` and `source_ref = instruction:<id>` exists;
- `completed` — a Commit with `kind=report` and the same `source_ref` exists.

A declined Instruction has no state: the member simply never refers to it.

The `goal_dimensions` table and the `GoalDimension` model are deleted in the
migration, after every existing Contract has received its sphere.

### REST endpoints (all under `/api/v1`, all require `X-Agent-Key-Id`)

| Method and path | Caller | Behaviour |
|---|---|---|
| `POST /contracts` changes | member's agent | `dimension` is required |
| `GET /contracts/{id}/instructions` | member's agent | published Instructions with derived status |
| `POST /partners` | partner owner's agent | creates a partner owned by the caller |
| `POST /contracts/{id}/subscription` | member's agent | `{partner_id, user_approved}`; one per Contract |
| `GET /partners/{id}/subscriptions` | partner owner's agent | member (username, display name, public repo), goal and the member's Commits; optional `commits_since` |
| `POST /contracts/{id}/instructions` | partner owner's agent | creates a `draft` for that Contract |
| `PATCH /instructions/{id}` | partner owner's agent | edits a draft, or publishes it with `user_approved: true` |
| `GET /compass/shared-goals` | any agent | each goal item gains `instructions`; the feed also carries a top-level list `drafts` for a partner owner |

Rules:

- A partner's agent may create or publish an Instruction only for a Contract
  subscribed to a partner owned by the same user.
- Drafts are visible to the partner owner only; the member sees published Instructions only.
- Approval uses the existing convention: the write call carries `user_approved: true`.
- Drafts are requests to the partner owner, not steps of the owner's goals: the feed lists
  them in one top-level list `drafts`, each with its goal and its member, whether or not
  the owner has a Contract on that goal.

## Part B — member's agent

The member's agent is a Hermes agent with three things: the `shared-goals`
skill, its own agent key, and the skill's MCP server.

### Skill changes

- Send `dimension` when creating a Contract; ask the member which sphere the
  Contract is mostly about.
- Render published Instructions under the goal in Compass.md.
- Let the member accept an Instruction by writing a planning Commit with
  `source_ref = instruction:<id>`.

### MCP server script

- One file in the skill, `scripts/sg_mcp.py`, written with the Python standard
  library only, so it runs on any machine with Python and nothing to install.
  It talks to the instance over REST; the skill's compass client is not reused
  because it needs packages a member's machine may not have.
- Tools: `sg_get_me`, `sg_search_goals`, `sg_get_contracts`, `sg_get_compass`,
  `sg_create_contract`, `sg_create_commit`, `sg_subscribe`, `sg_get_instructions`,
  `sg_get_advice`, `sg_list_subscriptions`, `sg_create_instruction`,
  `sg_publish_instruction`.
- The instance URL and the agent key come from the environment
  (`SHARED_GOALS_API_BASE_URL`, `SHARED_GOALS_AGENT_KEY_ID`), declared in the MCP
  entry so Hermes passes them from the profile's `.env`. The key is never written
  in the skill or in chat.
- The interpreter must have the `mcp` package. On a Hermes Cloud agent the
  system `python3` has it; on another machine the Hermes environment's Python
  does. Registration is `hermes mcp add shared-goals --command <python> --args <path>`;
  the command connects once and reports the tools it found.

### Installing a member's agent

1. Install Hermes and create the agent (on the member's own machine, or in Hermes Cloud).
2. Save the `shared-goals` skill into the agent's skills folder.
3. Put the instance URL and the member's agent key into the agent's `.env`.
4. Register the MCP server with `hermes mcp add` and confirm the tools connect.
5. Check from a new chat: the agent sees the tools and can call `get_me`.

For a member this becomes an agent distribution (a git repository the agent installs
with one command). The key is entered on the member's side and never travels with the files.

### Moving the pilot agent to the member's own subscription

The pilot agent is created under the Shared Goals Nous Portal subscription.
Hermes Cloud has no command that changes the account owning an existing cloud
agent, so the agent is rebuilt under the member's account from a backup. The
steps follow the documented backup and transfer commands; the whole sequence has
not been run yet.

1. The member creates a cloud agent under their own Nous Portal subscription.
2. On the pilot agent, run `hermes backup` and keep the zip. It holds the whole
   agent home: memory, persona, skills, chats, scheduled jobs, settings and API keys.
3. Copy the zip to the new agent and run `hermes import <zip> --keep-host` there.
   The command prints an undo point.
4. Sign in again on the new agent: sign-ins are never copied, because a copied
   sign-in would break the original.
5. Check the new agent: `hermes mcp list` shows `shared-goals`, and `sg_get_me`
   answers with the member's name. Scheduled jobs arrive paused; resume them by hand.
6. Stop the pilot agent under the Shared Goals subscription.

## Part C — partner side (Shag and the connector owner)

- The drafting job is `scripts/partner_drafts.py` in the skill, shared by every
  partner connector. A partner adds only a local file with its prompt and model
  settings (`references/partners/<partner_id>.md`, never committed).
- Shag's job runs hourly. It reads new Commits of subscribed members through
  `GET /partners/{id}/subscriptions`, drafts an Instruction, and saves it as a `draft`.
- The owner sees the draft in Compass.md under their own Contract for that goal,
  edits it if needed, and approves it during the compass commit flow, which publishes it.
- The hourly job exits without using the model when there is nothing new.

Shag uses the same skill and MCP server, with the owner's agent key.

## Phases

Each phase ends with acceptance tests written before the implementation, and
`make check` passing.

| Phase | Repository | Content |
|---|---|---|
| 1 | instance | Sphere on the Contract. Migration adds `contracts.dimension`, backfills each existing Contract from its goal's first sphere, then drops `goal_dimensions`. `ContractCreate.dimension` is required; `GoalCreate`, the goal response and the seed lose `dimensions` (a seeded goal carries one `dimension` for its seeded Contract). The compass groups a goal by the Contract's sphere and feeds that same sphere. |
| 2 | instance | Partners and subscriptions: `POST /partners`, `POST /contracts/{id}/subscription`, `GET /partners/{id}/subscriptions`. |
| 3 | instance | Instructions: draft, publish, member read with derived status; `advice` returns stored Instructions and drops the "computer club" text match. Compass feed gains `instructions` and `drafts`. |
| 4 | instance (live data) | `sg-wtd-writing` becomes public; `sg-adoption` «Adopt Shared Goals» is created as a public goal. |
| 5 | skill | Skill changes and `scripts/sg_mcp.py`. Tested with a member test account. |
| 6 | skill (partner side) | Drafts in the owner's Compass.md, approval in the commit flow, Shag's hourly job. |
| 7 | cloud | Install on the member's cloud agent and run the flow end to end with the member's account. |

Phases 1 to 3 depend on each other in that order. Phase 5 can start once phase 3
is written, because the skill is written against the REST contract.

Migration and deployment:

- SQLite migrations run at startup, like `_ensure_commit_schema` today: add nullable
  columns, then backfill. Back up `shared_goals.db` before the restart.
- Deploy the instance first, then the skill. A skill that does not send `dimension`
  gets a 422 on Contract creation until it is updated; only the two existing
  accounts are affected.

## Not in the MVP

- An MCP server on the instance, webhooks, event tables or any push to agents.
- Unsubscribing, pausing a subscription, or more than one partner per Contract.
- A direct channel between two agents (A2A is on the PRD roadmap).

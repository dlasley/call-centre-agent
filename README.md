# Call Centre Agent

An agentic customer service chat workflow built on [n8n](https://n8n.io). A user chats with an AI agent that has three tools: knowledge base search, account lookup, and refund requests. Refund requests are held for human approval in Slack before the agent tells the customer the outcome.

It is a demo. The CRM is mock data, the refund step is a stub, and the chat trigger has no authentication (see [Known limits](#known-limits)).

The fictional company is **Moya Ping**, a South African mobile network operator. It has no connection to any real company.

What the workflow demonstrates:

- A tool-calling agent with a separate tool for each capability
- RAG retrieval from a Pinecone vector store using OpenAI embeddings, exposed to the agent as a tool
- A human-in-the-loop (HITL) approval step in Slack before a refund request is answered
- Account lookup done by code (a JavaScript tool node), not by the LLM
- Tool usage recorded in execution metadata and used to log time saved to n8n Insights
- Claude Sonnet as the LLM

## Architecture

![Moya Ping workflow](workflow/ask-moya-ping.png)

```
Chat trigger (n8n chat)
    └── AI Agent (Claude) + Chat Memory (buffer window)
            ├── Knowledge Base tool  →  Pinecone vector search (RAG)
            ├── Customer Lookup tool →  mock CRM (Code node)
            └── Refund Request tool  →  Slack HITL approval
                    └── Process Refund (runs after approval, returns a fixed confirmation string)

Agent output → Route by Tool Used
    ├── CRM path       → Time Saved: Account Lookup  (3 min)
    ├── Refund path    → Time Saved: Refund Request   (5 min)
    └── KB path        → Time Saved: Knowledge Base   (1 min)
```

The only entry point is the n8n chat trigger. The workflow has 13 nodes.

**Key n8n features used:**

| Feature | Role |
|---------|------|
| AI Agent node | Orchestrates tool selection and conversation |
| Vector Store (Pinecone) | RAG over 35 KB articles |
| Slack HITL Tool | Human approval gate for refund requests |
| Time Saved nodes | Per-branch time-saved logging in n8n Insights |
| Switch node + customData | Routes post-agent flow based on which tools recorded a call |

## Tool Design

### Knowledge Base
A Pinecone vector store exposed as a retrieval tool. The tool description scopes it to general product questions (plans, pricing, network coverage, troubleshooting, billing policy, roaming, SIM, devices, FAQ) so the agent knows when to use it instead of the CRM. Embeddings come from OpenAI.

### Customer Lookup (CRM)
A JavaScript code tool that takes an account number and returns one of three hardcoded account objects (customer name, plan, data remaining, balance due, next billing date, status, loyalty tier). The LLM relays the returned data; it does not generate it. The system prompt tells the agent to ask the customer for their account number before using this tool.

The tool appends `crm` to a `toolsUsed` list in execution `customData` when an account is found.

### Refund Request
A Slack HITL tool that posts an approval request to a Slack channel and waits for a human to approve or deny before returning a result to the agent. The system prompt tells the agent to gather the reason and approximate amount from the customer first, and to relay the result without calling the tool again.

On approval, the Process Refund tool runs. It is a stub: it appends `refund` to `toolsUsed` and returns the text "REFUND COMPLETED ..." to the agent. It does not call a payment system or any other API.

---

## Design Decisions

- **Separate tools per capability.** General questions, account lookups and refunds use different data sources and carry different risk, so each is its own tool.
- **Human approval before a refund is confirmed.** The Refund Request tool is a Slack HITL node, and the agent is only told the outcome after a person responds in Slack. The approval gate is real; what happens after approval is the stub described above.
- **Account data from code.** The CRM tool returns JSON from a code node, so the agent does not invent account details.
- **Tool usage tracking for time-saved logging.** The CRM and Process Refund tools write to `toolsUsed` in `$execution.customData`. After the agent finishes, a Switch node reads it and routes to a Time Saved node (3 minutes for an account lookup, 5 for a refund). The Knowledge Base tool records nothing, so the KB branch fires when `toolsUsed` is empty: any turn that used neither the CRM nor the refund tool, including a greeting. The minute values are fixed constants, not measurements. The Switch is set to match all outputs, so a conversation that used both tools logs 3 + 5 minutes.
- **Account number prompt.** The system prompt tells the agent to ask for an account number before looking one up. This is a prompt-level step only. There is no session to check it against (see below).

---

## Prerequisites

- An n8n instance. The export uses the Slack HITL tool node and agent node version 3.1; the minimum n8n version that imports it has not been tested.
- OpenAI account (embeddings: `text-embedding-3-small`, swap for any supported model)
- Anthropic account (LLM: `claude-sonnet-4-6`, swap for any supported model)
- Pinecone account (the script creates a serverless index)
- Slack workspace with a channel for refund approvals

## Setup

### 1. Load the knowledge base into Pinecone

```bash
cd kb
OPENAI_API_KEY=sk-...  PINECONE_API_KEY=pcsk_...  python3 generate_kb.py --upload
```

The script reads both keys from the environment. If you keep them in Infisical instead, run `infisical init` once in the repo root (it writes a gitignored `.infisical.yaml`), then:

```bash
cd kb
infisical run --env=prod -- python3 generate_kb.py --upload
```

This creates a serverless Pinecone index named `moya-ping-kb`.

```bash
# Options
--index moya-ping-kb   # index name (must match n8n credential config)
--cloud aws               # aws | gcp | azure
--region us-east-1        # must be valid for the chosen cloud
--model text-embedding-3-small
```

### 2. Import the workflow into n8n

1. Open your n8n instance
2. Go to **Workflows** > **Import from file**
3. Select `workflow/ask-moya-ping.json`
4. Wire up credentials (see below)

### 3. Configure credentials

The workflow uses four credential types. The placeholder IDs in the JSON (`YOUR_*_CREDENTIAL_ID`, `YOUR_SLACK_CHANNEL_ID`) must be replaced by selecting your own credentials and channel in the n8n UI after import.

| Credential | Used by | Notes |
|------------|---------|-------|
| Anthropic API | Claude LLM node | Swap for a different LLM of your choice |
| OpenAI API | Embeddings node | Required (or equivalent) for Pinecone vector search |
| Pinecone API | Knowledge Base node | Set index name to `moya-ping-kb` |
| Slack OAuth2 | Refund Request (HITL) | Set the channel to your approval channel |

### 4. Activate and test

1. Activate the workflow
2. Open the chat trigger URL (or use the n8n chat widget)
3. Try these test prompts:
   - "What prepaid plans do you offer?" (KB path)
   - "What's my balance?" then provide an account number when prompted (CRM path)
   - "I was charged twice last month, I'd like a refund of R149" (HITL path)

## Test accounts

The mock CRM contains three hardcoded accounts, numbered 1, 2 and 3. The sessions below are illustrative transcripts, not captured runs.

### Account 1: Sarah Mokoena
- **Plan:** Moya Pro 48 (R599/month) · **Loyalty tier:** Moya Gold
- **Data:** 18.4 GB remaining of 60 GB · **Balance due:** R142.30

**Example session, data usage query:**
> **User:** Hi, I'd like to check my remaining data.
> **Agent:** I can help with that. Could you please confirm your account number?
> **User:** It's 1.
> **Agent:** Thank you, Sarah. You're on the Moya Pro 48 plan and currently have **18.4 GB** remaining out of your 60 GB monthly allowance. Your next billing date is 1 April 2026. Is there anything else I can help you with?

---

### Account 2: Thabo Dlamini
- **Plan:** Moya Plus (R149/month) · **Loyalty tier:** Moya
- **Data:** 0.3 GB remaining of 5 GB · **Balance due:** R0.00

**Example session, low data:**
> **User:** I keep running out of data every month.
> **Agent:** I can look into that for you. Could you please confirm your account number?
> **User:** 2.
> **Agent:** Thank you, Thabo. You're on the Moya Plus plan and you have only **0.3 GB** remaining this month. I can walk you through our higher-tier plans if you'd like.

---

### Account 3: Lerato van der Merwe
- **Plan:** Moya Business (R899/month) · **Loyalty tier:** Moya Platinum
- **Data:** 72.1 GB remaining of 100 GB · **Balance due:** R899.00 (overdue)

**Example session, general query, then refund request:**
> **User:** Hi, what's your refund policy?
> **Agent:** Refunds are available for duplicate payments, billing errors, service outage credits and unused data on cancellation. Every request is reviewed by a team member. Refunds under R500 are typically approved within 2 hours, and larger ones can take up to 48 hours. Is there something specific on your account you'd like to raise?
> **User:** Yes, I think I was double-charged last month and I'd like to request a refund.
> **Agent:** I can raise that for you. Could you please confirm your account number?
> **User:** 3.
> **Agent:** Thank you, Lerato. I've submitted a refund request for the duplicate charge. A team member will review it, and I'll let you know the outcome in this chat.

---

## Known limits

- **No authentication on the chat trigger.** It is set to public, so there is no logged-in session. The CRM tool looks up whichever account number is typed, so anyone can read any of the three accounts by typing 1, 2 or 3. The workflow has no rate limiting.
- **Mock CRM.** Three hardcoded accounts in a code node.
- **Refund processing is a stub.** Approval in Slack is real; the refund itself is not processed anywhere.
- **Chat channel.** The only channel is the n8n chat trigger. Some KB articles mention WhatsApp, Telegram, buying bundles and other capabilities that this workflow does not have. They are sample content, not features.
- **Time-saved values are fixed constants.** See Design Decisions for how the KB branch is chosen.
- **In-memory chat history.** The Chat Memory node is a buffer window with default settings.
- **No tests.** The repo contains the workflow export, the KB script and the KB articles only.

## Customising

**Swap the LLM:** Replace the Claude LLM node with any n8n-supported chat model (OpenAI, Gemini, Mistral, etc.). Update the system prompt accordingly.

**Replace the mock CRM:** The Customer Lookup tool is a Code node with three hardcoded accounts. Replace the `accounts` object with a live HTTP Request node pointing at your CRM API.

**Add more KB articles:** Edit `kb/moya_ping_kb_articles.json` and re-run `generate_kb.py --upload`. The script upserts by ID so existing vectors are overwritten.

**Persistent memory:** Replace the Chat Memory node with the MongoDB or Redis memory node.

## Time Saved logging

The three Time Saved nodes log per-execution time savings to n8n Insights:

| Branch | Minutes saved |
|--------|--------------|
| Knowledge Base | 1 |
| Account Lookup | 3 |
| Refund Request | 5 |

Adjust the `minutesSaved` values in each node to match your own baseline handle times. Totals are visible in the n8n Insights view.

## License

MIT

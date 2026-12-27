# Diligence Desk

Diligence Desk checks what a startup claims in its pitch against the startup's own documents. You upload the files, two AI agents find the claims and the evidence, Python does the checking, and a person makes the final decision.

In every diagram, **orange** marks where the AI model decides, a **solid** box is code, and a **dashed** box is a person or an outside service.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/overview-dark.png">
  <img alt="How it works: upload, read and mask, find the claims, find the proof, check and decide, a person decides" src="docs/images/overview.png">
</picture>

**Contents:** [Scope](#scope) · [Demo](#demo-in-five-minutes) · [Architecture](#architecture) · [How a check runs](#how-a-check-runs) · [The agents' tools](#the-agents-tools) · [How a claim is proved](#how-a-claim-is-proved) · [Sign-in](#sign-in-and-private-data) · [Key decisions](#key-decisions) · [Run it locally](#run-it-locally) · [Deployment](#deployment) · [Project structure](#project-structure) · [Cost per check](#cost-per-check) · [Governance and security](#governance-and-security) · [Next steps](#next-steps-to-enhance-the-agent)

## Scope

| It does | It does not |
|---|---|
| Read PDF and CSV files, up to 20 files and 100 pages per company | Read scanned pages. They are marked for a person to read |
| Check revenue, growth, contracts, ownership and fundraising claims | Give investment or legal advice |
| Look for risks nobody asked about, such as missing IP assignments, low runway or unsigned contracts | Search the web or use anything outside the uploaded files |
| Show the exact line behind each finding | Decide for you. The final decision is always a person's |

## Demo in five minutes

1. **Create an account** and confirm it with the emailed code.
2. **Add a company** and upload its files, including the document with its claims. Use invented files, not real ones: `make fixtures` creates some.
3. **Start a check** and watch each step happen live.
4. **Open Results.** Each claim gets one line. Open one to see the source page with the line highlighted.
5. **Open Issues** and answer what the check could not settle.
6. **Record your decision** and open the report, which prints to PDF.

A healthy company and a risky one make a good pair: the first should end in PASS, the second in FAIL.

## Architecture

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/architecture-dark.png">
  <img alt="System architecture: the browser, CloudFront, Cognito, API Gateway, two Lambda functions, S3, DynamoDB and Bedrock" src="docs/images/architecture.png">
</picture>

| Part | Built with | Why |
|---|---|---|
| Website | React, TypeScript, Vite, PDF.js | Shows the original page beside each finding |
| API | FastAPI on AWS Lambda | Short requests, and no server to look after |
| Worker | A second Lambda function | A check takes longer than a web request may last, so it runs in the background |
| AI agents | Microsoft Agent Framework | Clear steps, and one place to enforce limits on every AI call |
| AI model | Amazon Nova Lite on Bedrock | Low cost, and it runs in Sydney with the rest of the data |
| Storage | S3 for files, DynamoDB for records | Pay per use, and private by default |
| Accounts | Amazon Cognito | Sign-up, sign-in and password reset without storing passwords |
| Infrastructure | Terraform, GitHub Actions | Everything can be rebuilt from this repository |

## How a check runs

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/workflow-dark.png">
  <img alt="One check: prepare the documents, two agents find the claims and the evidence, Python checks and decides, show the result" src="docs/images/workflow.png">
</picture>

Only part 2 uses AI. The rules for PASS, FLAG and FAIL are in [`config/policy.yaml`](config/policy.yaml), so a limit can be changed without touching the code.

## The agents' tools

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/tools-dark.png">
  <img alt="The claims agent has record_claims. The investigator has search_documents, read_documents and record_evidence" src="docs/images/tools.png">
</picture>

The agents decide what to look for, what to open and which lines matter. The tools do the checking, so an agent can't skip it. The maths and the final answer are not tools: Python always runs them after the agents finish.

## How a claim is proved

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/evidence-dark.png">
  <img alt="An invented example: the agent opens a document with one tool, points to a line, a second tool checks and copies it, and Python does the maths" src="docs/images/evidence.png">
</picture>

This is the most important design choice. Early versions let the model retype figures and quotes, and it made copying mistakes. Now it can only point to a line it was shown, so it can't invent a number or a source.

**Live results on invented companies:** 4 of 4 healthy ones ended in PASS and 3 of 3 risky ones in FAIL. A check cost about a tenth of a US cent. This is a small sample, not a guarantee.

## Sign-in and private data

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/sign-in-dark.png">
  <img alt="Sign-in: Cognito page, one-time code, API Gateway check, 12-hour session, and the checks on every request" src="docs/images/sign-in.png">
</picture>

- Names, emails, phone numbers and addresses are masked **before** any text reaches the AI model.
- Files stay in a private bucket, open only through links that expire within minutes, and are deleted after 30 days.
- Each person can run 10 checks a day, and everyone together 50, so the cost stays bounded.

## Key decisions

| Decision | Reason | Trade-off |
|---|---|---|
| Python gives the answer, not the AI | The same evidence always gives the same result, and the rules can be read | New kinds of checks need code |
| The agent cites line ids only | It can't invent figures or quotes | It can still miss a relevant line |
| Missing evidence is never a PASS | A gap must be seen by a person | More results end in FLAG |
| Two agents with few tools | A small, cheap model works well with one clear job | Less freedom to explore |
| Serverless | Almost no cost when idle | The first request after a quiet spell is slower |
| Everything in one AWS region | Company data stays in Sydney | Fewer models to choose from |
| Wording comes from fixed text, not the AI | The report and the screen always agree | Less varied language |

## Run it locally

It runs offline and free, with a stand-in for the AI model and invented companies. You need macOS, Linux or WSL, with [uv](https://docs.astral.sh/uv/) and Node 22.

```bash
make setup    # install everything
make dev      # start the app with two invented companies
```

Open http://127.0.0.1:5173, enter any name and start a check. Results from the stand-in model are marked **MOCK**.

| Command | What it does |
|---|---|
| `make test-backend` | Python tests and code style |
| `make test-web` | Web tests and production build |
| `make test-e2e` | A full run through the app in a real browser |
| `make test-infra` | Terraform tests, without touching AWS |
| `make evaluate` | Scores the results against known answers |
| `make fixtures` | Creates invented company files in `.localdata/fixtures/` |

## Deployment

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/deployment-dark.png">
  <img alt="Deployment: push, checks, short-lived AWS access, plan and guard, update, live check" src="docs/images/deployment.png">
</picture>

First-time setup:
1. Apply `infra/bootstrap` once by hand. It creates the state bucket and the roles that everything else uses.
2. Add its outputs as GitHub repository variables. They are listed at the top of [`deploy.yml`](.github/workflows/deploy.yml).
3. Push to `main`.

Paid AI calls stay off until the variable `WORKER_ENABLED` is set to `true`.

## Project structure

```
frontend/              Website
  src/pages/           Company list, company and check screens
  src/report/          The readable report
backend/
  api/                 Web API: sign-in, companies, uploads, checks, decisions
  worker/              Background jobs: read files, run a check
  diligence/           The check itself
    workflow.py        The six steps
    agents/            The two AI agents, and the limits on them
    redaction.py       Masks personal details
    citations.py       Checks each cited line
    calculations.py    The maths
    gate.py            PASS, FLAG or FAIL
  adapters/            Bedrock, S3 and DynamoDB, and their local stand-ins
config/                Policy, limits and evidence rules, in plain YAML
infra/                 Terraform: bootstrap (once) and app (every deploy)
tests/                 Tests and the generator of invented companies
scripts/               Build, test and deploy helpers
docs/                  Governance and security note, and the images above
```

## Cost per check

| | AI cost (US$) |
|---|---|
| Typical check | about $0.001 |
| Most one check can cost | about $0.008 |
| Most in one day, at the limit of 50 checks | about $0.38 |

The typical figure is the average of seven live checks on invented companies. The other two follow from the token limits in [`config/budget.yaml`](config/budget.yaml). All use the Nova Lite prices for Sydney, before tax, and leave out the small AWS charges for hosting and storage.

## Governance and security

A two-page note covers the Australian privacy, financial services and AI rules that may apply, how the design addresses each one, and the gaps that remain.

- [Read it on GitHub](docs/governance-and-security.md)
- [Open the PDF](docs/governance-and-security.pdf), the same text for printing or sharing

The controls it describes are built in: everything runs in Sydney, personal details are masked before the AI sees them, stored data is encrypted, each part has only the access it needs, and every AI result and human decision is recorded.

## Next steps to enhance the agent

This is a working demo. These steps would make it ready for real use:

1. **Finish the privacy work.** Complete a privacy impact assessment, a privacy policy that explains the automated part, and a plan for data breaches.
2. **Tighten sign-in.** Make accounts invite-only, require a second sign-in step, support company sign-on, and add teams with roles.
3. **Make the history tamper-proof.** Copy each AI result and human decision to write-once storage, keep it as long as the law requires, and ask for a reason with every decision.
4. **Measure accuracy on real cases.** Have experts label past data rooms, then track missed problems and false alarms after every change.
5. **Strengthen masking.** Add a trained name detector beside the current rules, and measure how much gets through.
6. **Read scanned documents.** Add text recognition, so that scanned pages no longer need a person to read them.
7. **Try stronger AI models.** Compare them on the same cases for accuracy, speed and cost, and raise the AI request limit so that more checks can run at once.
8. **Add a follow-up round.** After the maths, let the agent look again for evidence on claims that are still open.
9. **Separate testing from live.** Add a test environment, require approval before each release, and make rollback a single step.
10. **Watch it and test its defences.** Add alerts for failures, cost and falling accuracy, use encryption keys the firm controls, and commission an independent security test.

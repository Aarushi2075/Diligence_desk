# Governance and security note

**Diligence Desk · 27 December 2026.** This is an engineering note, not legal advice. Which laws apply depends on the firm that runs the system.

A data room holds confidential financial records and personal information about founders, staff and investors. The main risks are a leak, personal details reaching an AI model, someone relying on a wrong AI answer, and not being able to show later how a decision was made. In this system, AI finds the evidence, fixed Python rules give PASS, FLAG or FAIL, and a person makes the decision.

## 1. Which frameworks apply

| Framework | When it applies | How the design addresses it |
|---|---|---|
| **Privacy Act 1988** and the Australian Privacy Principles (APPs) | Most organisations with turnover above A$3 million, and some smaller ones [1]. Since June 2025, individuals can also sue over serious invasions of privacy. | Personal details are masked before AI use (APP 6). Customer data is stored and processed in Sydney (APP 8). Files are encrypted, access is limited, and files are deleted after 30 days (APP 11). |
| **Automated decisions** (APP 1.7 to 1.9) | Since 10 December 2026, privacy policies must explain when a program makes, or substantially helps make, decisions that significantly affect a person [2]. | The roles of the AI, the rules and the person are separate and recorded. The firm must still assess its own use and update its privacy policy. |
| **Notifiable Data Breaches** scheme | Organisations covered by the Privacy Act. A suspected breach must be assessed within 30 days [3]. | Event history and content-free logs help show what happened. A response plan is still needed. |
| **Corporations Act and ASIC** | Holders of a financial services licence, and anyone raising money from investors. ASIC expects governance to keep pace with AI use [4]. | A person stays accountable, and each finding shows its source. Possible fundraising problems are flagged for legal review, never decided by the system. |
| **AML/CTF Act** (AUSTRAC) | Firms that provide services the Act covers. It was widened to more professions on 1 July 2026 [5]. | Signs of politically exposed people, hidden owners or third-party payments are flagged. This does not replace customer checks or screening. |
| **APRA CPS 234 and CPS 230** | Banks, insurers and super funds, and through them their suppliers [6]. | Access limits, encryption and automated tests support a supplier review. A regulated client would still have to assess this system and AWS. |
| **Guidance for AI Adoption** | Voluntary national guidance [7]. | Human control, testing on invented companies, limits on every run, and records of what the AI produced. |

## 2. Controls built into the system

| Control | What is built | Where to find it |
|---|---|---|
| **Australian region** | Storage, processing, sign-in and the AI model all run in AWS Sydney. Only the public website files, which hold no customer data, use a global delivery network. | `infra/`, `backend/common/settings.py` |
| **Masking before the model** | Names, emails, phone numbers, street addresses and ID numbers are replaced before any AI call. Names it is unsure about are withheld. Tests check the exact data sent. | `backend/diligence/redaction.py` |
| **Encryption** | Files use AES-256, and uploads without it are refused. Database records are encrypted by AWS. File storage refuses connections without TLS. | `infra/app/storage.tf` |
| **Least-privilege access** | Each part has its own role. Only the worker can call the AI. The deployment role can't read customer files or records. GitHub holds no AWS keys. | `infra/bootstrap/iam.tf` |
| **Record of what the AI produced** | Each check saves the model, prompt and policy versions, claims, cited lines, rejected citations, result and cost. | `backend/diligence/workflow.py` |
| **Record of what a person decided** | Each answer and final decision is saved with who, when and the previous value. The decision and its history entry are saved together or not at all. | `backend/diligence/store.py` |
| **Control of the AI** | The AI has four narrow tools and no web access. It can cite only lines it was shown, and it can't set the result. A check that stops early can't PASS. | `backend/diligence/agents/`, `gate.py` |
| **Access and retention** | People see only their own companies. File links expire within minutes. Logs hold no document content and are kept for 14 days. | `backend/api/`, `infra/app/` |

Automated tests cover these controls and run before every deployment. Infrastructure tests use simulated AWS responses. After each deployment, outside checks confirm that private routes and storage refuse strangers.

## 3. Known gaps

- **Masking can miss things.** It relies on patterns and context, so an unusual name may get through. The original files stay unmasked in private storage so that a person can check the source.
- **The history is not tamper-proof.** The app only adds to it, but it sits in the app's own database. Full report snapshots are deleted with the files after 30 days.
- **Sign-in suits a demo.** Anyone with the link can register, passwords need only 8 characters, and a second sign-in step is optional. Reasons for decisions are optional too.
- **One permission is wider than needed.** The worker may also call a second AI model, in Australian regions only. The app doesn't use it, and it should be removed.
- **Not done yet:** a privacy impact assessment, privacy policy, breach response plan and independent security test.

The [next steps in the README](../README.md#next-steps-to-enhance-the-agent) cover these gaps.

## Sources

Checked in December 2026: [1] [OAIC, who the Privacy Act covers](https://www.oaic.gov.au/privacy/australian-privacy-principles/australian-privacy-principles-guidelines/chapter-b-key-concepts) · [2] [OAIC, automated decisions](https://www.oaic.gov.au/news/media-centre/new-resources-on-transparency-for-use-of-ai-and-automated-decision-making) · [3] [OAIC, data breaches](https://www.oaic.gov.au/privacy/notifiable-data-breaches/preventing-preparing-for-and-responding-to-data-breaches/data-breach-preparation-and-response/part-4-notifiable-data-breach-ndb-scheme) · [4] [ASIC REP 798](https://asic.gov.au/regulatory-resources/find-a-document/reports/rep-798-beware-the-gap-governance-arrangements-in-the-face-of-ai-innovation/) · [5] [AUSTRAC, new obligations](https://www.austrac.gov.au/sites/default/files/2025-07/AMLCTF_obligations_factsheet_for_tranche_2_REs.pdf) · [6] APRA [CPS 234](https://www.apra.gov.au/standards/cps-234) and [CPS 230](https://www.apra.gov.au/standards/cps-230) · [7] [National AI Centre](https://www.industry.gov.au/publications/guidance-ai-adoption)

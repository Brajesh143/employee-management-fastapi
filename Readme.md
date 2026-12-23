Features
    Login
    JWT Authentication
    Employee CRUD
    Department CRUD
    Role CRUD
    Attendance
    Leave Management
    Salary Management
    Search Employees
    Pagination
    Sorting
    File Upload (Resume/Profile Image)

Tables:
    Employee
    Department
    Role
    Attendance
    Leave
    Salary

Employee:

    Permissions: Able to see dahboard, with (attendance, leave balance, salary and profile), Able to see the attendenc and create attendance, able to see all leaves and create leaves


HR:

    Permission and action:
    Able to see leaves, approve leaves, leave request

## Streamlit employee management

Start the FastAPI backend, apply the database migrations, and seed roles and
permissions before launching the Streamlit frontend:

```bash
# Run once. Append to an existing .env rather than replacing its other settings.
printf '\nJWT_SECRET_KEY=%s\n' "$(openssl rand -hex 32)" >> .env
./myenv/bin/alembic upgrade head
./myenv/bin/python seed/run_seed.py
./myenv/bin/uvicorn main:app --reload
```

Keep the generated `JWT_SECRET_KEY` private and stable across backend restarts
and workers. The API rejects missing or shorter-than-32-byte signing keys.
Access tokens expire after 30 minutes. Logging out revokes the active token;
changing a password invalidates all previously issued tokens for that account.
Existing access tokens must be refreshed by signing in again after this update.
New passwords are stored with bcrypt. Existing salted SHA-256 password hashes
for passwords up to 72 UTF-8 bytes are upgraded to bcrypt on successful login;
longer legacy passwords remain verifiable until changed.

The **AI Chatbot** page uses the employee agent through the authenticated
`POST /chatbot/chat` endpoint and a local Ollama server. Install and start
Ollama, then pull a tool-capable model:

```bash
ollama pull qwen2.5:3b
```

The default model is `qwen2.5:3b`; override it with `OLLAMA_MODEL`. Set
`OLLAMA_BASE_URL` if Ollama is running at a non-default URL
(`http://localhost:11434`).

The endpoint accepts up to 20 user/assistant messages (4,000 characters
each). The agent can use employee-list and single-employee tools, which
enforce the signed-in user's employee permissions and visibility scope. Tool
output is limited to employee code, name, department, designation, and status.
Chat history is supplied by the client and is not stored in the employee
database. The conversation and any employee-tool results used to answer it
are sent to the configured Ollama server. Use a trusted Ollama server when
setting a remote `OLLAMA_BASE_URL`.

### Chatbot Redis caching

The chatbot uses Redis when `REDIS_URL` is configured (default:
`redis://localhost:6379/0`). Employee read-tool results are scoped to the
signed-in user's permissions and cached for 30 seconds; successful employee
create, update, exit, and delete operations invalidate those entries. Text-only
LLM generations are cached for one hour, while model outputs containing tool
calls are never cached. Final responses are scoped to the signed-in user,
cached for 30 seconds, and stored only when the agent used read-only tools.
Redis failures are logged and bypass caching so the chatbot can continue using
the database and Ollama directly. Redis stores employee data and generated
responses, so use a trusted, access-controlled Redis instance.

### LangSmith tracing

The chatbot agent and its employee, attendance, and leave tool calls are traced
to the configured LangSmith project when `LANGSMITH_TRACING=true` and
`LANGSMITH_API_KEY` are set in `.env`. Set `LANGSMITH_PROJECT` to choose the
project. The root run is named `employee_management_assistant`; LangChain
records model and tool calls as child runs, tagged `employee-management` and
`chatbot`.

For privacy, the application hides run inputs and outputs by default. This
preserves the run hierarchy, tool names, tags, and timing while preventing
prompts and HR data from being sent in trace payloads. Setting
`LANGSMITH_HIDE_INPUTS=false` or `LANGSMITH_HIDE_OUTPUTS=false` opts into
sending that data to LangSmith; only do so with approved, non-sensitive test
data.

To completely reset employee and role seed data, run this destructive command
from the repository root:

```bash
./myenv/bin/python seed/reset_and_seed.py --confirm-reset
```

It deletes employee and salary records and employee-linked attendance, leave,
expense, performance, recruitment, notification, and document records. It
preserves departments, designations, shifts, permissions, and audit history
(audit actor references are cleared). It then reseeds the built-in roles and
role permissions and creates one active Super Admin employee for
`brajesh@gmail.com`. Enter and confirm the new password at the hidden prompt;
the password is not stored in the seed code. Existing access tokens are
invalidated and users must sign in again. Stored employee documents and expense
receipts are deleted after the database reset succeeds. Do not run this command
unless you intend to permanently remove this data.

SMTP-based password reset is disabled until SMTP is configured. Signed-in users
can change their password from the **Change password** page; the current
password is required and all existing sessions are invalidated after a
successful change. Users who cannot sign in must contact an administrator.

In another terminal:

```bash
./myenv/bin/streamlit run frontend/app.py
```

Set `API_BASE_URL` in the frontend environment when FastAPI is not running at
`http://127.0.0.1:8000`. The Employee Management workspace provides a filtered
employee directory and CSV export, employee hire/manager/designation assignment,
document upload and download, CSV import dry-run preview, designation
management, and soft-exit recording. Access to each action is enforced by the
backend role permissions.

The dashboard loads employee, attendance, pending leave, and department
statistics from `GET /dashboard/summary`; each statistic is scoped to the
signed-in user's permissions.

Permission catalog administration is available under `/permissions` and
requires `permission:manage`. Role permission assignments can be inspected with
`GET /permissions/roles/{role_id}/permissions` and replaced with
`PUT /permissions/roles/{role_id}/permissions` by users with `role:assign`.
Super Admin always retains every permission; newly created permission
definitions are automatically assigned to Super Admin roles.

Audit history is available in the Streamlit **Audit logs** page and through
`GET /audit-logs/`. Access requires `audit:read`. The endpoint supports
pagination and filtering by actor, action, resource, and date range. Employee,
role, permission, attendance, and leave changes record before/after snapshots; employee
snapshots exclude password hashes and other authentication secrets.

Attendance self-service is available from the Streamlit **Attendance** page.
Employees can check in and out, view their attendance history, request WFH, and
submit corrections. Managers and authorized HR/Admin users can review requests
within their reporting scope. The attendance report supports date ranges and
optional department filtering; report access requires `report:read`.
Check-in/check-out endpoints are `POST /attendance/check-in` and
`POST /attendance/check-out`; correction requests use
`POST /attendance/corrections`.

Leave self-service is available from the Streamlit **Leave Management** page.
Employees can apply for leave, view their balance and request history, and
cancel pending requests or approved requests before their start date. Leave
days are counted inclusively as calendar days. Requests for employees with an
assigned manager first require that manager's approval, then final HR approval;
employees without an assigned manager go directly to HR. HR/Admin balance
changes and all leave decisions are recorded in the audit log.

The leave API is under `/leaves`: `GET /leaves/balance/me` reads the signed-in
user's balance, `PATCH /leaves/balance/{employee_id}` adjusts a balance,
`POST /leaves/{leave_id}/cancel` cancels a request, and
`GET /leaves/reports?from=YYYY-MM-DD&to=YYYY-MM-DD` returns scoped leave history
and totals. Balance changes require `leave:balance:manage`,
leave actions use the relevant `leave:*` permissions, and reports require
`report:read` or `report:team:read` together with `leave:read`.
Apply the migration and refresh the role permissions before using the updated
workflow:

```bash
./myenv/bin/alembic upgrade head
./myenv/bin/python seed/run_seed.py
```

Payroll and expense workflows are available from the Streamlit **Payroll &
Expenses** page and the `/salaries` and `/expenses` APIs. Users with
`salary:create` can configure an employee's salary structure with an effective
date. Users with `payroll:generate` can generate monthly payroll; existing
entries and employees without an effective salary structure are skipped.
Employees with `payslip:read` can view and download their own payslips, while
`salary:read` grants broader payroll access.

Employees submit claims through `POST /expenses/` and attach PDF, PNG, or JPEG
receipts through `POST /expenses/{claim_id}/receipt` (maximum 10 MB).
`expense:approve` reviewers approve or reject claims; approved claims become
eligible for payment. Users with `reimbursement:approve` mark approved claims
as reimbursed. Expense visibility follows employee/manager scope unless the
user has organization-wide access. These changes are recorded in the audit log.

Reporting and analytics are shown on the Streamlit **Dashboard** and are also
available through `GET /reports/analytics?from=YYYY-MM-DD&to=YYYY-MM-DD`.
The dashboard reports include in-scope employee statistics, attendance and
leave summaries, monthly payroll totals, department comparisons, and employee
attrition calculated from opening headcount and recorded exit dates. Use the
date range and optional department filter on the dashboard to scope the results.
The attrition denominator includes employees with a recorded joining date on or
before the report start and no earlier exit; employees without a joining date
are excluded because their opening-period employment cannot be determined.
Payroll, attendance, and leave sections are only returned to users with the
corresponding read permissions; employee-level details follow employee/manager
visibility scope. Download CSV or PDF reports with
`GET /reports/{employees|attendance|leaves|payroll|departments|attrition}/export`,
using the same date and optional `department_id` filters and `format=csv|pdf`.
Report endpoints require `report:read` or `report:team:read`; the relevant data
read permission is also required to export sensitive report sections.

Performance and recruitment are available from the Streamlit
**Performance & Recruitment** page and the `/performance` and `/recruitment`
APIs. Managers and HR can create draft or completed reviews for employees in
their authorized scope; employees can read their own reviews. Draft reviews
can be edited by the original reviewer and become immutable when completed.
Managers and HR assign goals with measurable KPI targets and due dates;
employees can update their own progress and status.

Users with `recruitment:manage` can create and close job openings, add
candidates to open roles, move candidates through screening, interview, offer,
hire, and rejection stages, and schedule or update interviews with active
employees. Review, goal, opening, candidate, and interview changes are recorded
in the audit log. Apply the migration and refresh role permissions before use:

```bash
./myenv/bin/alembic upgrade head
./myenv/bin/python seed/run_seed.py
```

Agentic AI — LangGraph, LangChain, Multi-Agent Systems, Agent Memory
MCP — Tools, Resources, MCP servers/clients
AI Security — Prompt Injection, Guardrails, PII, Permissions
LLM Evaluation — RAG/Agent evaluation, LangSmith/Langfuse/Ragas

| Step  | Focus            | What to implement                                  |
| ----- | ---------------- | -------------------------------------------------- |
| **1** | 🔐 AI Security   | Prompt injection, RBAC, tool permissions, PII      |
| **2** | 🛡️ Guardrails   | Input/output validation, restricted tool calls     |
| **3** | 📊 Observability | LangSmith/Langfuse, logs, token/cost/latency       |
| **4** | 🧪 Evaluation    | Agent tests, RAG evaluation, hallucination testing |
| **5** | 🔄 Reliability   | Retry, timeout, fallback, error handling           |
| **6** | 🚀 Production    | Docker, CI/CD, AWS deployment                      |
| **7** | 📈 Scaling       | Redis, queues, async workers, Kafka/SQS            |


                         User
                           │
                           ▼
                     Streamlit UI
                           │
                           ▼
                       FastAPI
                           │
                    Authentication
                           │
                    ┌──────▼──────┐
                    │ Agent Router│
                    └──────┬──────┘
                           │
              ┌────────────┼────────────┐
              ▼            ▼            ▼
         HR Agent     Attendance     Leave Agent
              │            │            │
              └────────────┼────────────┘
                           ▼
                    Permission Check
                           │
                    ┌──────▼──────┐
                    │    Tools    │
                    └──────┬──────┘
                           │
             ┌─────────────┼─────────────┐
             ▼             ▼             ▼
         PostgreSQL      Redis          RAG
                                           │
                                      Vector DB
                                           │
                                           ▼
                                          LLM
                           │
                           ▼
                    Guardrail / Validation
                           │
                           ▼
                       Response
                           │
                           ▼
                    LangSmith/Langfuse




                  AI Agent
                     │
                  MCP Client
                     │
             ┌───────┴───────┐
             │   MCP Server  │
             └───────┬───────┘
                     │
        ┌────────────┼────────────┐
        ▼            ▼            ▼
      Tools       Resources     Prompts
        │            │
        ▼            ▼
   APIs / DB      Files / Data


Build these into your existing application:

Tool-level RBAC
Prompt-injection protection
PII detection/masking
Input validation
Output validation
Human approval for sensitive operations
Audit logging of every agent/tool call

After that, move to Agent Evaluation → Observability → Production Deployment.
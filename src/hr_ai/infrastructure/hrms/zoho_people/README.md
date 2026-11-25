# Zoho People adapter

The Zoho People employee profile, leave, and attendance adapters are enabled
when their repository selections are set to `zoho_people` in `.env`. The web app
can read and confirm profile updates, check balances and submit full-day leave
applications, and view attendance summaries or submit GPS-tagged check-in/out
punches. Requests use the signed-in employee's Zoho OAuth token; employee
identity is not accepted from chat or API request bodies.

Configure Zoho Accounts credentials and the matching redirect URI as described
in the repository [README](../../../../../README.md#configuration-and-adapter-selection).
Check the organization-specific field names, leave types, attendance statuses,
timezone, and OAuth scopes in `config/app.yaml` before connecting an account.
Browser attendance punches require location permission and a secure browser
context (HTTPS or localhost). Leave submission supports full days only.

Payroll is not integrated. When Zoho Accounts is selected, the demo payslip and
LOP analysis are disabled to prevent mock compensation data from being shown
alongside real employee data. This adapter is intended for local demos, not
public hosting; OAuth tokens and sessions are held in memory and are lost when
the server restarts.

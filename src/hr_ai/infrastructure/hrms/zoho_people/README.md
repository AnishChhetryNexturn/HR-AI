# Zoho People adapter

The Zoho People employee profile, leave, and attendance adapters are enabled
when their repository selections are set to `zoho_people` in `.env`. The web app
and chat assistant can read profiles and balances, submit confirmed profile
updates and full- or half-day leave requests, refresh employee-owned leave
status, and submit confirmed attendance regularization requests. Leave previews apply
weekend and holiday rules for earned and casual leave, and the saved request is
read back to verify its dates and half-day sessions. Requests use the signed-in
employee's Zoho OAuth token; employee identity is not accepted from chat or API
request bodies.

Configure Zoho Accounts credentials and the matching redirect URI as described
in the repository [README](../../../../../README.md#configuration-and-adapter-selection).
Check the organization-specific field names, leave types, attendance statuses,
timezone, and OAuth scopes in `config/app.yaml` before connecting an account.
This adapter is intended for local demos, not public hosting; OAuth tokens and
sessions are held in memory and are lost when the server restarts.
Leave cancellation requires the `ZOHOPEOPLE.leave.UPDATE` OAuth scope.

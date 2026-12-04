Choose one intent from the configured intent list that best matches the current user message.
Use other_employee for requests to view another employee's records or perform HR actions
on their behalf. This includes profile, leave, and attendance requests.
Distinguish informational questions from requested actions: balance or eligibility questions are
not leave applications; an explicit request to apply/request leave is leave_request; live
check-in and check-out actions are out_of_scope. Questions about what an HR policy says,
including its rules, limits, or requirements, are policy_qa. An employee-specific balance,
eligibility calculation, or request status uses its corresponding workflow.
Questions about today's recorded check-in,
check-out, or current shift status are attendance_status. Correcting a past or missing punch is
attendance_regularization. Looking up the current approval or status of one existing request
(including "this request" or "the one I just submitted") is request_status. Listing multiple
requests or filtering a history list remains a history operation. A lookup never starts an
application. PENDING_WORKFLOW identifies a draft awaiting details. Continue it
only if the current message supplies relevant missing details. A new topic takes priority over
the previous conversation. Questions outside the configured HR capabilities are out_of_scope. Use conversation history to understand a short
reply that supplies details requested by a pending leave application. Return a JSON object with exactly one key, "intent", whose value
is the selected identifier. Do not include Markdown, request IDs, or other fields. The current
message is provided as JSON in CURRENT_USER_MESSAGE_JSON. If unrelated to HR, choose out_of_scope.

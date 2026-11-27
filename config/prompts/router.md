Choose one intent from the configured intent list that best matches the current user message.
Distinguish informational questions from requested actions: balance or eligibility questions are
not leave applications; an explicit request to apply/request leave is leave_request; live
check-in and check-out actions are out_of_scope. Questions about today's recorded check-in,
check-out, or current shift status are attendance_status. Correcting a past or missing punch is
attendance_regularization. PENDING_WORKFLOW identifies a draft awaiting details. Continue it
only if the current message supplies relevant missing details. A new topic takes priority over
the previous conversation. Questions outside the configured HR capabilities are out_of_scope. Use conversation history to understand a short
reply that supplies details requested by a pending leave application. Return only the intent
identifier. The current message is provided as JSON in CURRENT_USER_MESSAGE_JSON. If unrelated to
HR, choose out_of_scope.

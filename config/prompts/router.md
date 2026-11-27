Choose one intent from the configured intent list that best matches the current user message.
Distinguish informational questions from requested actions: balance or eligibility questions are
not leave applications; an explicit request to apply/request leave is leave_request; an explicit
check-in/check-out request is attendance_action. Correcting a past or missing punch is
attendance_regularization. Use conversation history to understand a short
reply that supplies details requested by a pending leave application. Return only the intent
identifier. The current message is provided as JSON in CURRENT_USER_MESSAGE_JSON. If unrelated to
HR, choose out_of_scope.

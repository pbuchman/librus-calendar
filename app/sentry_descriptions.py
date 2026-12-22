"""Static SentryBox titles and diagnostic checks for allowlisted codes."""

DESCRIPTIONS: dict[str, tuple[str, str]] = {
    'account_mismatch': (
        'Librus account mismatch',
        'The configured Librus login does not match the account saved in local state. Check which account this instance is meant to sync.',
    ),
    'agenda_action_reference_invalid': (
        'Invalid agenda action reference',
        'A plan item used a missing, unknown or invalid action reference. Check the item and candidate IDs against its snapshot.',
    ),
    'agenda_calendar_snapshot_incomplete': (
        'Agenda Calendar snapshot is incomplete',
        'The snapshot omitted an active saved event. Check whether each required Calendar read completed before planning.',
    ),
    'agenda_calendar_snapshot_invalid': (
        'Invalid agenda Calendar snapshot',
        'A Calendar observation failed snapshot validation. Check the observed event IDs and state against the expected records.',
    ),
    'agenda_collection_incomplete': (
        'Agenda source collection is incomplete',
        'Some school sources could not be collected completely. Check collection coverage and the failed source step.',
    ),
    'agenda_conflicting_operations': (
        'Conflicting agenda operations',
        'Agenda operations conflict with each other. Check the validation diagnostics for duplicate creates or competing operations on the same action.',
    ),
    'agenda_context_overflow': (
        'Agenda input exceeds the local size limit',
        'The complete planner input exceeded its byte limit. Compare measured input size with the configured limit.',
    ),
    'agenda_group_reference_invalid': (
        'Invalid agenda offer group reference',
        'The plan referenced an unknown offer group or produced an incomplete one. Check the group IDs, members and source links.',
    ),
    'agenda_learner_mismatch': (
        'Agenda source belongs to a different learner',
        'The learner attached to a source disagreed with the verified learner. Check the source ownership and pinned learner.',
    ),
    'agenda_learner_unverified': (
        'Agenda learner could not be verified',
        'Agenda planning requires a verified learner matching the saved selection. Check learner discovery and the pinned learner.',
    ),
    'agenda_model_configuration_required': (
        'Agenda model configuration is invalid',
        'The configured model or reasoning effort differs from the required agenda settings. Check the instance planner configuration.',
    ),
    'agenda_plan_invalid': (
        'Agenda plan failed validation',
        'The plan failed schema or operation validation. Check the planner diagnostics for the rejected field or operation.',
    ),
    'agenda_plan_stale': (
        'Agenda plan snapshot no longer matches',
        'The plan could not be applied to its expected snapshot. Check the snapshot hash and refresh the plan from current state.',
    ),
    'agenda_review_required': (
        'Agenda action requires review',
        'The planner requested an automatic create outside school activity. Check that the item goes through parent review.',
    ),
    'agenda_snapshot_invalid': (
        'Agenda snapshot failed validation',
        'The agenda input failed snapshot validation. Check the snapshot diagnostic for the rejected input or structure.',
    ),
    'agenda_snapshot_overflow': (
        'Agenda snapshot exceeds the row limit',
        'A source table exceeded the snapshot row limit. Check the table and row count recorded in the planner diagnostics.',
    ),
    'agenda_source_body_required': (
        'Agenda operation requires changed source text',
        'A plan item lacks an available changed source body. Check whether its cited sources were fetched and supplied as changed inputs.',
    ),
    'agenda_source_reference_invalid': (
        'Invalid agenda source reference',
        'A plan item has missing or invalid source references. Check the cited IDs, versions and corresponding local source records.',
    ),
    'agenda_sources_unprocessed': (
        'Agenda plan omitted selected sources',
        'The plan left some selected source versions unhandled. Compare its source references with the selected input versions.',
    ),
    'agenda_whole_snapshot_required': (
        'Agenda planning requires a complete snapshot',
        'Subset reanalysis was refused. Use the complete agenda preview to inspect planning for current sources.',
    ),
    'analysis_failed': (
        'Source analysis failed',
        'The analysis stage could not finish. Check the planner and source diagnostics for the failed step.',
    ),
    'analysis_tool_forbidden': (
        'Planner attempted a forbidden tool call',
        'The planner attempted to use a tool during a tool-free task. Check the invocation policy and the planner activity record.',
    ),
    'calendar_authorization_unavailable': (
        'Calendar authorization is unavailable',
        'The Calendar client could not obtain a usable access token. Check the active Google connection and grant health.',
    ),
    'calendar_binding_invalid': (
        'Invalid Calendar connection settings',
        'The Calendar client rejected its connection settings. Check the configured calendar, owner and access policy.',
    ),
    'calendar_binding_unverified': (
        'Calendar connection could not be verified',
        'Google Calendar did not confirm the expected calendar and access policy. Check the selected calendar, ownership and access role.',
    ),
    'calendar_configuration_required': (
        'Calendar configuration is incomplete',
        'A required Calendar setting is missing. Check the calendar ID, owner and connector configuration.',
    ),
    'calendar_create_id_unpinned': (
        'Calendar create lacks its stable event ID',
        'The create operation lacks a valid pinned event ID. Check the planned ID against the operation before retrying.',
    ),
    'calendar_discovery_changed': (
        'Calendar search and read results disagreed',
        'A listed Calendar event changed or became unavailable during discovery. Re-read the affected events before applying changes.',
    ),
    'calendar_discovery_incomplete': (
        'Calendar discovery did not finish',
        'Calendar discovery could not complete its bounded page scan. Check the page results, continuation tokens and page limit.',
    ),
    'calendar_discovery_invalid': (
        'Invalid Calendar discovery response',
        'The Calendar list response contained an invalid event, duplicate ID or invalid sync token. Check the discovery diagnostics.',
    ),
    'calendar_dispatch_uncertain': (
        'Calendar write outcome is uncertain',
        'The app could not confirm the result of a Calendar write. Reconcile the operation by reading current Calendar state before retrying.',
    ),
    'calendar_event_id_invalid': (
        'Invalid Calendar event ID',
        'The event ID failed validation. Check the saved or planned Calendar ID for this operation.',
    ),
    'calendar_event_id_mismatch': (
        'Calendar returned a different event ID',
        'The observed event ID did not match the operation target. Verify the expected event and current Calendar response.',
    ),
    'calendar_event_missing': (
        'Calendar tool result omitted the event',
        'The Calendar read result contained no usable event record. Check the connector result shape and requested event.',
    ),
    'calendar_event_not_found': (
        'Calendar event was not found',
        'The requested event could not be found in the bound calendar. Check the current event state and the saved target ID.',
    ),
    'calendar_not_allowed': (
        'Operation targets an unapproved calendar',
        'The requested calendar differs from the allowed target. Check the operation target and the instance Calendar configuration.',
    ),
    'calendar_permission_denied': (
        'Google Calendar denied access',
        'Google Calendar rejected authorization for the request. Check the active grant and the permissions on the selected calendar.',
    ),
    'calendar_probe_audit_failed': (
        'Calendar probe audit could not be saved',
        'The app could not save the Calendar probe observation. Check the local state store and the probe audit step.',
    ),
    'calendar_provider_unavailable': (
        'Google Calendar returned a server error',
        'Google Calendar returned an HTTP 5xx response. Check Google Calendar service health and the time of the failure.',
    ),
    'calendar_rate_limited': (
        'Google Calendar limited requests',
        'Google Calendar reported a rate or quota limit. Check Calendar API quota and request volume.',
    ),
    'calendar_read_only': (
        'Calendar writes are disabled',
        'The active Calendar runtime is read-only. Check the instance write mode and authorization state.',
    ),
    'calendar_request_too_large': (
        'Calendar write request exceeds the size limit',
        'The serialized Calendar update exceeded the request body limit. Check the operation size and generated event fields.',
    ),
    'calendar_result_unreadable': (
        'Calendar response could not be validated',
        'The Calendar response could not be interpreted by the client. Check the HTTP status and the expected response structure.',
    ),
    'calendar_search_incomplete': (
        'Calendar tool search did not finish',
        'The Calendar search could not confirm a complete result set. Check the returned event IDs and search completion.',
    ),
    'calendar_tool_failed': (
        'Calendar connector tool failed',
        'The Calendar connector reported a tool failure. Check the failed tool name and the connector diagnostics.',
    ),
    'calendar_tool_incomplete': (
        'Calendar connector tool did not finish',
        'The runtime did not observe a completed Calendar tool result. Check the connector invocation trace.',
    ),
    'calendar_transport_target_invalid': (
        'Invalid Calendar request destination',
        'The Calendar transport rejected the request URL. Check its scheme, host and fragment against the approved Google Calendar endpoint.',
    ),
    'calendar_transport_unavailable': (
        'Calendar read transport failed',
        'The Calendar client did not receive a valid transport response. Check service connectivity and transport diagnostics.',
    ),
    'calendar_write_access_missing': (
        'Calendar write access could not be verified',
        'The Calendar write-access check failed. Check the probe result, active grant and permissions on the configured calendar.',
    ),
    'calendar_write_target_invalid': (
        'Invalid Calendar write target',
        'The write preflight rejected the method, target ID or version tag. Check the current target and write preconditions.',
    ),
    'codex_binary_required': (
        'Codex executable is unset',
        'The runtime requires a configured Codex executable. Check the instance runtime settings.',
    ),
    'codex_configuration_failed': (
        'Codex runtime configuration failed',
        'The Codex runtime reported a configuration failure. Check the configuration used by the sync service.',
    ),
    'codex_failed': (
        'Codex runtime failed',
        'The Codex invocation failed. Check the process exit status and last observed runtime stage.',
    ),
    'codex_limit': (
        'Codex runtime usage limit reached',
        'The runtime reported a usage, rate or quota limit. Check the limits of the configured Codex account.',
    ),
    'codex_permission_denied': (
        'Codex runtime reported a permission error',
        'The runtime reported an authorization or permission failure. Check the service account and runtime access settings.',
    ),
    'codex_protocol_invalid': (
        'Codex runtime protocol was invalid',
        'The runtime returned an invalid or unexpected event stream. Check the protocol counters and installed CLI version.',
    ),
    'codex_timeout': (
        'Codex invocation timed out',
        'The Codex invocation exceeded its time limit. Check the last observed stage and elapsed time.',
    ),
    'codex_unavailable': (
        'Codex runtime is unavailable',
        'The Codex process could not start or could not be used. Check the configured executable and the process observation.',
    ),
    'configuration_required': (
        'Librus Calendar configuration is missing or invalid',
        'The application rejected its configuration. Check the failing stage and validate the instance settings.',
    ),
    'deletion_requires_approval': (
        'Calendar deletion requires approval',
        'The deletion operation lacks the required approval. Check the pending review and recorded decision.',
    ),
    'discovery_connection_failed': (
        'Librus discovery connection failed',
        'The discovery request could not connect to Librus. Check network connectivity from the sync service.',
    ),
    'discovery_failed': (
        'Librus discovery failed',
        'The discovery stage could not finish. Check the list request and the recorded collection attempt.',
    ),
    'discovery_http_failed': (
        'Librus discovery returned an HTTP error',
        'A Librus discovery request failed at the HTTP layer. Check the recorded status and the discovery step.',
    ),
    'discovery_incomplete': (
        'Librus discovery is incomplete',
        'Discovery has not established complete source coverage. Check list completion, pending fetches and collection gaps.',
    ),
    'discovery_parsing_failed': (
        'Librus discovery response could not be parsed',
        'Discovery received a response it could not interpret. Check the collection step and the expected response structure.',
    ),
    'discovery_timeout': (
        'Librus discovery timed out',
        'A Librus discovery request exceeded its time limit. Check the collection step and request duration.',
    ),
    'event_ownership_missing': (
        'Calendar event ownership could not be verified',
        'The operation failed the app ownership checks. Check the event marker and ownership evidence before attempting a write.',
    ),
    'existing_event_required': (
        'Calendar change requires an existing event',
        'The update or cancellation lacks a valid target or baseline fingerprint. Check the current Calendar event and saved operation.',
    ),
    'fetch_failed': (
        'Librus source fetch failed',
        'A source could not be fetched in full. Check the collection record for the failed request or parsing step.',
    ),
    'google_access_unavailable': (
        'Google OAuth request failed',
        'The Google OAuth request did not return a successful object response. Check connection health in the instance and Google service status.',
    ),
    'google_binding_changed': (
        'Google Calendar connection changed',
        'The active connection changed or no longer matched its saved baseline. Check the current connection before continuing.',
    ),
    'google_binding_commit_uncertain': (
        'Google Calendar connection could not be confirmed',
        'Saving the connection to local state raised an error. Verify the active binding and its matching grant before retrying confirmation.',
    ),
    'google_binding_not_confirmed': (
        'Google Calendar confirmation is invalid or expired',
        'The calendar selection no longer has a valid confirmation. Reopen the connection panel and verify the current selection.',
    ),
    'google_binding_unavailable': (
        'Saved Google Calendar connection is unavailable',
        'The saved binding or grant metadata failed validation. Check connection health and whether the grant matches the current settings.',
    ),
    'google_calendar_rights_changed': (
        'Google Calendar access could not be reverified',
        'The connector could not confirm the expected rights for the bound calendar. Check the selected calendar role and ownership.',
    ),
    'google_grant_not_saved': (
        'Google OAuth grant could not be saved',
        'Writing the Google grant to protected storage failed. Check the grant directory permissions and available disk space.',
    ),
    'google_identity_mismatch': (
        'Google account did not match the configured identity',
        'The Google identity check failed for the expected account. Check which account was selected during connection.',
    ),
    'google_private_grant_directory_required': (
        'Google OAuth grant directory is unavailable or unsafe',
        'The grant directory failed protection checks. Verify that it exists, belongs to the service account and has mode 0700.',
    ),
    'google_private_grant_unavailable': (
        'Saved Google OAuth grant is unavailable',
        'The saved grant file could not be read or failed protection checks. Check the expected file and its ownership and permissions.',
    ),
    'google_scope_mismatch': (
        'Google OAuth grant has unexpected scopes',
        'The granted scopes differ from those required by the connector. Check the configured scope set and the current consent.',
    ),
    'invalid_analysis_json': (
        'Analysis returned invalid JSON',
        'The analysis result failed JSON or structure validation. Check the structured output and schema diagnostics.',
    ),
    'invalid_analysis_temporal_fields': (
        'Analysis returned inconsistent date or time fields',
        'The proposed date and time fields are inconsistent. Check whether the start, end and deadline fit the selected temporal type.',
    ),
    'invalid_credentials': (
        'Librus credentials could not be loaded or validated',
        'The credentials stage failed. Check the protected credentials file and its expected fields.',
    ),
    'invalid_event_boundaries': (
        'Calendar event has invalid start or end fields',
        'The event boundaries do not use a consistent date or date-time representation. Check both endpoints in the saved operation.',
    ),
    'invalid_event_duration': (
        'Calendar event does not end after it starts',
        'The event end must follow its start. Check both dates or times, including the exclusive end date of an all-day event.',
    ),
    'invalid_operation_marker': (
        'Invalid Calendar operation marker',
        'The marker failed validation. Check that the marker matches the operation ID and required format.',
    ),
    'login_failed': (
        'Librus sign-in failed',
        'The app could not establish a Librus session. Check the sign-in flow and the instance credentials.',
    ),
    'message_too_long': (
        'Librus message exceeds the analysis limit',
        'The message is larger than the accepted input size. Check its measured length against the analysis limit.',
    ),
    'messages_pending': (
        'Messages are still awaiting processing',
        'Some discovered messages remain pending. Check the message queue and the latest fetch and analysis results.',
    ),
    'missing_private_file': (
        'Required private file is missing',
        'The failed step could not locate a required file. Check the configured private file paths from the service account.',
    ),
    'operation_failed': (
        'Librus Calendar operation failed',
        'The run did not identify a more specific failure code. Check the reported stage and the corresponding local diagnostics.',
    ),
    'operation_not_allowed': (
        'Calendar operation type is unsupported',
        'The operation type was rejected. Check that the queued action is a supported create, update or cancellation.',
    ),
    'operations_pending': (
        'Calendar operations are still pending',
        'Calendar operations remain in the queue. Check write settings and the latest delivery results.',
    ),
    'operations_unknown': (
        'Calendar operations need reconciliation',
        'The result of one or more Calendar operations is unknown. Reconcile them against current Calendar state before retrying.',
    ),
    'planner_budget_configuration_required': (
        'Planner budget configuration is invalid or missing',
        'The budget configuration could not be used. Check the configured limits and the selected budgeting mode.',
    ),
    'planner_budget_exhausted': (
        'Planner request exceeds the remaining budget',
        'The request could not fit within the remaining local budget. Check the reservation amount and the applicable budget period.',
    ),
    'planner_budget_unavailable': (
        'Planner budget reservation is unavailable',
        'The planner could not reserve budget. Check the local budget ledger, reservation inputs and SQLite state.',
    ),
    'planner_configuration_required': (
        'Planner configuration is invalid or missing',
        'The planner could not initialize with the current settings. Check the configured provider, model and authorization setup.',
    ),
    'planner_egress_unapproved': (
        'Planner request is outside the approved configuration',
        'An authorization check blocked this planner request or workflow. Check that the current provider and request contract are covered by approval.',
    ),
    'planner_endpoint_refused': (
        'Planner endpoint was rejected',
        'The planner transport rejected the destination. Check the configured endpoint against the approved Responses API target.',
    ),
    'planner_http_400': (
        'Planner provider rejected the request (HTTP 400)',
        'The provider returned a bad request response. Check the request schema and configuration for the selected model.',
    ),
    'planner_http_401': (
        'Planner provider rejected authentication (HTTP 401)',
        'The provider did not accept the request credentials. Verify the configured API key and provider project.',
    ),
    'planner_http_403': (
        'Planner provider denied access (HTTP 403)',
        'The provider denied the request. Check project permissions and access to the configured model.',
    ),
    'planner_http_429': (
        'Planner provider limited the request (HTTP 429)',
        'The provider returned HTTP 429 without a more specific code. Check project limits and request volume.',
    ),
    'planner_http_500': (
        'Planner provider returned an internal error (HTTP 500)',
        'The provider returned an internal server error. Check provider service health for the time of the request.',
    ),
    'planner_http_502': (
        'Planner provider returned a bad gateway (HTTP 502)',
        'The provider returned a bad gateway response. Check provider gateway health and the connection path.',
    ),
    'planner_http_503': (
        'Planner provider was unavailable (HTTP 503)',
        'The provider returned service unavailable. Check provider service health for the time of the request.',
    ),
    'planner_http_504': (
        'Planner provider gateway timed out (HTTP 504)',
        'The provider gateway timed out. Check provider service health and the timing of the failed request.',
    ),
    'planner_incomplete': (
        'Planner provider returned an incomplete result',
        'The provider did not report a completed response. Check the completion diagnostic and the configured output limit.',
    ),
    'planner_input_budget_exceeded': (
        'Planner request exceeds the context budget',
        'The estimated request and reserved output exceed the context limit. Check the serialized input size and output allowance.',
    ),
    'planner_model_mismatch': (
        'Planner response reported an unexpected model',
        'The model reported by the provider differed from the configured model. Compare the returned model ID with the approved request.',
    ),
    'planner_projection_configuration_required': (
        'Planner projection is missing or invalid',
        'The planner could not use its input projection. Check the configured policy and the projection required by the active planner.',
    ),
    'planner_projection_prose_invalid': (
        'Planner output contains invalid projected text',
        'The planner output failed the projected text checks. Inspect the projection diagnostics for the rejected output field.',
    ),
    'planner_projection_reference_invalid': (
        'Planner output contains an invalid projected reference',
        'A compact or projected reference could not be resolved. Check that the output references belong to the same input projection.',
    ),
    'planner_refused': (
        'Planner model refused the request',
        'The provider returned a refusal instead of a structured plan. Check the recorded response classification and task instructions.',
    ),
    'planner_response_invalid': (
        'Planner provider response failed validation',
        'The response did not meet the planner contract. Check the response diagnostics for the rejected status, envelope or structured plan.',
    ),
    'planner_schema_unsupported': (
        'Planner schema is unsupported',
        'The agenda schema could not be converted to the provider format. Check the schema for unsupported constraints or structure.',
    ),
    'planner_timeout': (
        'Planner request exceeded its deadline',
        'The planner did not finish within the available time. Check provider latency and the time left in the sync run.',
    ),
    'planner_unavailable': (
        'Planner provider connection failed',
        'The planner could not complete its provider request. Check service connectivity and provider availability.',
    ),
    'planner_usage_outside_reservation': (
        'Planner reported usage beyond the reservation',
        'The provider reported more input or output tokens than reserved. Compare the usage counters with the request limits.',
    ),
    'sync_interrupted': (
        'Synchronization was interrupted',
        'The sync stopped before completing. Check the service stop reason and reconcile any write whose result is unknown.',
    ),
    'sync_launch_failed': (
        'Web panel could not start synchronization',
        'The manual sync request failed while recording or starting it. Check the exception type, sync service and launcher configuration.',
    ),
    'sync_timeout': (
        'Synchronization exceeded its deadline',
        'The sync reached its time limit. Check the last stage and reconcile any Calendar write whose result is unknown.',
    ),
    'timezone_required': (
        'Calendar event time lacks a timezone offset',
        'A timed event lacks timezone information in its start or end. Check both timestamps in the operation.',
    ),
    'unexpected_tool': (
        'Runtime called an unexpected tool',
        'A tool invocation did not match the expected tool. Check the requested and observed tool names in the runtime diagnostics.',
    ),
    'unexpected_tool_arguments': (
        'Runtime used unexpected tool arguments',
        'A tool invocation did not match the expected arguments. Check the argument validation diagnostics for that call.',
    ),
    'unexpected_tool_count': (
        'Runtime made an unexpected number of tool calls',
        'The observed tool count did not match the expected invocation. Compare started and completed calls in the runtime diagnostics.',
    ),
    'unhandled_exception': (
        'Unexpected error in Librus Calendar request',
        'A web or API request raised an unhandled exception. Check the route, exception type and application stack frames.',
    ),
    'unsafe_event_boundaries': (
        'Calendar start or end contains unsupported fields',
        'The event boundaries include fields outside the allowed set. Check the keys in the proposed start and end objects.',
    ),
    'unsafe_event_fields': (
        'Calendar event failed write safety checks',
        'The proposed event contains fields or values the writer rejected. Check the queued event against the Calendar write rules.',
    ),
    'worker_interrupted': (
        'Sync worker stopped without a recorded completion',
        'A previous sync or probe was still marked running after its worker stopped. Check the service history and any unfinished operations.',
    ),
}

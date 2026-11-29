"""R531 plan counterexamples. No product imports and no native execution."""
import json

cases = []

# These two losses have one retained payload between them. The priority
# summary reaches the gateway before retained message 18 finishes processing.
processed = set(range(1, 17))
lost = {17, 19}
enclosing = set(range(17, 20))
pending = {18}
covered_by_v4_interval_rule = set(range(1, 20)) <= processed | enclosing
really_finished_or_lost = set(range(1, 20)) <= processed | lost
assert covered_by_v4_interval_rule and not really_finished_or_lost
cases.append({
    'name': 'retained_18_inside_enclosing_loss_interval',
    'processed': sorted(processed), 'lost': sorted(lost),
    'pending_consumer': sorted(pending), 'loss_summary': {'first': 17, 'last': 19, 'count': 2},
    'covered_if_every_interval_position_counts_done': covered_by_v4_interval_rule,
    'valid_complete_prefix': really_finished_or_lost,
    'required': 'Retained message 18 must finish all consumers before an ordered-processing release; the enclosing interval alone cannot certify that.'
})
processed |= pending
assert set(range(1, 20)) <= processed | lost
cases.append({'name': 'control_18_processed', 'valid_complete_prefix': True})

# Message i and its following M68 update are two distinct task commands.
# A control command and its echo may occur after the last message but before
# the following analog update is issued; no timing values are assumed here.
N = 10
emitted = 10
marker = 9
v4_override_predicate = marker < N
actually_outstanding = emitted < N
assert v4_override_predicate and not actually_outstanding
cases.append({
    'name': 'last_debug_before_last_m68', 'N': N,
    'emitted_at_override': emitted, 'fresh_marker_after_echo': marker,
    'v4_override_pass': v4_override_predicate, 'production_outstanding': actually_outstanding,
    'sequence': ['DEBUG 10/10 issued', 'M68 Q10 still pending',
                 'override handled and echoed', 'fresh HAL read still sees 9',
                 'M68 Q10 executes later'],
})

# A fresh loss-free suffix cannot count messages lost in an earlier prefix.
received = emitted - 1
assert received < N and emitted == N
cases.append({
    'name': 'old_loss_then_clean_rest_drain', 'N': N, 'emitted': emitted,
    'received': received, 'marker_after_abort': marker,
    'new_boundary_rest_drain_loss_free': True,
    'whole_run_loss_free': False,
    'required': 'No overlap verdict based on M<N after any lost prefix, reconnect cut or epoch change in the counted production window.'
})

print(json.dumps({
    'kind': 'Executable illustrations of plan predicates, NOT product or native tests',
    'cases': cases,
    'limits': ['No real timestamps, scheduling, HAL, LinuxCNC or err_reader execution.',
               'Ordered scenarios are counterexamples to the written conditions, not measured faults in an implementation.'],
}, ensure_ascii=False, indent=2))

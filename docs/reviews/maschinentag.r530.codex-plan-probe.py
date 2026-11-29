"""Counterexamples to R530's predicates, NOT an err_reader or native test.

No product module is imported and no process, socket or simulator is used.
The cases make the missing conditions in the written contract explicit.
"""
import json


def prefix_case(name, processed, lost, held):
    b = max(processed | lost, default=0)
    unresolved = sorted(set(range(1, b + 1)) - processed - lost)
    return {
        'name': name,
        'processed': sorted(processed),
        'explicitly_lost': sorted(lost),
        'held_not_yet_processed': sorted(held),
        'v3_maximum_boundary': b,
        'unaccounted_below_boundary': unresolved,
        'valid_accounted_prefix': not unresolved,
    }


cases = [
    prefix_case('priority_loss_before_old_payload', set(), {17}, set(range(1, 17))),
    prefix_case('delayed_consumer_5', set(range(1, 17)) - {5}, {17}, {5}),
    prefix_case('control_complete_prefix', set(range(1, 17)), {17}, set()),
]
assert cases[0]['unaccounted_below_boundary'] == list(range(1, 17))
assert cases[1]['unaccounted_below_boundary'] == [5]
assert cases[2]['valid_accounted_prefix']

# A small, finite burst, so no capacity assumption is needed.
# These are ordered hypothetical events, not measured source timestamps.
abort_tail = {
    'name': 'last_message_before_abort_pending_m65',
    'events': [
        'Task executes M64 P0; motion pin is high.',
        'Task emits all N=10 numbered DEBUG messages; M65 has not executed yet.',
        'The reader takes messages 1..5.',
        'Abort is handled; pending program work, including M65, is cleared.',
        'The echo is observed; pin is high, no regular M65 was executed.',
        'The reader drains messages 6..10, then finds no further payload.',
    ],
    'all_debug_emitted_before_abort': True,
    'pin_high_at_echo': True,
    'no_regular_m65': True,
    'reader_seq_progress_before_and_after_echo': True,
    'reader_progress_eventually_stops': True,
    'abort_interrupted_debug_production': False,
    'needed_negative_control': 'Lossless final drain contains all N numbered messages: reject an interrupted-production claim even when M65 is absent.',
}
assert all(abort_tail[k] for k in ('pin_high_at_echo', 'no_regular_m65',
                                  'reader_seq_progress_before_and_after_echo',
                                  'reader_progress_eventually_stops'))
assert not abort_tail['abort_interrupted_debug_production']

print(json.dumps({
    'kind': 'Executable illustrations of written predicates, NOT product/native tests',
    'prefix_cases': cases,
    'abort_tail': abort_tail,
    'limitations': [
        'No err_reader implementation exists.',
        'Event times and ordering in the examples are hypothetical; LinuxCNC task/canon source supports the stated queue structure.',
        'This does not measure scheduling, latency, GIL behavior or HAL timing.',
    ],
}, ensure_ascii=False, indent=2))

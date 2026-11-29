"""R532: illustrate the agreed plan, not an err_reader implementation test."""
import json


def release(cut_seen, arrived, unfinished, losses, b):
    covered = set().union(*(set(range(lo, hi + 1)) for lo, hi in losses)) if losses else set()
    missing = set(range(1, b + 1)) - set(arrived)
    return cut_seen and not ({s for s in unfinished if s <= b}) and missing <= covered


prefix = []
for name, seen, arrived, unfinished, expected in [
    ('loss_summary_before_retained_18', False, list(range(1, 17)), [], False),
    ('cut_arrived_but_18_consumer_held', True, [*range(1, 17), 18], [18], False),
    ('cut_and_all_delivered_consumers_done', True, [*range(1, 17), 18], [], True),
    ('old_consumer_5_still_held', True, [*range(1, 17), 18], [5], False),
]:
    actual = release(seen, arrived, unfinished, [(17, 19)], 19)
    assert actual == expected, name
    prefix.append({'case': name, 'release': actual, 'expected': expected})


def overlap(numbers, *, N=10, whole_window_loss=False, same_run=True,
            same_epoch=True, empty=True, another_early_end=False,
            first_debug_before_override=True, override_echo_before_abort=True):
    exact = numbers == list(range(1, len(numbers) + 1))
    abort = (bool(numbers) and exact and len(numbers) < N and not whole_window_loss
             and same_run and same_epoch and empty and not another_early_end)
    override = abort and first_debug_before_override and override_echo_before_abort
    return {'abort_interruption': abort, 'override_overlap': override}


witness = []
cases = [
    ('all_N_even_with_M68_pending', list(range(1, 11)), {}, False),
    ('positive_same_run_with_outstanding_production', list(range(1, 7)), {}, True),
    ('nine_of_ten_after_old_loss', list(range(1, 10)), {'whole_window_loss': True}, False),
    ('missing_middle_number', [1, 2, 4], {}, False),
    ('new_epoch', [1, 2, 3], {'same_epoch': False}, False),
    ('no_closing_empty', [1, 2, 3], {'empty': False}, False),
    ('different_early_end', [1, 2, 3], {'another_early_end': True}, False),
    ('override_before_first_debug', [1, 2, 3], {'first_debug_before_override': False}, False),
]
for name, numbers, options, expected_override in cases:
    result = overlap(numbers, **options)
    assert result['override_overlap'] == expected_override, name
    witness.append({'case': name, **result, 'expected_override_overlap': expected_override})

print(json.dumps({
    'kind': 'Pure models of plan-v5 predicates; no product modules or simulator used',
    'prefix_cases': prefix, 'witness_cases': witness,
    'limits': [
        'CUT ordering and event inputs are assumed in this model and must be established by implementation guards.',
        'No native timing, GIL, memory, socket backpressure or controller behavior measured.',
        'A positive witness assumes the known finite fixture and its source/run identities; this is not a general program analyzer.'
    ],
}, ensure_ascii=False, indent=2))

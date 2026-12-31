"""A second run of every plane Gateway test crosses six-place file rounding."""
import os

FINE = os.environ.get('TWP_FINE_FIXTURE') == '1'
G54 = ((.00000049, -.00000049, .00000049)+(0.,)*7) if FINE else (0.,)*10
G59 = ((.00000039, -.00000029, .00000019)+(0.,)*7) if FINE else (0.,)*10


def saved(values):
    return tuple(float(format(v, '.6f')) for v in values)

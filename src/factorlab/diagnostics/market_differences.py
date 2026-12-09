from collections import Counter
from decimal import Decimal, ROUND_HALF_UP
import struct

def number(value):
    return None if value is None or value in {'', '-', '--'} else Decimal(value)


def classify_amount(left, right):
    if abs(left - right) <= 1 and left == left.to_integral_value() and right == right.to_integral_value():
        return 'PRECISION_OR_ROUNDING', 'INTEGER_QUANTIZATION_COMPATIBLE_NOT_PROVEN'
    rounded = Decimal.from_float(struct.unpack('f', struct.pack('f', float(left)))[0])
    if rounded == right:
        return 'PRECISION_OR_ROUNDING', 'EXACT_BINARY32_IMAGE_NOT_PIPELINE_PROOF'
    for places in [0, 1, 2]:
        quantum = Decimal(10) ** -places
        if left.quantize(quantum, rounding=ROUND_HALF_UP) == right or right.quantize(quantum, rounding=ROUND_HALF_UP) == left:
            return 'PRECISION_OR_ROUNDING', 'DECIMAL_QUANTIZATION_COMPATIBLE_NOT_PROVEN'
    return 'UNRESOLVED', 'RESIDUAL_NATIVE_VALUE_DIFFERENCE'


def new_stat():
    return dict(count=0, positive=0, negative=0, abs_sum=Decimal(0), abs_max=Decimal(0), rel_sum=Decimal(0), rel_max=Decimal(0), zero_reference=0,
                le_1=0, le_10=0, gt_10=0, ratio_power10=0, filled=0, zero_volume=0,
                cs_digits=Counter(), cn_digits=Counter(), cs_exponent=Counter(), cn_exponent=Counter(), reasons=Counter())


def add_stat(stat, left, right, filled, zero):
    delta = left - right
    absolute = abs(delta)
    stat['count'] += 1
    stat['positive' if delta > 0 else 'negative'] += 1
    stat['abs_sum'] += absolute
    stat['abs_max'] = max(stat['abs_max'], absolute)
    if left:
        relative = absolute / abs(left)
        stat['rel_sum'] += relative
        stat['rel_max'] = max(stat['rel_max'], relative)
    else:
        stat['zero_reference'] += 1
    stat['le_1' if absolute <= 1 else 'le_10' if absolute <= 10 else 'gt_10'] += 1
    stat['ratio_power10'] += int(bool(left and absolute >= abs(left) * Decimal('.9') and any(right == left * (Decimal(10) ** k) for k in [-4,-3,-2,-1,1,2,3,4])))
    stat['filled'] += filled
    stat['zero_volume'] += zero
    for prefix, value in [('cs', left), ('cn', right)]:
        norm = value.normalize()
        stat[prefix + '_digits'][len(norm.as_tuple().digits)] += 1
        stat[prefix + '_exponent'][norm.as_tuple().exponent] += 1

"""Deterministic rubric arithmetic; model totals are never authoritative."""
import math


def rubric_percentage(scores, criteria):
    if not criteria:
        raise ValueError('A grading rubric is required for scored written feedback')
    total_weight = 0.0
    earned = 0.0
    for name, criterion in criteria.items():
        weight = float(criterion['weight'])
        if not math.isfinite(weight) or weight < 0:
            raise ValueError('Invalid rubric weight')
        if weight == 0:
            continue
        entry = scores.get(name)
        if not isinstance(entry, dict):
            raise ValueError(f'Missing criterion score: {name}')
        score, out_of = float(entry['score']), float(entry['out_of'])
        if not all(math.isfinite(x) for x in (score, out_of)) or out_of <= 0 or not 0 <= score <= out_of:
            raise ValueError(f'Invalid criterion score: {name}')
        earned += score / out_of * weight
        total_weight += weight
    if not 99 <= total_weight <= 101:
        raise ValueError('Rubric weights must sum to 100')
    return round(earned / total_weight * 100, 6)

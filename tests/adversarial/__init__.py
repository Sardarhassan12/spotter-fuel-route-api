"""Regression tests for the failure modes found by attacking the design before building it.

Each test is named after its finding (ALG, DATA, API, EXT, OPS, SEC) and reproduces the
original evidence in miniature, so `pytest -m adversarial` shows that every one stays
fixed. Findings already pinned at a lower level (greedy against the exact LP, provider
error mapping, the forwarded-for throttle bypass, markup in station names) are covered
by the unit, property, adapter and integration suites and are not repeated here.
"""

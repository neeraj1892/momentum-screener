"""Micro-cap dual-horizon screen (plan 12) — an out-of-band screen, not a
`Strategy` in `run_scan`. See plans/12-microcap-dual-horizon-lenses.md §0.1
for why: the Microcap 250 is now a subset of the main scan's Nifty Total
Market universe, but the universe floors (`config.yaml:universe`) still
reject most of it, so a micro-cap score needs its own cohort.
"""

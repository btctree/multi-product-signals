"""The fixed numbers of the Growth card's three model lines. One place each. Standard library only.

Each model starts in cash with the account's own money on the account's first chart day, and is brought up to date every
night (engine/growth_sims/README.md). The files are add-only: a stored day is never worked out again.

SPECS[key] -> {"key", "file": the file's name, "path": its repo path (data/<file>), "model": the name on the card}.
"""

SCHEMA = "growth_sim/1"

# The account's first day on the chart: the first row of data/netliq_history.json.
START = "2026-07-20"

# The account's NetLiq on START (that row's "nl"). Each model holds exactly this much cash at the close of START and makes
# its first trades after that close.
CAPITAL_HKD = 208327

# key -> the data file the nightly job commits, and the model's name on the card (in the card's order)
SPECS = {
    "v19": {"key": "v19", "file": "growth_sim_v19.json", "path": "data/growth_sim_v19.json",
            "model": "V19-Cap30-Live"},
    "d3e1": {"key": "d3e1", "file": "growth_sim_d3e1.json", "path": "data/growth_sim_d3e1.json",
             "model": "D3+E1"},
    "d3e1_mf": {"key": "d3e1_mf", "file": "growth_sim_d3e1_mf.json", "path": "data/growth_sim_d3e1_mf.json",
                "model": "D3+E1 with market filter"},
    "e": {"key": "e", "file": "growth_sim_e.json", "path": "data/growth_sim_e.json",
          "model": "Model E (plain)"},
}
SPEC = SPECS
KEYS = tuple(SPECS)

# key -> the file(s) the model's own nightly job commits only after all its data checks pass. A line is never brought past
# the "as_of_bar" of these: a close its own job refused (bad or missing prices, stale exchange rates) is never added, because
# an added day can never be corrected. A night its job refused is a no-op here; the next good night catches up.
PUBLISHED = {
    "v19": ("data/v19_target_book.json",),
    "d3e1": ("data/d3e1_shadow_curve.json",),
    "d3e1_mf": ("data/d3e1_mf_shadow_curve.json",),
    "e": ("data/d3e1_shadow_curve.json",),
}

# The check warns (never fails) when a file's last row is more than this many weekdays before its run date.
STALE_WEEKDAYS = 6

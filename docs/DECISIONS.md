# Design lessons

Six lessons from building this monitor. Each one is written as symptom, cause, fix and lesson, and
each fix is pinned by a test in this repository (named in the last line). Names and examples are generic; none
of them refer to real players.

## 1. Facts decide whether to act; projections only decide how

- **Symptom:** an alert that says "swap A for B" because B projects higher is often wrong, and once a few of
  those have been wrong, every alert gets ignored, including the ones that matter.
- **Cause:** projections are noisy and slow to react to role changes. A large projection gap is still a guess.
- **Fix:** a "do this" line can only come from a fact: a starter on bye, officially ruled out, not on a team,
  an empty slot, or a missing games file. Projections pick the replacement. Every other suggestion is labeled
  advice and shown with its numbers.
- **Lesson:** split "should I act?" from "what should I do?", and give the first question only to inputs that
  cannot be wrong in the way that matters.
- **Test:** `test_alerts.CertaintyTest.test_a_projection_gap_alone_never_creates_a_certain_decision`

## 2. Compare sets, then trace the moves

- **Symptom:** "start A over B" when A was already starting, and "start a running back at WR" when a
  receiver-eligible player was available for that slot. A later version matched newcomers to gaps by
  eligibility, which fixed those, but an alert could still say "Start a receiver" for a running back gap and
  leave the reader to work out that the running back in FLEX moves over. With two gaps, the two sentences could
  even contradict each other.
- **Cause:** a slot-by-slot diff treated a harmless reshuffle between a running back slot and FLEX as a
  substitution. Filling the gaps one at a time with the best remaining player who fits could also give a
  multi-position player the wrong gap. Matching by eligibility rebuilt the pairing from scratch instead of
  reading it off the recommended lineup, so it could pair a newcomer with a gap his moves do not lead to.
- **Fix:** changes are the set difference between the current and recommended starters. Each gap is traced
  back through the recommended lineup (the player now in it came from slot X, the player now in X came from
  Y, and so on) until the trace reaches a newcomer or a slot left open. The decision names every move on the
  way: "Move A from FLEX to RB and start B at FLEX." Each newcomer is reached from exactly one gap, so the
  sentences taken together rebuild the recommended lineup.
- **Lesson:** decide what counts as a change before deciding how to describe it, and describe it from the
  answer you already computed instead of rebuilding it.
- **Test:** `test_lineup.SwapDetectionTest`, including
  `test_a_newcomer_is_paired_with_the_gap_his_moves_lead_to` and
  `test_pairing_agrees_with_the_recommended_lineup_on_random_rosters`, and
  `test_cli.CheckCommandTest.test_an_alert_that_needs_a_reshuffle_names_every_move`

## 3. Compare halves of a series, not its endpoints

- **Symptom:** two players with stable roles were both labeled "rising", and a swap between them was
  suggested. Separately, a receiver whose touches had collapsed was still "rising" because his snap share grew.
- **Cause:** the trend compared the first game with the last, and the window happened to start on a dip week.
  The touch check passed whenever the player had any touch at all, so it almost never blocked anything.
- **Fix:** the trend compares the average snap share of the earlier half of the games with the later half, and
  a snap increase only counts as rising when later-half touches are at least 75% of the earlier half.
- **Lesson:** a classifier keyed on two data points is close to a coin flip, and a guard that is nearly always
  true looks like protection and gives none. Test each guard with the case it exists to block.
- **Test:** `test_value.RoleTrendTest.test_steady_starters_with_a_dip_week_stay_steady`,
  `test_value.RoleTrendTest.test_more_snaps_with_collapsing_touches_is_not_rising`

## 4. Dedupe on identity, not on text

- **Symptom:** the same action was sent again whenever a projection moved, and a message that included a
  countdown looked new on every run.
- **Cause:** the "already sent" signature was a hash of the rendered sentence, numbers included.
- **Fix:** each decision has a key built from its action type, slot and player ids. Numbers and times live in a
  separate `facts` field that is never part of the key, so only a different recommended player is a new action.
- **Lesson:** keep what something is apart from how it is described.
- **Test:** `test_alerts.DedupeTest`

## 5. Check locks at the time the claim runs, not now

- **Symptom:** an early version could name, as the drop for a claim, a player whose game had already been
  played that week. The platform rejects that claim.
- **Cause:** the advice assumed a finished game meant the player could be dropped. The platform locks a player
  once his game kicks off for the rest of the week, and judges the claim when it processes.
- **Fix:** adds and drops are both checked with `unlocked_at(player, kickoffs, when=next_waiver_run)`.
- **Lesson:** find out when a rule is evaluated, not only what the rule is.
- **Test:** `test_waivers.DropOrderTest`,
  `test_waivers.EmergencyAddTest.test_a_claim_that_runs_after_kickoff_cannot_help`

## 6. Missing data is unknown, not "none"

- **Symptom:** one empty schedule response was cached as "no byes this week", which hid that week's most basic
  facts.
- **Cause:** an empty answer was stored as if it were a real one.
- **Fix:** byes are an explicit input. A missing or stale games file becomes a warning on every run and a
  "do this" notice sent once a week, and the pre-kickoff gate does not stay quiet without it. An empty player
  list from the API is never cached, and when the trending feed is down the emergency add falls back to the
  free agents in the projection and usage files.
- **Lesson:** a fact-only system has to tell "the answer is empty" apart from "there is no answer", and say so
  out loud.
- **Test:** `test_sources.WeekInputsTest.test_stale_or_missing_files_are_warnings_not_facts`,
  `test_cli.CheckCommandTest.test_stale_games_file_is_alerted_and_warned_about`,
  `test_sources.SleeperSourceTest.test_players_cache_is_used_for_a_day_and_never_stores_an_empty_answer`

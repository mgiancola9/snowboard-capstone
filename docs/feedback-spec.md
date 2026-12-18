# Feedback specification (DRAFT for the coach)

Status: **draft, 2026-12-17.** Everything marked *proposed* is our guess and is there to be
corrected. The aim is to agree what the app tells a rider before we write the code that
decides it.

## Why this document

Our goals say riders should get *"a small number of clear, actionable takeaways per run,
tailored to their skill level, rather than raw data"* (Project Goals, Goal 3), and the
requirements cap it at 3 per run (FR-APP-7). The requirements say what to compute (turns,
edge angle per turn, force distribution per turn, anomalies) but not what counts as good or
bad, or what to tell the rider. Without that, the app can only show numbers. This document
fills that gap and lists the questions only the coach can answer.

Who it's for: intermediate and advanced freeride riders, and their coaches. Coaches want the
data stored by run to check against video; individual riders want the takeaways.

## What the coach told us (summary of the two meetings)

- Pressure, speed and angles are about 90% of coaching conversations, with a lot of timing
  in each.
- **Pressure** matters for every level: toe vs heel, which foot carries the weight, and the
  order they load in. On a toeside turn the front foot's toe loads first, then the back
  foot's toe; reverse for heelside.
- **Speed:** accelerating or slowing through the turn. Slowing at all means something is
  wrong.
- **Angles:** how far the board gets on edge (also knee drive and shoulders, out of scope for
  now).
- **Imbalance:** the two sides not matching is a sign of a problem.
- **Flags** are most useful when they point at a spot (high deceleration, high jitter, a big
  pressure difference) and let the coach make the diagnosis.

## Open questions for the coach

1. **When does a turn start and end?** Our proposal is below. Is it the edge change, the
   moment of neutral (flat board, even pressure), or something else?
2. **How do you tell a skid from a carve** from what you see or feel? Which of our signals
   would show it: vibration, edge angle held steady, speed kept through the turn, pressure
   held on one edge?
3. **The takeaway list below:** which are right, which are wrong, what's missing? How should
   each be worded for an intermediate rider vs an advanced one?
4. **Thresholds:** for each flag, what difference is worth mentioning? (Toeside vs heelside
   edge angle, toe/heel imbalance, deceleration.)
5. **Improvement:** if a rider improves between two runs, which 2–3 numbers should move?
6. **Front-foot / back-foot timing:** how big a delay between front and back foot loading is
   normal, and how big is a fault?

## Definitions (proposed)

**Edge.** Which edge the board is on, from two independent signals:
- pressure: toe force minus heel force, summed over both feet;
- IMU: board tilt about its long axis.
In the longboard data (t4) these two agree closely (correlation 0.90). Using both makes
the detection robust and lets one check the other.

**Turn.** From one edge change to the next. A **toeside turn** is a stretch on the toe edge,
a **heelside turn** a stretch on the heel edge. *Proposed:* the edge change is where the
tilt crosses flat and the toe-minus-heel force changes sign, smoothed over about 0.3 s, with
a minimum turn length (about 0.8 s) so wobbles don't count. (Question 1.)

**Run.** One descent, split automatically from the session (FR-PRC-5), 20 s to 10 min.

## Per-turn metrics

| Metric | Definition | Coach's reason | Needs |
|---|---|---|---|
| Direction | toeside or heelside | everything is per turn | ✅ now |
| Start, end, duration | edge change to edge change | timing | ✅ now |
| Peak edge angle | largest tilt during the turn | how far the board gets on edge | ✅ now (relative to gravity; relative to the slope needs snow data) |
| Time on edge | share of the turn above a set tilt | holding the edge vs flattening early | ✅ now |
| Toe/heel distribution | share of force on the turn's edge | pressure | ✅ now (one foot), both feet with two units |
| Front/rear distribution | share of force on the front foot | which foot carries the weight | two units |
| Loading sequence | delay from front-foot to back-foot loading on the new edge | the coach's toe-sequence point | two units, synced to 10 ms |
| Speed change | speed at end minus start | slowing means something is wrong | phone GPS |
| Vibration | high-frequency acceleration in the turn | skid vs carve (question 2) | snow data |

## Per-run summary

- Top and average speed, path coloured by speed (FR-APP-6, FR-PRC-8).
- Turn count; toeside vs heelside averages for each metric above.
- **Symmetry:** heelside vs toeside, edge angle and duration.
- **Consistency:** spread of each metric across turns of the same direction.
- Flagged events with times (FR-PRC-7): hard deceleration, high vibration, large imbalance.
- At most 3 takeaways.

## Takeaway catalogue (proposed)

Each takeaway is a rule: a metric, a threshold, a message, and the levels it applies to. The
app ranks the ones that fire and shows the top 3. Thresholds are placeholders until the coach
sets them (question 4).

| ID | Fires when (proposed) | Message (draft) | Level |
|---|---|---|---|
| T1 | Heelside peak edge angle < 75% of toeside (or the reverse) | "Your heelside turns are flatter than your toeside: drive your knees out on heelside." | Int, Adv |
| T2 | Toe/heel distribution on the turn's edge < 60% (weight not committed) | "You're not fully committing to the edge; move your weight onto it earlier in the turn." | Int |
| T3 | Front foot carries > 65% across the run (or < 35%) | "Your weight sits on your front (back) foot; stay centred over the board." | Int, Adv |
| T4 | Speed drops through > 30% of turns | "You're losing speed in most turns: look for skidding at the end of the turn." | Adv |
| T5 | Back foot loads the new edge > 0.3 s after the front | "Your back foot is late onto the new edge; bring both feet over together." | Adv |
| T6 | Turn duration spread > 30% (same direction) | "Your turns vary a lot in length; aim for even, rhythmic turns." | Int |
| T7 | Time on edge < 50% of the turn | "You're flattening the board early; hold the edge through the end of the turn." | Adv |
| T8 | High vibration in > 30% of turns | "Lots of chatter in your turns: you may be skidding; check the video at these turns." | Adv |

Rules for choosing: prefer takeaways the rider can act on next run; at most one per topic
(pressure, edge, speed); for beginners and intermediates, prefer pressure takeaways
(the coach: pressure is most useful for everyone).

## What the app shows (from the requirements)

Per run: up to 3 takeaways, flagged events with times, speed and path, per-turn metrics for
coaches. Plus run history, side-by-side run comparison, video alignment by timestamp, and
export (FR-APP-5 to 12). No feedback during a run.

## How we'll check it

- **Turn detection:** against turns marked from video, on longboard runs now and snow runs in
  January. Target to agree: e.g. 95% of turns found, boundaries within 0.3 s.
- **Takeaways:** the coach reviews a set of runs with our takeaways next to his own notes.
- **Improvement demo:** the agreed 2–3 metrics (question 5), measured before and after.

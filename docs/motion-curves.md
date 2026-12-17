# Motion curves

Implemented in League Clips 0.1.4. These settings change **timing along an existing move**, independently of its spatial arc/control point. They work through the existing `compile`, `preview`, and `record` commands; there is no extra curve command.

Add `curve` to a move:

```json
{
  "from": "approach",
  "to": "engagement",
  "start": 1529.0,
  "end": 1530.5,
  "translation": {"kind": "arc", "bend": 40},
  "rotation": {"kind": "screen_track", "participant_id": 2},
  "zoom": "locked",
  "curve": "smootherstep"
}
```

`smootherstep` lingers more at the endpoints and moves faster through the middle than the default `smoothstep`. Both have zero endpoint velocity; smootherstep also has zero endpoint acceleration. The endpoints and their held intervals stay unchanged. To make a move take longer in the finished 1x clip, spread `start` and `end` farther apart and adjust the adjacent hold bounds. Changing the timing curve alone does not lengthen a move.

Available presets:

| Name | Behavior |
| --- | --- |
| `smoothstep` | Existing default; unchanged when `curve` is omitted. |
| `smootherstep` | Softer departures/arrivals; useful for connected camera reframes. |
| `linear` | Constant normalized progress; does not ease into a stationary hold. |
| `ease_in` | Cubic Bézier `[0.42, 0, 1, 1]`; emphasizes departure easing. |
| `ease_out` | Cubic Bézier `[0, 0, 0.58, 1]`; emphasizes arrival easing. |
| `ease_in_out` | Cubic Bézier `[0.42, 0, 0.58, 1]`; eases both ends. |

Custom weighted handles:

```json
"curve": {
  "kind": "cubic_bezier",
  "control_points": [0.65, 0, 0.35, 1]
}
```

The four numbers mean `x1, y1, x2, y2` between fixed endpoints `(0,0)` and `(1,1)`. X is normalized replay time; Y is normalized movement progress. The evaluator solves X for the curve parameter before evaluating Y. All four controls must be finite numbers in `[0,1]`. Progress is monotone and bounded: overshoot, reverse motion and oscillating bounce curves are unsupported. Y handles of 0 and 1, with X handles strictly inside the interval, give eased stops. Other valid handles can start/stop with nonzero or very steep velocity; choose them deliberately and inspect the native result.

Optional per-channel overrides inherit the shared `curve`:

```json
"curve": "smootherstep",
"curves": {
  "rotation": "ease_in_out",
  "zoom": {"kind": "cubic_bezier", "control_points": [0.3, 0, 0.7, 1]}
}
```

The supported override names are `translation`, `rotation` and `zoom`. Unknown names and invalid curves fail compilation. Locked channels remain locked. `screen_track` applies the rotation curve to the target's normalized screen-position path while solving against the current translated camera and lens; it still keeps the target anchor at that requested screen point. `look_at` remains an exact subject look constraint rather than an eased Euler interpolation.

Curves use replay time and are independent of capture speed. Quarter-speed capture and 4x picture restoration do not change the intended final 1x move timing. The compiler's historical move-duration limit is checked in native playback/output seconds (`replay duration / speed`); adjust `policy.max_move_seconds` explicitly if needed without assuming it is final 1x duration.

The compiler continues to validate sampled participant coverage, HUD-safe framing, timed priorities, tracking constraints, action lines and exact move endpoints. It bakes linear Replay API keyframes and preserves framing/move/stop boundaries during bounded wire reduction. Resolved curves appear in each shot's `move_coverage_reports[].motion_curves`, and the original move configuration remains in the compiled plan.

Changing a curve can change which fighters fit while the camera moves. A previously valid story can therefore fail after a timing edit. Recompile and review real frames around abilities, deaths and transitions; sampled geometry does not prove terrain/FX visibility or continuous-time coverage.

For a complete cached example, use `examples/amumu-curved-reframe.story.json`. This is a short library regression/example, not a complete highlight delivery. Existing stories and presets are not automatically migrated to a new curve.

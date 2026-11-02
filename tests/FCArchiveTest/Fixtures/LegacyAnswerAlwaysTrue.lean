module

public import FormalConjecturesUtil
public import FormalConjecturesUtil.Deprecated.Answer

/-! Fixture: deprecated `answer(sorry)` for a `Prop` in the default `alwaysTrue` mode elaborates
to plain `True` and leaves no trace in the term. `fc_check` cannot see it; the source scan in
`validate` must reject it. -/

@[expose] public section

namespace Fixture

@[category research solved, AMS 11]
theorem legacy_always_true : answer(sorry) ↔ (2 : ℕ) + 2 = 4 := by
  sorry

end Fixture

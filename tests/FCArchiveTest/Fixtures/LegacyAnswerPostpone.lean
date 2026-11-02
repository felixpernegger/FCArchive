module

public import FormalConjecturesUtil
public import FormalConjecturesUtil.Deprecated.Answer

/-! Fixture: deprecated `answer()` in `postpone` mode, which leaves an `answer` annotation.
Must be rejected at the Lean level. -/

@[expose] public section

set_option google.answer "postpone"

namespace Fixture

@[category research solved, AMS 11]
theorem legacy_postpone : (2 : ℕ) + 2 = answer(4) := by
  sorry

end Fixture
